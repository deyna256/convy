# Results as data

Read saved runs in Python with `Runs`. Use `Tables` to analyze their records in pandas or
Polars, or export CSV and JSON Lines files for other tools.

## A run is the result

```python
from pathlib import Path

from convy import Runs

runs = Runs(Path("results"))
for run in runs:
    print([a.name for a in run.spec.agents], run.spec.id, len(run.outcomes))
```

Use `runs.run("7ad8")` to select a run by full ID or unique suffix. Each `Run` has:

- `spec` — the agents and their builds, shared user and judge, saved scenarios and run settings.
- `status` — `Running`, `Finished` or `Interrupted`. Finished and interrupted runs have an end time.
- `outcomes` — recorded attempts with dialogues, answer times, reported tokens, steps and verdicts.
- `path`, `format` and `unreadable` — the run folder relative to `results/`, the file format
  version and the number of unreadable attempt lines.

Iteration skips unreadable runs and individual unreadable attempts. Reading leaves the files
untouched. See [supported run formats](runs.md#run-format-compatibility).

## Inspect failed claims

To see failed claims alongside the actual conversation, save this as `inspect_failures.py`
in your benchmark project and run `uv run python inspect_failures.py`:

```python
from pathlib import Path

from convy import Reason, Runs, Verdict

for run in Runs(Path("results")):
    scenarios = {scenario.id: scenario for scenario in run.spec.scenarios}
    for attempt in run.outcomes:
        match attempt.verdict:
            case Verdict(claims=claims) if any(not claim.passed for claim in claims):
                print(f"{run.spec.id}: {attempt.agent} / {attempt.scenario} #{attempt.attempt}")
                for requirement, claim in zip(
                    scenarios[attempt.scenario].claims, claims, strict=True
                ):
                    if not claim.passed:
                        print("Failed:", requirement.text)
                        match claim.reason:
                            case Reason(text=reason):
                                print("Reason:", reason)
                print(attempt.transcript.as_text())
```

This prints each failed requirement, its reason when provided, and the same attempt's dialogue.
An attempt can have failed claims yet pass the run's claim threshold; this example prints
those claims too. Agent errors and attempts without a verdict remain in the journal and
are not printed by this example.

## Tables

```python
from pathlib import Path

import pandas as pd

from convy import Runs, Tables

tables = Tables(tuple(Runs(Path("results"))))
table = tables.answers()
answers = pd.DataFrame(table.records(), columns=table.row.__struct_fields__)
```

Each table reads the tuple of runs independently. A table's `rows` are typed records;
`records()` returns dictionaries and keeps datetimes. The example uses the row type to keep
the columns even when there are no answers. Use `csv()` or `jsonl()` for serialized text.
Iterating over `tables` yields the eight tables below.

| table | keys | columns |
|---|---|---|
| `runs` | `run` | `user_model`, `judge_model`, `k`, `turn_timeout`, `claim_threshold`, `convy`, `started`, `status` (`running`, `finished` or `interrupted`), `ended`, `user_parallel`, `judge_parallel`, `user_per_minute`, `judge_per_minute`, `models_file` (sha256), `agent_mode`, `format`, `path` (the run's folder inside `results/`, with `/`), `unreadable` |
| `agents` | `run`, `agent` | `version`, `agent_file` (sha256), `agent_parallel`, `agent_per_minute` |
| `scenarios` | `run`, `scenario` | `instructions`, `max_turns` |
| `claims` | `run`, `scenario`, `claim` | `text`, `required` |
| `attempts` | `run`, `agent`, `scenario`, `attempt` | `verdict` (`verdict`, `failed` or `no_verdict`), `error`, `stop` |
| `decisions` | `run`, `agent`, `scenario`, `attempt`, `claim` | `passed`, `reason` |
| `answers` | `run`, `agent`, `scenario`, `attempt`, `turn` | `message`, `answer`, `seconds`, `steps_complete`, `input`, `output`, `thinking`, `cache_read`, `cache_write` |
| `steps` | `run`, `agent`, `scenario`, `attempt`, `turn`, `step` | `kind` (`thought` or `call`), `call_kind` (`model` or `tool`, `None` for a thought), `text`, `name`, `started`, `seconds`, `input`, `output`, `thinking`, `cache_read`, `cache_write`, `sent`, `received` |

Claims, turns, steps and attempts are numbered from 1. An unfinished run can have gaps in attempt
numbers. Runs are sorted by start time, scenarios follow their saved order, and attempts within
each scenario follow the saved agent order, then attempt number. A missing value is `None`,
including fields that do not apply
to the row. An empty string is a reported value.

When joining tables, include all shared key columns for the record you need. An attempt's key is
`(run, agent, scenario, attempt)`. Child rows carry the agent name as well as the run ID. If
two runs share an ID, process their folders separately. Scenarios created through Python also
need distinct IDs for these keys to be unique.

`decisions.passed` is the judge's raw yes/no answer. The [example below](#a-full-example)
applies required claims and the claim threshold to calculate the pass rate.
`answers.steps_complete` and `steps.call_kind` let you [interpret tool traces](agents.md#steps).

## Export

```sh
uv run convy export 7ad8 5e85           # two runs by unique suffix
uv run convy export results/2026-10-07T14-02-11_a3f9  # one run folder
uv run convy export results             # all runs
```

Each export replaces the 16 files in `results/export/`, one CSV and one JSON Lines file per
table. JSON Lines keeps missing values (`null`) distinct from empty strings (`""`). CSV leaves
missing cells empty and quotes all reported values, including empty strings. Dates use ISO 8601.
Check how your CSV reader handles empty strings and dates, or use JSON Lines to preserve the
distinction.

If an export stops partway through, the folder can contain a mix of old and new files. Close any
open files and run the export again.

## Interpret the observations

Choose the population and aggregation for your analysis. Answer durations measure individual
agent replies; they exclude opening and closing a conversation, waiting to retry and running
the simulated user or judge. Call times use the agent's clock, and calls may overlap.

Token totals on an answer and on its calls are separate observations. A trace may be incomplete,
and call tokens may already be included in the answer's total. Missing usage is unknown, while
reported zero is a measurement. `steps_complete` identifies answers with a complete call trace;
`call_kind` distinguishes model calls from tool calls.

The CLI's [scoring rule](scenarios.md#passing-an-attempt) and
[exit codes](runs.md#exit-codes) describe its built-in pass-rate checks. The stored decisions
remain available for a different interpretation.

## A full example

Plot each agent's pass rate over time using pandas and matplotlib. Calculate each run
separately so runs with the same ID stay distinct. An agent with no counted attempts has no rate.

```python
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from convy import Runs, Tables


def pass_rate(run, agent):
    tables = Tables((run,))
    counted = sum(
        row.verdict != "no_verdict" for row in tables.attempts().rows if row.agent == agent
    )
    if not counted:
        return None

    decisions = pd.DataFrame([row for row in tables.decisions().records() if row["agent"] == agent])
    if decisions.empty:
        return 0.0  # Every counted attempt was an agent failure.

    claims = pd.DataFrame(tables.claims().records())
    decisions = decisions.merge(claims, on=["scenario", "claim", "run"], validate="many_to_one")
    decisions["held"] = decisions["passed"]
    decisions["required_failed"] = decisions["required"] & ~decisions["held"]
    attempts = decisions.groupby(["scenario", "attempt"])
    enough_claims = attempts["held"].mean() >= run.spec.claim_threshold
    passed = enough_claims & ~attempts["required_failed"].any()
    return 100 * passed.sum() / counted


points = [
    (run.spec.started, agent.name, pass_rate(run, agent.name))
    for run in Runs(Path("results"))
    for agent in run.spec.agents
]
series = pd.DataFrame(points, columns=["started", "agent", "percent"]).sort_values("started")
for agent, group in series.groupby("agent"):
    plt.plot(group["started"], group["percent"], marker="o", label=agent)
plt.legend()
plt.ylabel("Pass rate (%)")
plt.savefig("pass-rate.png")
```

## Careful with an export

Exports contain the dialogue text. Share them with the same care as the original runs.
Spreadsheet software may interpret a cell starting with `=`, `+`, `-` or `@` as a formula.

## Columns are kept

convy may add columns. A rename or removal is a breaking change documented in the changelog.
If you used ordered claim scales, remove references to `claims.grades`, `claims.threshold` and
`decisions.grade`. Current exports contain yes/no decisions; see [Tables](#tables).

The current export no longer includes `runs.trust` or `decisions.confidence`. Update consumers
that used these columns. Token breakdowns and answer steps keep their existing columns.

Format 12 moves per-agent columns from `runs` to `agents` and adds `agent` to attempt and
dialogue keys. Join `agents` on `(run, agent)` and include the agent when joining attempts.
