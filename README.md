<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/deyna256/convy/main/docs/assets/mark-dark.svg">
  <img alt="convy" src="https://raw.githubusercontent.com/deyna256/convy/main/docs/assets/mark-light.svg" height="72">
</picture>

<h3>Catch agent regressions. Test on your terms.</h3>

<p>You choose how users talk to your agent and how success is checked.<br>
convy runs the conversations and records every attempt, ready for your own analysis.</p>

[![PyPI](https://img.shields.io/pypi/v/convy)](https://pypi.org/project/convy/)
[![Python](https://img.shields.io/pypi/pyversions/convy)](https://pypi.org/project/convy/)
[![CI](https://github.com/deyna256/convy/actions/workflows/ci.yml/badge.svg)](https://github.com/deyna256/convy/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/deyna256/convy/blob/main/LICENSE)

[Quick start](https://github.com/deyna256/convy#quick-start) ·
[Docs](https://github.com/deyna256/convy/tree/main/docs) ·
[Changelog](https://github.com/deyna256/convy/blob/main/CHANGELOG.md)

</div>

A prompt or model change can break a working agent. Run conversation tests before you ship,
and read any failures.

[![GPT Luna shop bot promises delivery outside the shop's area](https://raw.githubusercontent.com/deyna256/convy/main/docs/assets/shop-run.gif)](https://github.com/deyna256/convy/blob/main/docs/assets/shop-run.mp4)

A shorter prompt promises delivery to Canada. The shop only ships to the EU.
In this GPT Luna run, the original prompt passes 3/3 attempts; the shorter one passes 0/3.
API waits are shortened in the recording.
[See the test](https://github.com/deyna256/convy/blob/main/examples/shop/scenarios/orders/delivery-abroad.yaml) ·
[Run the example](https://github.com/deyna256/convy/tree/main/examples/shop) ·
[Read a failure](https://github.com/deyna256/convy/blob/main/examples/shop/recordings/2026-12-07T13-06-13_ce65/failure.txt) ·
[Full results](https://github.com/deyna256/convy/tree/main/examples/shop/recordings/2026-12-07T13-07-24_e9ae)

- **Your agent:** connect its API or Python client.
- **Your tests:** use models or code to play the user and check replies.
- **Your results:** keep conversations, test results, response times and token counts when provided.

## Quick start

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run:

```sh
uvx convy init my-bench
cd my-bench
uv run convy run echo --smoke
```

This checks the installation without an API key.

<details>
<summary><strong>Run your first conversation test</strong></summary>

```sh
cp .env.example .env
```

For OpenAI, put your API key in `.env`:

```dotenv
GW_BASE_URL=https://api.openai.com/v1
GW_API_KEY=your-openai-api-key
```

Then run:

```sh
uv run convy run example --scenarios clarify-backup -k 3
```

The three conversations and test results are saved in `results/`. This uses paid API credits.
For other OpenAI-compatible APIs, change the URL and model names in `models.py` and `agents/example.py`.

</details>

## Make it yours

| You want to… | Start here |
|---|---|
| Test an existing agent | [Connect its API or client](https://github.com/deyna256/convy/blob/main/docs/agents.md) |
| Set test rules | [Write scenarios](https://github.com/deyna256/convy/blob/main/docs/scenarios.md) and [choose how to check replies](https://github.com/deyna256/convy/blob/main/docs/judge.md) |
| Build testing into your tool | [Use the Python API](https://github.com/deyna256/convy/blob/main/docs/python.md) and [read the results](https://github.com/deyna256/convy/blob/main/docs/results.md) |

Fail CI if fewer than 90% of attempts pass:

```sh
uv run convy run example -k 3 --fail-under 0.9
```

[Inspect a failed test](https://github.com/deyna256/convy/blob/main/docs/results.md#inspect-failed-claims) ·
[Stop and resume](https://github.com/deyna256/convy/blob/main/docs/runs.md) ·
[Write your own user](https://github.com/deyna256/convy/blob/main/docs/users.md)

---

Alpha: the Python API and file format may change before 1.0.
Project files run as Python code; only run projects you trust.

[MIT](https://github.com/deyna256/convy/blob/main/LICENSE) ·
[Contribute](https://github.com/deyna256/convy/blob/main/CONTRIBUTING.md) ·
[Code of Conduct](https://github.com/deyna256/convy/blob/main/CODE_OF_CONDUCT.md) ·
[Security](https://github.com/deyna256/convy/blob/main/SECURITY.md)
