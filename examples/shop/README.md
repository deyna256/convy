# The shop demo

Build 1.0 of a support bot follows the shop's refund, delivery and replacement policies.
Build 1.1 shortened the prompt and lost those instructions. The demo records both builds
answering the same scenarios.

- [Build 1.1 report](https://deyna256.github.io/convy/report.html)
- [Historical comparison of builds 1.0 and 1.1](https://deyna256.github.io/convy/compare.html)

The HTML in `results/` opens as saved. These recordings use an older journal format.
These are historical artifacts; current convy saves data and does not generate HTML reports.

## Run it yourself

From the repository root, copy the example settings and fill in your OpenAI-compatible gateway
URL and key.

```sh
cd examples/shop
cp .env.example .env
```

After editing `.env`, run both builds:

```sh
SHOP_BOT_BUILD=1.0 uv run --project ../.. convy run shop_bot -k 3
SHOP_BOT_BUILD=1.1 uv run --project ../.. convy run shop_bot -k 3
```

Read the new runs through `Runs` in Python or export their tables with `convy export`. For a
terminal verdict, use `uv run --project ../.. convy compare BASELINE CANDIDATE` with the two run IDs
printed above. See [Results as data](../../docs/results.md).
