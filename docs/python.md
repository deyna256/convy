# Run from Python

A `Bench` runs scenarios against an agent. A `RunJournal` saves each attempt to disk.
This example runs locally with an echo agent and fake models, then reads the recorded results.
Run it in a directory where `results/echo/first/` does not already exist.

```python
import asyncio
from datetime import datetime
from pathlib import Path

from convy import (
    Bench,
    Claim,
    Limits,
    Models,
    Reason,
    Requirement,
    RunJournal,
    Runs,
    RunSpec,
    Scenario,
    TimeLimited,
    UserFinished,
)
from convy.fakes import Echo, FakeJudge, FakeUser

scenario = Scenario(
    id="greet",
    max_turns=3,
    instructions="Say hello to the assistant, then thank it.",
    claims=(Requirement("The agent answered the greeting", required=True),),
)
models = Models(
    user=FakeUser("Hello!", "Thank you!", UserFinished()),
    judge=FakeJudge((Claim(True, Reason("it answered")),)),
)
limits = Limits(agent=2, user=4, judge=1, judge_per_minute=50)
bench = Bench((scenario,), models, limits=limits)
spec = RunSpec(
    id="first",  # the run's folder: results/echo/first/
    agent="echo",
    version="",
    user=models.user.name,
    judge=models.judge.name,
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
asyncio.run(journal.play(bench, agent, journal))
for run in Runs(results):
    scenarios = {s.id: s for s in run.spec.scenarios}
    for outcome in run.outcomes:
        scenario = scenarios[outcome.scenario]
        print(scenario.id, outcome.attempt, outcome.stop)
        print(outcome.transcript.as_text())
```

The run's `spec` holds its scenario definitions and settings. Each outcome holds the dialogue,
raw judge decisions and stop reason. Use these records to build your own analysis or report.
For flat tables, CSV and JSON Lines, see [Results as data](results.md).
The existing CLI regression check is also available as `Comparison(before, after).check()`;
it returns the summary text and a boolean that is true when the check fails.

Replace `Echo()` with your agent and the fakes with your [user](users.md) and [judge](judge.md).
Use `Bench(..., patience=Patience(seconds=300))` to change the default 120-second retry budget
for busy services. `RunJournal.play` raises `RunInUse` if another process holds the run lock.

## Score a verdict

Define each claim as a `Requirement(text, required=False)`. YAML also accepts plain strings.
The judge returns a `Claim` for each requirement. Its `passed` field is the original decision.

Call `scenario.score(verdict, threshold=0.8)` to score the whole attempt.
The returned `Score` gives the counts (`held`, `total`), the fraction that held (`fraction`),
the numbers of any failed required claims (`required_failed`, starting at 1), the `threshold`,
and the result (`passed`). The default is `threshold=1`.
Only attempts with a judge's verdict have a score. See [Passing an attempt](scenarios.md#passing-an-attempt).
