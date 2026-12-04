# The judge

The judge decides whether each claim holds for a dialogue. Set it in `models.py`.

```python
from convy import ModelJudge, Participants, ChatCompletionsModel, ModelUser

from gateway import gateway

participants = Participants(
    user=ModelUser(ChatCompletionsModel(gateway, "gpt-4.1-mini")),
    judge=ModelJudge(ChatCompletionsModel(gateway, "gpt-4.1-mini")),
)
```

`ModelJudge` sends the dialogue text and claims to a chat model. It asks for a yes/no decision
and a reason for each claim. A custom Python judge receives a
`Transcript` with the answer steps removed. It can still read turn durations and reported usage.
See [Answer steps](agents.md#steps).

## Your own judge

Give the judge a `name` and an async `decide` method. Return one `Claim` per input statement,
in the same order. This example uses a service that estimates how likely a statement is to be true.

```python
import httpx2

from convy import Claim, ModelFailure, Reason, Transcript


class Classifier:
    name = "claim-classifier"

    async def decide(self, transcript: Transcript, claims: tuple[str, ...]) -> tuple[Claim, ...]:
        async with httpx2.AsyncClient(base_url="https://classifier.example.com") as http:
            decided = []
            for claim in claims:
                response = await http.post(
                    "/score", json={"text": transcript.as_text(), "statement": claim}
                )
                if response.is_error:
                    raise ModelFailure(f"the classifier answered {response.status_code}")
                p = response.json()["probability"]  # how likely the claim holds
                decided.append(Claim(p >= 0.5, Reason(f"p = {p:.2f}")))
            return tuple(decided)
```

Put it in `models.py`, or in a module `models.py` imports, and set `judge=Classifier()`.

- `decide` receives the claim texts. convy applies the required flags and threshold after judging.
- Return `Claim(True)` or `Claim(False)`. A reason is optional.
  Use `Reason(text)` for a nonempty explanation, or omit the reason.
- Raise `ModelFailure` if the judge cannot decide. An exception or invalid result (for example,
  a missing decision) leaves the attempt without a verdict. The error text appears in the run's
  files, so keep credentials out of it.
- Update `name` when a change to your judge could affect its decisions. convy records the name
  and checks it on resume.
- Test HTTP calls with `httpx2.MockTransport`. For a model-based judge, use
  `ModelJudge(FakeModel(...))` from `convy` and `convy.fakes`, respectively.

Scoring uses the judge's yes/no decisions directly. The `--trust` option, `Confidence` and
`NoConfidence` types, and `Claim.confidence` have been removed. Custom judges should apply any
service-specific acceptance rule before returning `Claim(passed, reason)`.
Read `claim.passed` directly instead of calling the removed `holds` or `trusted` methods.
