# nq-research

Research code for a pre-registered study of intraday momentum in CME equity-index futures.

**Status, 2026-12-10:** week 1 of milestone 1. The governance layer and the statistics
utilities exist and are tested. This code has loaded no market data and has produced no result.

## The question

1. Does the return from the previous close to 15:30 New York continue into the 16:00 close
   in NQ, ES, RTY and YM after 2010?
2. Does that continuation scale with leveraged-ETF rebalancing flow?
3. Is any of it larger than retail trading costs?

The opening-range breakout is kept as one falsification test. The expected outcome is a
well-bounded null; the study is designed so that a null is a reportable result.

Specification: https://claude.ai/artifact/UppaRRWoM5BEKaRUYtSYzR (private). Its research
decisions are copied into `PREREGISTRATION.md` and tagged before any confirmatory data is loaded.

## What is here

| Path | Purpose |
| --- | --- |
| `src/imom/ledger/` | Append-only, hash-chained trial ledger; trials can only be recorded from a clean git tree |
| `src/imom/data/seal.py` | Sealed-data guard: default-deny access to the sample partitions |
| `src/imom/stats/` | Newey-West errors, stationary bootstrap, Holm correction, each pinned to a reference in tests |
| `configs/partitions.yaml` | Which instrument and date ranges are open, sealed for confirmation, or held out |
| `ledger/` | Inventory of trials run before this repository existed |
| `TRIAL_LEDGER.jsonl` | The ledger itself |
| `DECISIONS.md` | Engineering decisions, dated, with reasons |
| `CLAUDE.md` | Working rules for AI assistance in this repository |

## Run the tests

```bash
uv sync
uv run pytest                  # everything
uv run pytest -m "not slow"    # skip the simulations
```

Tests need no network, no API key and no market data.

## Data

Licensed Databento data never enters git; `data/` is ignored. Put your own key in `.env`
(see `.env.example`). Until the data layer is built, the legacy folders next to this one
are read in place and never modified.
