# The simulated user

The simulated user decides what the agent is asked to do. Configure it in `models.py`. The built-in
`SimulatedUser` uses a chat model:

```python
from convy import ChatJudge, Models, OpenAiModel, SimulatedUser

from gateway import gateway

models = Models(
    user=SimulatedUser(OpenAiModel(gateway, "gpt-4.1-mini")),
    judge=ChatJudge(OpenAiModel(gateway, "gpt-4.1-mini")),
)
```

It follows the scenario's `user` instructions, plays one person throughout the dialogue and stops
when `###STOP###` occurs anywhere in its model's reply.

## Your own user

A custom user has a `name` and an async `next` method. Return the next `Message`, or
`UserFinished()` when the dialogue should end. You do not need to inherit from `User`.

```python
from convy import ChatJudge, Message, Models, OpenAiModel, Transcript, UserFinished

from gateway import gateway


class Scripted:
    name = "script-v1"

    def __init__(self, *messages: str):
        self.messages = messages

    async def next(self, transcript: Transcript, instructions: str) -> Message | UserFinished:
        turn = len(transcript.turns)
        if turn == len(self.messages):
            return UserFinished()
        return Message(self.messages[turn])


models = Models(
    user=Scripted("I need a refund", "The order number is 1042"),
    judge=ChatJudge(OpenAiModel(gateway, "gpt-4.1-mini")),
)
```

`instructions` is the scenario's `user` text. `transcript` contains the dialogue so far, including
turn durations and reported token usage. Agent thoughts and calls are removed before `next` runs;
the judge's claims are not supplied.

The scenario's `max_turns` still limits the number of user messages. A custom user finishes with
`UserFinished()` rather than a stop-marker string.

## Replay a dialogue

To replay the user's side of a real dialogue, read its messages when constructing your user and
return them in order using the same transcript-indexed approach. The agent answers for real; its
recorded answers from the log are not replayed.

Give each script or replay source a name that identifies its content or revision, such as
`"refund-log-2026-11-18"`. Convy records this name and refuses to resume a run with a different one.
The content of external log files is not fingerprinted.

One user object is shared by scenarios and concurrent attempts. Derive dialogue state from the
supplied transcript, as in the example, rather than keeping one mutable cursor in the user object.
A stateful per-conversation lifecycle is not part of this interface.

## Failures and busy services

Raise `ModelFailure` when your user cannot produce its next message. Convy also catches unexpected
exceptions and rejects invalid results, empty messages and text that cannot be saved in the journal.
A user failure leaves the attempt as `NoVerdict` with stop reason `model_failure`; it does not blame
the agent, call the judge or count the attempt in the pass rate.

Raise `Busy` only when a service refused the user's request **before processing it**. Convy applies
the user's existing concurrency, requests-per-minute and retry settings. A service that stays busy
also leaves the attempt without a verdict.

For tests, `convy.fakes.FakeUser` accepts strings, `Message`, `UserFinished`, `ModelFailure` and
`Busy` steps. It needs no knowledge of the built-in user's stop marker.

The contract and its scope are recorded in [decision 15](decisions/0015-user-interface.md).
