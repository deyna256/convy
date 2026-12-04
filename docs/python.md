# Run from Python

A `Bench` runs scenarios against named agents. A `RunJournal` saves each attempt to disk.
This example runs locally with an echo agent and fake models, then reads the recorded results.
Run it in a directory where `results/first/` does not already exist.

```python
import asyncio
from datetime import datetime
from pathlib import Path

from convy import (
    AgentSpec,
    Bench,
    Claim,
    Limits,
    Message,
    Participants,
    Reason,
    Requirement,
    RunJournal,
    Runs,
    RunSpec,
    Scenario,
    TimeLimited,
    Transcript,
    UserFinished,
)
from convy.fakes import Echo, FakeJudge


class Greeting:
    name = "greeting"

    async def next(self, transcript: Transcript, instructions: str) -> Message | UserFinished:
        messages = ("Hello!", "Thank you!")
        turn = len(transcript.turns)
        return Message(messages[turn]) if turn < len(messages) else UserFinished()


scenario = Scenario(
    id="greet",
    max_turns=3,
    instructions="Say hello to the assistant, then thank it.",
    claims=(Requirement("The agent answered the greeting", required=True),),
)
participants = Participants(
    user=Greeting(),
    judge=FakeJudge((Claim(True, Reason("it answered")),)),
)
limits = Limits(user=4, judge=1, judge_per_minute=50)
agents = (AgentSpec("echo", parallel=2),)
bench = Bench((scenario,), participants, agents, limits=limits)
spec = RunSpec(
    id="first",  # the run's folder: results/first/
    agents=agents,
    user=participants.user.name,
    judge=participants.judge.name,
    k=bench.attempts,
    turn_timeout=600,
    scenarios=bench.scenarios,
    started=datetime.now().astimezone(),
    claim_threshold=1.0,  # fraction of all claims needed, with every required claim holding
    limits=bench.limits,
)
results = Path("results")
journal = RunJournal(results, spec)
journal.create()
agent = TimeLimited(Echo(), spec.turn_timeout)
asyncio.run(journal.play(bench, {"echo": agent}, journal))
for run in Runs(results):
    scenarios = {s.id: s for s in run.spec.scenarios}
    for outcome in run.outcomes:
        scenario = scenarios[outcome.scenario]
        print(outcome.agent, scenario.id, outcome.attempt, outcome.stop)
        print(outcome.transcript.as_text())
```

For several agents, add their `AgentSpec` entries to both the bench and specification, and pass
a mapping of those names to implementations to `play`. Set `agent_mode="concurrent"` on the
bench and initial specification to run agents concurrently within each scenario. The default
is `"sequential"`. Each round waits for every agent and all its attempts before the next scenario.
`Greeting` derives its next message from each attempt's transcript, so every agent and repeat
gets the full script even when attempts overlap.

The run's `spec` holds its scenario definitions and settings. Each outcome holds the dialogue,
raw judge decisions and stop reason. Use these records to build your own analysis or report.
For flat tables, CSV and JSON Lines, see [Results as data](results.md).

Replace `Echo()` with your agent, `Greeting()` with your [user](users.md), and `FakeJudge` with
your [judge](judge.md).
Use `Bench(..., patience=Patience(seconds=300))` to change the default 120-second retry budget
for busy services. `RunJournal.play` raises `RunInUse` if another process holds the run lock.
`RunJournal.play` checks that the bench matches the saved scenarios, attempt count and ordered
agent names, versions and fingerprints before starting. Shared and per-agent limits may
change when resuming.

## Score a verdict

Define each claim as a `Requirement(text, required=False)`. YAML also accepts plain strings.
The judge returns a `Claim` for each requirement. Its `passed` field is the original decision.

Call `scenario.score(verdict, threshold=0.8)` to score the whole attempt.
The returned `Score` gives the counts (`held`, `total`), the fraction that held (`fraction`),
the numbers of any failed required claims (`required_failed`, starting at 1), the `threshold`,
and the result (`passed`). The default is `threshold=1`.
Only attempts with a judge's verdict have a score. See [Passing an attempt](scenarios.md#passing-an-attempt).
