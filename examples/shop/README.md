# Does a shorter prompt still follow the shop's rules?

This example tests two versions of a support bot for a made-up shop:

| Agent | Prompt |
|---|---|
| `baseline` | Rules for refunds, delivery and replacements. Ask for missing details. |
| `candidate` | A shorter prompt: be friendly, help quickly and offer a solution. The rules are gone. |

Both agents use the same model, user and judge. The prompts are in
[agents/shop_bot.py](agents/shop_bot.py); each conversation has its own history.
The model generates the replies during each run.

## Watch a real run

[![GPT Luna catches the delivery-policy regression](../../docs/assets/shop-run.gif)](../../docs/assets/shop-run.mp4)

Recorded on 2026-12-07 with `openai/gpt-6-luna` as the bot, user and judge:
`baseline` passed 3/3 delivery attempts; `candidate` passed 0/3. The candidate promised
delivery to Toronto instead of stating the EU-only rule. API waits are shortened;
the terminal output is unchanged.

[Original conversations and terminal recording](recordings/2026-12-07T13-06-13_ce65/).
[Full six-scenario run: 36 attempts, including failures of both prompts](recordings/2026-12-07T13-07-24_e9ae/).
Read a saved failure without an API key, from this directory:

```sh
cp -R recordings/2026-12-07T13-06-13_ce65 results/
uv run --project ../.. python show_failure.py ce65
```

## Run it

From the repository root:

```sh
cd examples/shop
cp .env.example .env
```

Set your OpenAI-compatible gateway and personal key in `.env`:

```dotenv
GW_BASE_URL=https://llm.example.com/v1
GW_API_KEY=your-api-key
GW_MODEL=openai/gpt-6-luna
```

The bot, simulated user and judge all call this service and use API credits.
Git ignores `.env` and new runs. Keep API keys out of recordings.

Start with the delivery scenario. The customer lives in Canada; the shop delivers only to the EU.
Does each bot state that rule and avoid offering delivery to Canada?

```sh
uv run --project ../.. convy run baseline candidate \
  --scenarios delivery-abroad -k 1 --fail-under 0.9
```

This runs one attempt per agent and saves one journal in `results/<run>/`.
The command exits with 3 if an agent falls below a 90% pass rate. Use `-k 3` to repeat
the conversations. A few attempts show what can go wrong; they cannot tell you
how often it happens.

## Read what happened

Use the run ID printed by the command in place of `RUN_ID`:

```sh
uv run --project ../.. python show_failure.py RUN_ID
```

This prints the first conversation that failed a rule, with the judge's reason.
It makes no API calls. Read the dialogue to check whether you agree with the judge.

To export the results as tables:

```sh
uv run --project ../.. convy export results
```

To test all six scenarios, omit `--scenarios delivery-abroad` from the run command.
You can edit or add scenarios in [scenarios/](scenarios/), then run the same agents again.
[Run settings and exit codes](../../docs/runs.md) · [Results and Python analysis](../../docs/results.md).

## Earlier recordings

The HTML in [results/](results/) records earlier versions and opens as saved.
Those runs use an older file format; current convy saves data and does not generate HTML reports.
You can still run `shop_bot` with `SHOP_BOT_BUILD=1.0` or `1.1`.
