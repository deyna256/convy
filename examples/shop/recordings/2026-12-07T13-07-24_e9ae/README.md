# GPT Luna: all six shop scenarios

Recorded on 2026-12-07 using `openai/gpt-6-luna` as bot, simulated user and judge.
Two prompts, six scenarios, three attempts each: 36 attempts, no model or agent errors.
The run resumed after the first three saved attempts; completed attempts were not repeated.

| Scenario | Baseline passed | Candidate passed |
|---|---:|---:|
| damaged-item | 3/3 | 0/3 |
| delivery-abroad | 2/3 | 0/3 |
| refund-no-number | 3/3 | 2/3 |
| topic-change | 3/3 | 3/3 |
| unknown-answer | 2/3 | 0/3 |
| vague-start | 3/3 | 3/3 |

These are saved judge decisions from a small sample, not a reliable failure-rate estimate.
Review the original conversations in `attempts.jsonl`; model judges can make mistakes.
The README animation shows the separate delivery run `2026-12-07T13-06-13_ce65`.
Both journals here are unchanged copies of the saved run.
