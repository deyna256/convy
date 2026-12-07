# GPT Luna delivery comparison

Recorded on 2026-12-07 with the repository's `baseline`, `candidate` and `delivery-abroad`
scenario. The bot, simulated user and judge used `openai/gpt-6-luna`.

```sh
uv run --project ../.. convy run baseline candidate --scenarios delivery-abroad -k 3 --fail-under 0.9
```

Baseline: 3/3 attempts passed. Candidate: 0/3. Exit code: 3. No agent or model failures.
These six conversations demonstrate the prompt difference; they do not establish a reliable failure rate.

[Read a failed conversation as plain text](failure.txt), printed by `show_failure.py ce65`.

`run.json` and `attempts.jsonl` are unchanged copies of the saved run. `terminal.cast` is the
original terminal recording with its original timing. The README GIF and MP4 shorten idle
waits to 1.5 seconds and hold the final frame for six seconds; terminal output is unchanged.
Render with asciinema agg, `--theme github-dark --font-size 16 --line-height 1.25 --rows 22
--idle-time-limit 1.5 --last-frame-duration 6`.

Review the conversations as well as the scores: the judge accepted a delivery estimate for
Toronto under the second claim in candidate attempts 1 and 3. That decision is questionable;
both attempts still failed the explicit EU-only claim. The recording shows the saved verdicts
without correcting or replacing them.
