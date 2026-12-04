# Architecture

## How a run works

A run owns an ordered scenario plan, a fixed set of named agents and shared user/judge
configuration. One Round executes all k attempts of every agent for a scenario and waits for
recorded results or errors before the next scenario. Agents run sequentially or concurrently
within the round. Single-agent runs use the same path.

Each YAML scenario describes a user, a task and a list of claims to check. For each attempt,
convy opens a fresh conversation. A simulated user talks to the agent. After the conversation
closes, a judge checks each claim against the dialogue.

```text
convy run → RunJournal.play → Bench.run → Round.run → Scenario.outcome
                                                        ├─ ModelUser ⇄ Conversation
                                                        └─ Judge
```

Each run has a folder under `results/<run>/`. The journal writes the configuration and
status to `run.json` and appends each completed attempt to `attempts.jsonl`. Reading
and export work offline from those files.

## Code map

The library lives in `src/convy/`. Its public Python API consists of the names in `convy.__all__`
and the `convy.fakes` module. See [Run from Python](docs/python.md) for a working example.

| Module | Responsibility |
|---|---|
| `cli.py` | Parse commands, print progress and errors, and set exit codes. |
| `project.py`, `env.py` | Load project files and settings, identify the agent build, and write exports. |
| `template/` | Files copied by `convy init`. |
| `agent.py`, `http.py` | Define conversations, answers, token counts and calls. Connect JSON APIs and apply time limits. |
| `model.py`, `dialog.py` | Run the simulated user and judge, record the dialogue and validate their results. |
| `scenario.py` | Load YAML scenarios, play one attempt and score its claims. |
| `bench.py`, `busy.py` | Schedule attempts, limit and retry requests, and record the run. |
| `runs.py` | Read saved specifications, statuses and outcomes from journals. |
| `tables.py` | Export runs as eight related tables, in memory, CSV or JSON Lines. |
| `fakes.py` | Provide working agents, models, judges and a journal for tests and examples. |

## Invariants

convy follows Yegor Bugayenko's *Elegant Objects* with the Python conventions below.

1. **Name classes after things in the problem.** Examples include a conversation, judge or journal.
   Avoid generic managers, runners and parsers. Keep logic in instance methods. The CLI entry
   point, `main`, is the one module-level function with application logic. Avoid static methods.
2. **Keep domain records immutable.** Use `msgspec.Struct` with `frozen=True` and public fields.
   Constructors store arguments. Use `__post_init__` to reject values a record cannot represent.
   The check also runs when msgspec decodes a record. Put I/O and checks that depend on the
   environment, such as opening a certificate file, in the method that needs them.
3. **Add a protocol when at least two implementations need it.** The six protocols are
   `Agent`, `Conversation`, `Model`, `User`, `Journal` and `Judge`.
4. **Add behaviour by wrapping an object.** For example, `TimeLimited(agent, 600)` puts a time
   limit on opening, answering and closing. It implements the same interface as the wrapped agent.
   Avoid behaviour switches and implementation inheritance. Exception classes inherit from
   `Exception`. Use `async with` for the lifetime of a conversation.
5. **Give missing domain values explicit types.** Examples include `NoUsage`, `NotReported`,
   `NoReason` and `NoVerdict`. msgspec tags these records so a reader can restore their types.
   Use `None` for an omitted optional argument, an external JSON null or a missing value in
   export data.
6. **Keep storage separate from domain objects.** `RunJournal` writes journal records and
   `Runs` reads them. Keep serialization methods off domain records. Tables have their own
   output formats.
7. **Validate data where it enters convy.** Decode YAML, journals, HTTP replies and settings
   into typed records. Validate agent answers and custom judge decisions against their journal
   types. A judge must return one decision per claim. Use pydantic for settings and msgspec for
   domain records. Handle variable JSON shapes inside the HTTP adapter.
8. **Give each protocol a working fake.** Keep fakes in `convy.fakes` and use them through the
   same interface as the real implementation. A fake can expose what it observed, such as peak
   concurrency. Avoid methods added solely for test setup or inspection.
9. **Keep output in the CLI.** Library methods return data. Only the CLI prints messages and
   chooses the process exit code.
10. **Inspect data and call behaviour through its interface.** Use `match` for records and
    tagged alternatives such as `Verdict`, `Failed` and `NoVerdict`. Check the objects a project
    file supplies when loading it. The CLI also checks the type of an output stream before
    configuring its encoding.

Conversations keep session state. Fakes, the in-memory journal and the request limiter also
keep mutable state. Each bench run gets shared user/judge limiters and a limiter per agent,
reused across rounds.

## Saved results

`Run` holds the recorded specification, status and outcomes. `Runs` reads these records without
changing the files. `Tables` exposes the same observations as eight related tables. The journal
format and export columns are public contracts. Users choose how to analyze and present them.
[Run format](docs/runs.md#run-format-compatibility) · [Export columns](docs/results.md#tables)

`Scenario.score` applies the required-claim rule and claim threshold for CLI progress and the
pass-rate threshold. Journals and exports keep the judge's original decisions.
[Scoring rules](docs/scenarios.md#passing-an-attempt)

## Concurrency and retries

`Bench.run` executes rounds in order. `Round.run` schedules attempts with `asyncio.TaskGroup`.
Each agent and the shared simulated user and judge have separate instances of `Places`.
The agent holds a place while a conversation is open.
The simulated user and judge hold a place for one request attempt. The judge runs after the
agent releases its place. Use monotonic time for durations and the event loop's clock for
request scheduling.

A service raises `Busy` when it refused a request before processing it. The HTTP adapter does
this for 429 and 503. `Places` retries eligible requests within the participant's patience
budget and reduces concurrency after a refusal. A read timeout can occur after the service
acted, so convy treats it as a failure.
[Request limits](docs/runs.md#how-much-runs-at-once) · [Retry budget](docs/python.md)

`RunJournal.play` takes a nonblocking lock on `run.lock` where the filesystem supports it.
If another process holds it, the CLI reports `RunInUse`. The OS releases the lock when the
process exits. If a running attempt is interrupted, the journal keeps completed attempts.
[Resuming a run](docs/runs.md)

## Errors

| What happened | Result |
|---|---|
| The agent failed to open, answer or close | Record a failed attempt. It counts against the pass rate. |
| The agent's service stayed busy | Record `NoVerdict` with stop reason `agent_busy`. Exclude the attempt from the pass rate. |
| The simulated user failed or the judge failed to return valid decisions | Record `NoVerdict` with stop reason `model_failure`. Exclude the attempt from the pass rate. |
| The CLI could not load the project or resume the requested run | Report the error and exit with code 2. |

Catch exceptions at the boundary that knows whose code failed. `Scenario` handles agent errors and
validates user results, and `CheckedJudge` handles errors from the judge. The CLI handles errors while
loading project code.

## Project code and secrets

A regular CLI run loads `models.py` once for the whole run. The smoke check uses built-in models.
Project modules run in the convy process and can import other files in their project.

Use `SecretStr` for API keys. Report settings errors by field and message, and omit URL query
strings from diagnostics. Save user and judge names in the journal. Consumers must treat agent
replies as untrusted text when building reports. [Security policy](SECURITY.md)

Keep runtime dependencies minimal and explain additions in the change description.
