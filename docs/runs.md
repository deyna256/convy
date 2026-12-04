# Runs

A run tests one or several agents on an ordered set of scenarios, with `k` attempts per
agent and scenario. Each scenario is one round: every agent finishes all its attempts,
including judging and recording results or errors, before the next scenario starts.

```sh
uv run convy run support_bot candidate_bot -k 3
```

This creates one journal and one resume operation for both agents:

```text
results/
├── export/                          # convy export: CSV and JSON Lines
└── 2026-10-07T14-02-11_a3f9/         # one run
    ├── run.json                     # saved plan, initial settings and status
    ├── run.lock                     # held by the process playing the run
    └── attempts.jsonl               # one line per completed attempt, with its agent name
```

convy writes each completed attempt to `attempts.jsonl`. The scenario definitions, user and judge names,
agent and convy versions, limits, scoring settings, and hashes of `agents/<agent>.py` and
`models.py` are saved in `run.json`. A later edit to a scenario leaves old results unchanged.

## Run format compatibility

The current run format is 12. Older standalone HTML reports still open. To resume or
export an older run, use a convy version that supports its format. To start fresh with this
version, remove `trust` from run settings and return judge decisions as `Claim(passed, reason)`.
`Confidence`, `NoConfidence` and `Claim.confidence` are no longer supported.
Format 9 runs retain their original confidence-based scores in their saved HTML reports;
this version does not reinterpret or resume them.

Format 11 stores `Call.sent` and `Call.received` directly as strings or `NotReported`.
Replace `Reported(text)` with `text` in agent adapters. An empty string remains a reported
value; `NotReported()` means the agent supplied no value. Format 10 journals are not read or
resumed by this version; use the version that wrote them.

Format 12 saves all agents in `spec.agents`, with their versions, fingerprints and resolved
limits. `spec.models_file` holds the shared models.py hash. `Outcome.agent` identifies the
agent for each attempt. `Files`, `RunSpec.agent`, `RunSpec.version`, `RunSpec.files` and the
two-part attempt keys have been removed. See the [Python example](python.md) for the new
Bench interface. Format 11 journals are rejected; use the version that wrote them.

## Python names and project configuration

The built-in implementations are now `ModelUser`, `ModelJudge` and `ChatCompletionsModel`,
replacing `SimulatedUser`, `ChatJudge` and `OpenAiModel`. Replace `Models` with `Participants`.
The project's `models.py` now exports `participants = Participants(user=…, judge=…)`.
For Python runs, use `Bench(..., participants=participants)` and read `bench.participants`.
These names have no compatibility aliases.

The `Matching` wrapper has been removed. The CLI still selects scenarios with `--scenarios`;
Python callers can filter their scenario collection directly.

## Stop and resume

Ctrl+C stops a run. convy says how to go on:

```text
run 2026-10-07T14-02-11_a3f9: support_bot, 10 scenarios, 3 attempts each
^C
interrupted: 12 of 30 attempts recorded
resume with: convy resume a3f9
```

`convy resume` accepts the full run ID or its unique random suffix. It uses the saved
scenarios, attempt count, timeout, and scoring settings. It skips recorded attempts, including
errors, and starts any missing attempts from the beginning. It finishes the earliest incomplete
round before moving to later scenarios. The saved agent set and scenario order stay fixed.

Resume checks the installed convy version, every agent file hash and the shared models.py hash
before loading any project code. It then checks every agent version and the user and judge names.
If any differ, use the original versions or
start a new run. Changes in imported modules such as `gateway.py` and changes to remote services
can go undetected.

A process running a journal holds its `run.lock`. If another process holds the lock, resume
exits with code 2. After a crash on Windows, the lock may take a few seconds to clear.
Syncing a results folder between machines does not share the lock.

## How much runs at once

Agents run sequentially within each scenario by default. Choose concurrent execution in
`pyproject.toml` with `agent_mode = "concurrent"` under `[tool.convy]`, or set
`CONVY_AGENT_MODE=concurrent`. Both modes wait for the whole round. In sequential mode all
`k` attempts of one agent finish before the next agent starts; attempts of that agent may
still overlap within its own limit.

Each participant has a separate concurrency limit, with a default of 4. The user and judge
limits apply across all agents. Limiters survive scenario changes; a new round does not reset
request spacing or adaptive concurrency.

- **Agent** — open conversations. Each conversation holds a place until it closes.
- **Simulated user** — requests for the next message.
- **Judge** — requests to judge completed dialogues. The agent's place is free by then.

convy reduces concurrency while a service is busy and raises it again as requests succeed.
Set the limits in the project's `pyproject.toml`.

```toml
[tool.convy]
agent_mode = "sequential" # or "concurrent", within each scenario
agent_parallel = 4     # conversations at once with each agent
user_parallel = 8      # messages of the simulated user at once
judge_parallel = 2     # decisions of the judge at once

[tool.convy.agents.support_bot]
parallel = 20          # conversations at once with this agent, instead of agent_parallel
```

Use environment variables to override a setting, for example in CI.

```sh
CONVY_JUDGE_PARALLEL=1 uv run convy run support_bot
CONVY_AGENTS__SUPPORT_BOT__PARALLEL=5 uv run convy run support_bot
```

Process environment variables take precedence over the project's `.env`, then
`pyproject.toml`. Agent names are case-insensitive. An unknown key under `[tool.convy]` in
`pyproject.toml` is an error.

Concurrency limits the number of requests in progress. To also limit how often requests start,
set a requests-per-minute limit. The default is 0 (unlimited). For example, sustaining 120
requests per minute at 3 seconds per request requires at least 6 concurrent requests.

Leave some room below the provider's limit for network timing. If the user and judge share a
key, split its allowance between them. For example, with 100 requests per minute available:

```toml
[tool.convy]
user_parallel = 8
user_per_minute = 70   # with the judge's 20, 90 of the key's 100
judge_per_minute = 20
```

To override one agent's rate limit for a run:

```sh
CONVY_AGENTS__SUPPORT_BOT__PER_MINUTE=27 uv run convy run support_bot
```

Time spent waiting for a place or for the next request slot is excluded from answer times and
the agent's turn timeout. Resume uses the project's current limits and execution mode.
If these change,
convy warns that the run combines timings measured under different loads.

## Forget a run

Delete its folder.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | The command succeeded. A failed claim alone does not change the exit code. |
| 1 | An attempt had an agent error, a persistently busy agent, or a model failure. For resume, only attempts played by that command count. This code takes precedence over 3. |
| 2 | Invalid arguments, configuration, or run selection. Examples include a locked run, an ambiguous ID, or an export that cannot be written. |
| 3 | The `--fail-under` check failed: a run scored below the threshold or had no counted attempts. |
| 130 | Ctrl+C interrupted the run. Resume it to play the remaining attempts. |

In CI, fail the build when the pass rate is below 90%:

```sh
uv run convy run support_bot --fail-under 0.9
```

convy prints each agent's pass rate and the threshold, for example
`support_bot: pass rate 449 of 500 (89.8%), below 90%`.

## Build your own report

`convy run` and `convy resume` print the saved run folder. They do not generate HTML.
Use [Run from Python](python.md) to read the original records, or [Results as data](results.md)
to export tables. The `convy report` command and the `Report` and `Index` Python classes have
been removed. Previously generated standalone HTML files can still be opened as saved.
