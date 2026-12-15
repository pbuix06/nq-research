# Intraday momentum in Nasdaq-100 futures: a pre-registered falsification study

Phong Bui, December 2026

I tested two intraday patterns in CME Nasdaq-100 E-mini futures (NQ): the close effect (the
return up to 15:30 New York continuing into the 16:00 close) and an opening-range breakout
I had found in an October 2026 exploration of 2022-2026. Each test was written down,
signed and tagged in git before the data it used was opened, and each ran once. **Both
failed.** The breakout's 2022-2026 result does not carry back to 2010-2021, and the close
effect in NQ is too weak to confirm. No trading claim is made or implied.

Results site: https://pbuix06.github.io/nq-research/

## Results

| Test | Data | Question | Result |
| --- | --- | --- | --- |
| R1, positive control (confirmatory) | NQ 2010-07-06 to 2020-12-31, 2,530 sessions | Does the return to 15:30 predict the last half-hour (the published close effect)? | **Fail.** Slope 0.0113, Newey-West t 1.44, one-sided p 0.075; the line was t >= 2 |
| R3, placebo decomposition (exploratory) | NQ 2022-02-01 to 2026-06-23, 1,074 sessions | Is the breakout result specific to the 09:30 range? | On that window, yes: 0.061 range units a trade against 0.010 for an 11:00 range. The window was already searched, so this is not evidence |
| R2, cost floor (exploratory) | One year of NQ trades and quotes, 245 sessions | Would realistic costs leave room? | A round trip costs 3.55 index points with pessimistic fills and fees, under the line of 5.45 |
| H1, opening-range rule (confirmatory, second pre-registration) | NQ 2010-07-06 to 2021-12-31, 2,805 sessions | Does the first break of the 09:30-10:00 range carry direction to the close? | **Fail.** -0.010 range units a trade, t -0.81, p 0.79; all three gates failed |

Payoffs are in range units (RU): points divided by the median 09:30-16:00 range of the
previous 20 sessions, so that 2010 and 2026 are comparable. The opening-range statistic is
mu_sym, the average of the long-side and short-side mean payoffs, so a market that drifts
one way cannot pass for a signal. Each result in the table is a row in
`TRIAL_LEDGER.jsonl` (trials T0003 to T0006).

What the results show:

- The breakout found on 2022-2026 (+13.6 points a trade before costs, t 2.56) is absent in
  2010-2021. The 95% interval for mu_sym there, -0.033 to +0.014 RU, excludes even a
  quarter of the 2022-2026 effect. Whether that effect belonged to its window or came from
  searching it (at least 150 earlier result sets of the same family), the data cannot say.
- The close effect in NQ is positive but small. The published pooled slope for
  equity-index futures, 0.042 (Baltussen, Da, Lammers and Martens, JFE 2021), lies outside
  R1's interval of -0.004 to 0.028.
- Profitability net of costs cannot be confirmed on history here: quotes exist for one
  year only, and that year lies in the window already searched.

## Ground rules

- Every claimed edge is a hypothesis to be killed cheaply. A result that looks too good is
  a bug until shown otherwise.
- Research decisions (claims, definitions, samples, costs, pass lines) are frozen in a
  signed pre-registration and a git tag before the confirmatory data is read.
  `PREREGISTRATION.md` (tag `prereg-v1`) covers the first study; `PREREGISTRATION_H1.md`
  (tag `prereg-h1-v1`) the second, which states that it was begun after the first study's
  results were seen.
- Sealed data is opened only through `imom.data.seal.SealGuard`, and only after an `unseal`
  row in the ledger cites the tag's commit.
- Every statistic that could be read as evidence is a trial: one row in the append-only,
  hash-chained ledger, failures included, written before the result is printed.
- Reported numbers come from committed code on a clean tree. Features use only data known at
  decision time. Raw data is never overwritten, and nothing is silently dropped or filled.
- Licensed data and secrets never enter git. Tests run offline on synthetic data.

## Steps, in order

Each step has an entry in `DECISIONS.md` (D-001 to D-042), written as the work was done.

1. **Data custody and quality** (D-001 to D-023). 5,431,940 one-minute NQ bars for
   2010-2026 under SHA-256 manifests, a frozen NYSE session calendar, the vendor's roll
   mapping checked against per-contract data, and the gaps found (`docs/DATA_QUALITY.md`).
2. **The October numbers reproduced** (D-024, D-025). New code gives the same opening-range
   numbers as the exploration, and an inventory counts the earlier trials of that family.
3. **Costs measured** (D-026, D-029). The NQ quote is about two ticks wide, not one, so
   measured costs run 25% to 40% above a one-tick floor (`docs/COSTS.md`).
4. **Rules and backtester** (D-027, D-028, D-030). Both rules in event-driven form; the
   engine matches a short vectorised reference on all 1,091 development sessions.
5. **Where a stop really fills** (D-031, D-032). The first trade through an opening-range
   level is already a tick beyond it; under pessimistic fills a stop pays a median of 9
   ticks.
6. **Power** (D-033). What each test can detect, from bar counts only, before anything was
   unsealed (`docs/POWER.md`).
7. **Controls** (D-034). Sign randomisation, a time-shifted range and a shuffled predictor,
   each calibrated to reject 4.8% to 5.4% of synthetic martingales at a nominal 5%.
8. **Pre-registration** (D-035 to D-037). 23 choices settled; the readout scripts written
   and tested on synthetic repositories; signed and tagged `prereg-v1` on 2026-12-14.
9. **R1 failed** (D-038). An audit declared in advance rebuilt the sample independently and
   found no defect, so the study stopped.
10. **R2 and R3 for the record** (D-039, D-040), decided before either was seen.
11. **H1 as a second study** (D-041, D-042). Pre-registered, tagged `prereg-h1-v1`, run
    once: failed on all three gates.

## Repository

| Path | Contents |
| --- | --- |
| `PREREGISTRATION.md`, `PREREGISTRATION_H1.md` | The two signed pre-registrations, as tagged |
| `DECISIONS.md` | Every engineering and process decision, dated, with its reason |
| `TRIAL_LEDGER.jsonl` | The trial ledger: adoptions, unseals, data access and results |
| `configs/` | Session calendar, partitions (open, sealed, held out), fees, and the frozen study parameters |
| `docs/` | Data quality, measured costs, power |
| `src/imom/ledger/`, `src/imom/data/seal.py` | The ledger and the sealed-data guard |
| `src/imom/data/`, `src/imom/market/` | Custody, curated bars and quotes, data checks, sessions, contracts and rolls |
| `src/imom/features/`, `src/imom/strategy/` | Range unit and session returns; the two rules and the vectorised reference |
| `src/imom/backtest/`, `src/imom/execution/`, `src/imom/costs/` | Session-loop engine and accounting, the two fill models, fees and spread costs |
| `src/imom/stats/` | Newey-West, stationary bootstrap, Holm, power, and the three controls, each pinned to a reference in tests |
| `src/imom/readouts/` | The readouts R1 to R3 and H1; each refuses to run without its tag and runs once |
| `scripts/` | Command-line entry points, listed below |
| `ledger/` | Inventory of trials run before this repository existed |
| `tests/` | Unit and property tests on synthetic data |
| `site/` | The results site: a Quarto dashboard that reads the ledger and `docs/` and draws the charts with plotly |

## Running it

```bash
uv sync
uv run pytest
uv run pytest -m "not slow"
```

The tests need no network, no API key and no market data. The pipeline, in order:

| Script | What it does |
| --- | --- |
| `make_session_calendar.py`, `inventory_legacy_trials.py` | Generate the frozen calendar; count the earlier trials in my legacy folders |
| `adopt_legacy_nq_bars.py`, `adopt_legacy_nq_quotes.py` | Copy the licensed NQ files into `data/` with a manifest and a ledger row |
| `build_curated.py`, `build_sessions.py`, `build_quotes.py` | Rebuild the curated bars, sessions table and quotes |
| `validate_bars.py`, `check_rolls.py`, `validate_quotes.py` | Integrity checks, the roll check and the quote checks |
| `reproduce_october.py` | The October opening-range numbers on 2022-2026 (exploratory, recorded first) |
| `build_cost_tables.py`, `show_costs.py` | Spread by half-hour and the cost of a round trip |
| `check_engine.py`, `compare_fill_models.py` | Engine against the reference; fill model b against a |
| `build_session_features.py`, `power_table.py` | Range unit; sample sizes and power |
| `readout_r1.py`, `readout_r3.py`, `readout_r2.py`, `audit_r1.py` | The first study's readouts and the R1 audit |
| `readout_h1.py` | Study H1 |

Run each with `uv run python scripts/<name>`.

The results site reads only files committed here (the ledger, `docs/COSTS.md`, `docs/POWER.md`,
`ledger/legacy_inventory.jsonl`) and computes no new statistic. To preview it locally and to
publish it to GitHub Pages:

```bash
cd site
uv run --group site quarto preview
uv run --group site quarto publish gh-pages
```

## Data

Databento GLBX.MDP3: continuous NQ one-minute bars for 2010-06 to 2026-06, per-contract bars
for 2022-2026, and one year of trades with top-of-book quotes (2025-06-23 to 2026-06-23).
The data is licensed and not in this repository; `data/` is git-ignored. The adoption
scripts copy it from my earlier research folders, which are only read. Anyone else needs
the same files from Databento.

## Limits

- NQ only. ES, RTY and YM were never bought, so the post-publication and leveraged-ETF tests
  of the first study did not run.
- The 2010-2021 roll mapping was not checked against per-contract data, which is not on
  disk for those years.
- Variants tried by hand in the October exploration were not recorded, so the trial count
  is a lower bound.
