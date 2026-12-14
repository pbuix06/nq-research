# nq-research

Research code for a pre-registered study of intraday momentum in CME equity-index futures.

**Status, 2026-12-14:** both pre-registered studies have run and both failed. The first
study, tagged `prereg-v1`, stopped when its positive control R1 failed (ledger T0003: the
close effect in NQ 2010-2020 has a t of 1.44; DECISIONS D-038); R2 and R3 ran for the record
(D-039, D-040). Study H1, `PREREGISTRATION_H1.md`, tagged `prereg-h1-v1` and begun after
those results were seen, tested the opening-range rule on NQ 2010-2021: mu_sym -0.010 range
units, t -0.81, all three gates failed (T0006, D-042). No trading claim is made or implied.

Built and tested: governance, statistics, the fetch layer, curated NQ bars (continuous and
per-contract; 5,431,940 one-minute bars for 2010-2026), the session calendar, data checks,
one year of NQ trades and quotes with the spread measured by half-hour (docs/COSTS.md), a
session-loop backtester with two fill models, the power analysis (docs/POWER.md), the three
controls, and the readout scripts.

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
| `src/imom/data/fetch.py`, `manifest.py`, `adopt.py` | Quote-first downloads with a cost guard, adoption of legacy files, a SHA-256 manifest per dataset |
| `src/imom/data/curate.py`, `store.py` | Curated `bars_1m` table rebuilt from raw files; `load_bars` is the only door for analysis code |
| `src/imom/data/validate.py` | Integrity rules for bars and a spike screen; counts and flagged bars only |
| `src/imom/market/` | Cash-session calendar, contract expiries, the sessions table (bar counts, contract held, roll switches), and the roll check |
| `configs/sessions_xnys.csv` | The frozen session calendar, 2010-2027 |
| `docs/DATA_QUALITY.md` | What the data checks found, including the vendor's gaps |
| `docs/COSTS.md` | The quoted spread by half-hour, the fees, and where a stop at the level fills, measured from one year of NQ quotes |
| `src/imom/features/` | Range unit and session returns, each stamped with the time it is known; returns on market data wait for the pre-registration tag |
| `src/imom/costs/` | Quoted spread per session and half-hour from the trade-and-quote records, the fee table, and the two cost models (tick floor, measured spread) |
| `src/imom/execution/` | Fill model a: fills decided from bars alone (stops at the level, market orders at the bar's close). Fill model b: fills decided from trades and quotes, always the worst the records show |
| `src/imom/readouts/` | The three readouts of the go/no-go decision (positive control, cost floor, placebo decomposition), and study H1 (`h1.py`); each runs once, after its tag |
| `src/imom/backtest/` | The session loop (bars in, fills out), the trades table, and a fill-by-fill account that checks it |
| `configs/fees.yaml` | Commission, exchange and regulatory fees per contract and side, with the date they were checked and the sources |
| `src/imom/core/` | Shared types: bar, order, session, and what a rule may ask of its context |
| `src/imom/strategy/` | The two rules in event-driven form (`OrbStrategy`, `CloseMomentumStrategy`), the opening-range detector, a decision replay for look-ahead tests, and `orb_reference`, the short vectorised version the engine must match |
| `scripts/` | Adopt the legacy NQ bars, rebuild the curated tables, make the calendar, run the checks, inventory earlier trials |
| `src/imom/stats/` | Newey-West errors, stationary bootstrap, Holm correction, power and minimum detectable effect, each pinned to a reference in tests; the three controls (sign randomisation, time-shifted range, shuffled predictor), calibrated on synthetic martingales |
| `docs/POWER.md` | Sample sizes, the spread of the opening-range payoff in range units, and what each test can detect |
| `configs/partitions.yaml` | Which instrument and date ranges are open, sealed for confirmation, or held out |
| `PREREGISTRATION.md` | The claims, definitions, tests, gates and readout rules. A draft until the owner signs and tags it |
| `configs/study.yaml` | The same parameters in the form code reads; a test keeps it in step with the code defaults and the partitions |
| `PREREGISTRATION_H1.md`, `configs/study_h1.yaml` | Study H1, the opening-range test on NQ 2010-2021, begun after the first study stopped. Signed and tagged `prereg-h1-v1`; ran once and failed (D-042) |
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

Licensed Databento data never enters git; `data/` is ignored.

```bash
uv run python scripts/adopt_legacy_nq_bars.py   # once: copy the legacy NQ bars into data/sealed/ and data/raw/
uv run python scripts/build_curated.py          # rebuild data/curated/bars_1m from the raw copy
uv run python scripts/build_sessions.py         # rebuild data/curated/sessions from the bars and the calendar
uv run python scripts/validate_bars.py          # integrity checks and the spike screen
uv run python scripts/check_rolls.py            # continuous series vs per-contract data, 2022-2026
uv run python scripts/reproduce_october.py      # opening-range rule on 2022-2026; recorded in the ledger first
uv run python scripts/adopt_legacy_nq_quotes.py # once: copy the legacy NQ trade-and-quote files into data/raw/ (1.1 GB)
uv run python scripts/build_quotes.py           # rebuild data/curated/quotes_l1, one file per trade date
uv run python scripts/validate_quotes.py        # quote checks, quotes against the bars, and where the bars cut the minute
uv run python scripts/build_cost_tables.py      # spread and crossing cost per session and half-hour
uv run python scripts/build_session_features.py # range unit on the development window (returns only after the tag)
uv run python scripts/show_costs.py             # what a round trip costs under each cost model
uv run python scripts/check_engine.py           # engine against the vectorised reference on 2022-2026; agreement counts only
uv run python scripts/compare_fill_models.py    # fill model b against a on the quote year: gaps in ticks, no payoff
uv run python scripts/power_table.py            # sample sizes, payoff spread in range units, power table; no mean payoff
uv run python scripts/readout_r1.py             # after the tag only: positive control (opens NQ 2010-2020)
uv run python scripts/readout_r2.py             # after the tag and R1: cost floor on the quote year
uv run python scripts/readout_r3.py             # after the tag: placebo decomposition on NQ 2022-2026
uv run python scripts/readout_h1.py             # after the tag prereg-h1-v1 only: study H1 (opens NQ 2010-2021 for H1)
```

The legacy folders next to this one are only read, never modified. No data purchase is
needed before the go/no-go decision; see `DECISIONS.md` D-013.
