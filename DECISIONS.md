# Decisions log

Engineering and process decisions, oldest first. Research decisions are frozen in
`PREREGISTRATION.md` and `PREREGISTRATION_H1.md`.

## D-001 Repository and legacy folders (2026-12-10)
New work lives in `~/projects/nq-research`. The four legacy futures folders stay exactly
where they are and are only read. Moving them into `_archive/` is not done:
`futures-orderflow-trading/trade-log.xlsx` is the live P0 log, and scripts in that folder
have calendar duties (the tick-data pull, the MBP-10 archive).

## D-002 Ledger format (2026-12-10)
`TRIAL_LEDGER.jsonl` is append-only JSON Lines with a SHA-256 hash chain.
Reason: the pre-registrations in the legacy folders rest on file timestamps, which a
reviewer cannot check. A chained ledger inside git makes the order of events checkable.
Cost: a row can never be corrected, only superseded by a later row.

## D-003 Earlier trials are inventoried, not appended (2026-12-10)
Trials run before this repository existed are listed in `ledger/legacy_inventory.jsonl`,
which `scripts/inventory_legacy_trials.py` regenerates from the legacy folders.
Once I have reviewed it, its file hash goes into the ledger as one row.
Reason: classifying old results needs judgment, and an append-only ledger
cannot absorb corrections.

## D-004 Seal guard (2026-12-10)
Access is default-deny, and unsealing is per partition and per hypothesis.
Reason: H2a runs on NQ 2010-2020 at milestone 1, while H1 uses an overlapping window and
must stay sealed until the go decision. One switch per partition would open both.
The guard is a tripwire, not a lock; reading sealed files directly is a visible bypass.

## D-005 Dependencies (2026-12-10)
Runtime: numpy, pyyaml. Test-only: pytest, hypothesis, statsmodels (reference
implementation). polars, duckdb, databento, exchange-calendars and pydantic arrive with
the tasks that need them (B1-B5), one at a time.

## D-006 Inference conventions, provisional (2026-12-10)
Newey-West with the Bartlett kernel and no small-sample correction; one-sided p-values
from the normal distribution. Bootstrap intervals are percentile intervals from the
stationary bootstrap. Both are provisional until experiment 12 in the spec (coverage on
development-like series) has run.

## D-007 Bootstrap coverage, first measurement (2026-12-10)
Simulated coverage of nominal 95% intervals for a zero mean, n = 400, 600 simulations
(Monte Carlo standard error about 0.009):

| Series | Percentile stationary bootstrap, block 10 | Newey-West normal interval |
| --- | --- | --- |
| Independent, heavy tails (t, 5 df) | 0.942 | 0.960 |
| GARCH(1,1), persistence 0.95 | 0.917 | 0.935 |
| AR(1), coefficient 0.3 | 0.922 | 0.927 |
| GARCH(1,1), n = 1,400 | 0.932 | 0.932 |

Reading: both intervals are a little too narrow when volatility clusters, more so in
small samples. That matters most for the forward check (about 170 sessions) and little
for the large confirmatory samples. Nothing is changed yet. Experiment 12 repeats this
on series shaped like the development data and then chooses between the percentile
interval, a studentized interval and a longer block. The shortfall is pinned by a
strict expected-failure test in `tests/unit/test_bootstrap.py`.

## D-008 Fetch layer is vendor-neutral; the Databento adapter comes separately (2026-12-10)
`imom.data.fetch` holds the cost guard and custody logic and talks to a `VendorClient`
protocol. Tests use a fake client, so they need no network, key or vendor package.
The real adapter (`imom/data/databento.py`) is written once the
`databento` dependency is needed. Deviation from the spec: it listed one `databento.py` module.

## D-009 Storage layout (2026-12-10)
`data/raw/<fetch date>/<dataset id>/` or `data/sealed/<fetch date>/<dataset id>/`.
Dated snapshot folders follow my rule from `quant-research`: raw data is never
overwritten, a re-fetch gets a new dated folder. A dataset goes to `sealed/` as soon as
it touches one sealed partition. Each folder carries `imom_manifest.json` (named so it
cannot collide with Databento's own `manifest.json`).

## D-010 Download policy (2026-12-10)
Default deny covers downloads: an instrument must be declared in `partitions.yaml`
before it can be fetched. `xidx_confirm` (ES, RTY, YM) carries
`fetch_requires_tag: prereg-v1`, so those instruments cannot be downloaded before the
pre-registration tag exists. Every fetch writes a ledger row; with the tag commit this
makes "tagged first, downloaded second" checkable.

## D-011 UTC dates are treated as session dates at partition boundaries (2026-12-10)
OPEN, to confirm at pre-registration. Requests are in UTC calendar dates and
partitions in session dates. Regular trading hours sit inside one UTC date, so the two
agree for every bar the hypotheses use. They differ for overnight bars: the evening of
2026-06-23 UTC belongs to the session of 2026-06-24, the first forward-holdout session.
No hypothesis uses overnight bars, so this is accepted for now.

## D-012 Lesson: `.gitignore` hid source files (2026-12-10)
The pattern `data/` matched `src/imom/data/`, so the first commit lacked the seal guard.
Fixed to `/data/`. `tests/unit/test_repo_hygiene.py` now fails if git ignores any file
under `src`, `tests`, `scripts`, `configs` or `ledger`.

## D-013 No purchase for milestone 1; the vendor's roll mapping is used (2026-12-10)
I cancelled all Databento plans. Milestone 1 runs
only on data already on disk. Dropped: backlog task B3 (per-contract NQ bars for
2010-2021 and definitions) and A5 (the December tick-data pull). The front contract on
each day is the vendor's `NQ.v.0` mapping, read from the `instrument_id` on every bar.
Databento documents that rule as ranking contracts by the previous day's volume, which
does not look ahead. Task B6 becomes: check the rule against the per-contract NQ.FUT
file for 2022-2026 that is on disk (18 rolls).
Residual risk: for 2010-2021 the rule rests on the vendor's documentation plus that check.
NQ's tick (0.25) and multiplier ($20) are constants and expiries are third Fridays of the
quarterly months, so no definitions are needed. The Databento adapter and the `databento`
dependency wait for January, when ES, RTY and YM bars would be the first purchase.

## D-014 Dependencies approved (2026-12-10)
polars, duckdb, exchange-calendars. polars 2.2.0 is added now. The other two are added
when a task first uses them.

## D-015 Trade dates; closes D-011 for loading (2026-12-10)
`bars_1m` carries `trade_date`: a bar stamped 18:00 New York or later belongs to the next
calendar day. `load_bars` filters and seals by trade date. Consequence: the adopted file
ends at 23:59 UTC on 2026-06-23, and its last two hours belong to trade date 2026-06-24.
Those bars are sealed with the forward holdout. Downloads and adoption still route by UTC
date, which only decides the storage folder. Holiday sessions that span two calendar
days are left to the sessions table (B5).

## D-016 Adopting legacy data (2026-12-10)
Legacy files are copied into the dated store, hashed into a manifest and logged with an
`adopt` ledger row. The folder is dated by the newest file modification time; the quoted
cost is unknown and stored as null. `nq_presample` and `xidx_confirm` now start on
2010-06-06, the vendor's first CME day, so every bar on disk is declared. That seals more
data; it opens none.

## D-017 `bars_1m` layout (2026-12-10)
`data/curated/bars_1m/<root>/<year of trade date>.parquet` plus `_build.json` (source
manifest hash, code commit, row counts, file hashes). `load_bars` re-hashes the files it
reads against that report unless told not to. Deviation from the spec: no `raw_symbol`
column; contract names belong to the contracts table (B6).
First build: 5,431,940 bars, identical to the source count; trade dates 2010-06-07 to
2026-06-24 (4,134 days); 66 contracts in 66 runs, which matches the 65 roll switches in
the legacy roll list; no minute appears under two contracts.

## D-018 Read-only git queries (2026-12-10)
`git_state` calls `git --no-optional-locks`, so asking for the status never takes the
index lock.

## D-019 The session calendar is the stock exchange's, frozen in a file (2026-12-10)
A session of the study is a New York Stock Exchange day, 09:30 to 16:00 New York (13:00 on
an early close). Reason: every hypothesis is about the cash session, and the close effect
is tied to rebalancing at the cash close. Futures-only holiday sessions are not sessions.
The calendar is committed as `configs/sessions_xnys.csv`, generated once from
exchange_calendars 4.13.4, so a library upgrade cannot change which days count.
`exchange-calendars` is therefore a development dependency: it generates the file and a
test compares the file with the library. The spec said "CME sessions"; this reading is
to be confirmed at pre-registration.

## D-020 Sessions table and a structure-only door (2026-12-10)
`load_bar_structure` returns timestamps and contract ids, never a price or a volume, and is
allowed on sealed data. The sessions table (`data/curated/sessions/<root>.parquet`) is built
from it: bar counts per cash session, the contract held, roll switches. Roll-switch
sessions are found from the data (first session on a new `instrument_id`), 65 of them,
each 1 to 4 days before the third-Friday expiry.

## D-021 Vendor gaps found; nothing dropped or filled yet (2026-12-10)
The bar file has no data at all for six cash sessions in 2014 and loses most of two in 2020;
four sessions in March 2020 lack the minutes of the circuit-breaker halts; eight early
sessions lack 1 to 4 thin minutes. Details and evidence: `docs/DATA_QUALITY.md`.
Nothing is excluded in code yet. Which sessions are usable is a research decision for the
pre-registration; the proposal is "full days with all 390 bars".

## D-022 Price checks and the spike screen (2026-12-11)
`imom.data.validate` has six rules a bar must satisfy on its own and one screen for
unusual bars. All six rules score zero on the 5,431,940 NQ bars.
Screen parameters, from the spec: 20 times the median of the previous 1,440 one-minute
moves (about one trading day), with one tick as the floor. Pairs are only compared within
one contract and one minute apart, so session breaks and rolls never count as moves.
The screen may run on sealed data because its output is a list of times and unsigned
ratios, which cannot be turned into a test of any hypothesis.
Result: 3,080 flags, dominated by scheduled announcements; no bar classified as an error.
The spec asked for each flag to be classified by hand. That was not done for 3,080 bars;
they were classified by rule (time of day, whether the move stays) and the 193 that
revert inside cash sessions are listed in the report for anyone who wants to look.

## D-023 Roll check passed; second dataset adopted (2026-12-11)
The per-contract NQ file for 2022-2026 (`NQ.FUT`, already on disk in `order-flow`) was
adopted (ledger row 3) and curated as `bars_1m_contracts`, outright contracts only.
`scripts/check_rolls.py` then tested D-013 on the open development window:
all 1,576,645 continuous bars equal the contract's own bars; all 17 roll switches were
decided by earlier data. So for 2022-2026 the vendor's `NQ.v.0` mapping is confirmed free
of look-ahead.
Two things to know. The vendor switches one day later than its documented rule (two days
after the new contract first leads in volume, not one), so the series holds the expiring
contract for a day or two each quarter. And 2010-2021 remains unchecked directly; the
only evidence there is that all 65 switches fall 1 to 4 days before expiry.
The October 2026 exploration used a different rule (highest volume in the same session),
which rolls earlier. Task B7 must rebuild that rule to reproduce the October numbers.

## D-024 Reproducing the October numbers: two pre-declared runs (2026-12-11)
`imom.strategy.orb_reference` implements the opening-range first-break rule as frozen in
the spec, with these readings of points the October note left open: a bar must trade
strictly above (below) the level to count; a bar that breaks both sides voids the day;
a session is a full stock-exchange day with all 390 bars. Nine hand-worked cases pin it.
The October roll rule (highest volume in the same session, never backward) is rebuilt in
`imom.market.rolls` for this purpose only. Its structure reproduces the note exactly:
1,576,854 bars, 1,152 trade dates, 18 rolls.
`scripts/reproduce_october.py` declares two runs on the development window:
A, the October series, and B, the vendor's series with roll-switch sessions removed.
Payoffs are computed only from a committed tree and each run is written to the ledger
as an exploratory trial before it is printed. No payoff had been printed or stored when
this entry was written. (One aborted test of the script computed run A in memory and
exited without showing it; the script now checks the tree before computing anything.)
If run A misses the note (trades within 1%, mean within 0.5 points),
the cause is written down; any further variant needs a new entry here first.

## D-025 October numbers reproduced; what the match does and does not show (2026-12-11)
Run on my Mac at clean commit `5f5621e`; ledger rows 4 and 5 (T0001, T0002),
both exploratory.
Run A (October series): 1,104 trades in 1,108 sessions, mean +13.90 points, t 2.64,
wins 55.2%, long +15.8, short +11.8, yearly means +7.7 to +24.9. Every line of the October
note is matched, so task B7's criterion (trades within 1%, mean within 0.5 points) is met.
Run B (vendor series, 17 roll-switch sessions removed): 1,087 trades, mean +13.63, t 2.56.
The roll rule moves the mean by 0.3 points; it is not what produces the number.
What the match shows: the new code computes what the October exploration computed.
What it does not show:
- Whether the effect is real. The legacy inventory holds at least 150 earlier result sets
  from the same family on this window. Nothing here is evidence.
- Whether the three readings in D-024 are the right ones. No bar broke both sides, no full
  session was incomplete, and touches without a break were not counted separately. The
  both-sides rule and the 390-bar rule will bind in 2010-2021 (20 incomplete sessions) and
  still need a decision in the pre-registration.
- Anything net of costs. Payoffs are before costs and assume entry exactly at the level.
  In 5 of 1,104 trades the entry bar opened beyond the level, where that fill did not exist.
For the pre-registration: the Newey-West t is larger than the plain t in both runs
(2.88 against 2.64; 2.78 against 2.56). The H1 test statistic must be the one the
pre-registration names, not whichever is larger here.
No further run of this rule on 2022-2026 is made before the placebo decomposition (R3),
which needs its own entry first.

## D-026 Quotes under custody, cost tables, and spec test 14 restated (2026-12-11)
Task B8. Built and run on the development window; no trading rule was run.

**Custody.** The 262 legacy NQ trade-and-quote files were adopted by copy into
`data/raw/2026-06-24/GLBX.MDP3_tbbo_NQ.v.0_continuous_20250623_20260624` (ledger row 6).
The two legacy copies (`futures-orderflow-trading` and `futures-order-flow`) are
byte-identical; one was adopted.

**The files are not the vendor's.** The legacy code saved a cut-down table. Missing:
instrument id, sequence number, receive time, action, flags. So the spec's `quotes_l1`
columns cannot all be filled. The curated table has `row` (position in the legacy file)
instead of a sequence number, and nothing may depend on the order of records inside one
timestamp. Which contract the records belong to is established by comparison with the
bars (docs/DATA_QUALITY.md), not read from the file. When quotes are next bought, the
vendor's own files are kept.

**Folder is `raw`, not `sealed`.** That follows the UTC-date rule of D-011. The last
file does hold two hours of the 2026-06-24 trade date (22:00 to 24:00 UTC on 23 June),
which is holdout. The curated table is written one file per trade date, so a development
request cannot open that file (tested).

**No duckdb.** polars reads one trade date at a time and the whole chain (build, checks,
cost table) runs in under a minute. The approval in D-014 stays unused.

**Spec test 14 restated: a deviation from the spec, to be confirmed.** The spec
asked for "trade price within one tick of the quote on 99.99% of records". That cannot
hold and was my error. One order can fill at several prices; each price is reported as
its own record, and every record carries the quote from before the order arrived.
Measured: 95.52% of records. The line is restated for orders (records sharing a timestamp
and a side, judged by their best-priced fill): 99.9972% of 59,972,961 orders start within
one tick of the quote and 99.949% exactly at it. The other two lines of test 14 hold as
written: bid at or below ask 99.999984%, side stated 99.999984%.

**Cost tables are a measurement, not a trial.** They describe the market and test no
hypothesis, so they carry provenance in their build report and get no trial row. The
cost-floor readout (R2), which sets cost against a payoff, will be a trial.

**Definitions used in the table** (docs/COSTS.md): the unit is the order; half-hours are
counted from the cash open; the spread is taken both before each order and once per
clock second; the summary covers full sessions and takes medians across sessions.
Not decided here: which of these numbers the cost model uses (task C6).

**Not explained.** In 892 of 97,740 minutes the quote file's volume differs from the bar's
by a few contracts (408 contracts net of 102 million), and in 33 minutes the high or low
differs by 1 to 12 ticks. 1,662 orders start more than a tick from the quote; most of the
sessions where this is frequent fall in the days up to a roll switch. No session's volume
is off by more than 0.008%. Listed in the validation report, nothing dropped.

## D-027 Range unit and session returns; returns locked until the tag (2026-12-11)
Tasks C1 and C2: `imom.features` (`session_frame`, `session_features`,
`build_session_features`). The two rules (C3 to C5) follow in the next step.

**What was run on market data.** The range unit only, on NQ 2022-01-03 to 2026-06-23:
1,121 sessions, 9 early closes, 1,112 counting, 1,101 with a unit (from 2022-02-01).
Every session was recomputed by separate plain-Python code and agrees. Five dates written
out (session: range unit in index points): 2022-02-01, the first with a unit: 415.125;
2024-01-10, winter time: 160.125; 2025-07-10, window reaching back across an early close:
211.375; 2025-12-01, the day after an early close: 459.750; 2026-06-23, the last session:
417.875. No return was computed from market data; the return formulas ran on synthetic
tapes only.

**Returns are locked until the pre-registration tag, on every partition.** The partition
file marks NQ 2022-2026 as open, because it is used up for breakouts. But the spec's
post-publication test (H2b) and its mechanism test (H3) both include NQ 2022-2026. A table
of r_rod and r_lh for those years, built before the tag, would put H2b's own data one
line of code from its test statistic. `build_session_features` therefore refuses
`with_returns` unless the tag `prereg-v1` exists. This only restricts. Still to decide at
pre-registration: how the NQ 2022-2026 leg of H2b is treated; the spec already notes that a
first-against-last half-hour correlation was explored there earlier.

**Readings of points the spec leaves open. Proposals, to be fixed in the
pre-registration.**
1. A session counts towards the range unit only if it is a full day with all 390 bars.
   (The spec says "full sessions"; "all bars" is the addition, proposal 1 of D-021.)
2. "Previous session" is the previous row of the calendar. After an early close, or after
   a session without a bar ending at 16:00, the next session has no r_rod and no
   r_overnight. The alternative is to use the early close's 13:00 price; that is a
   different definition and not what the spec writes. On 2022-2026 this affects the 9
   sessions that follow an early close.
3. A price needs the exact bar. No neighbouring bar stands in.
4. A return exists only if both prices are from the same contract, so the first session
   on a new contract has no r_rod. This is checked on the bars themselves, not taken
   from the sessions table.
5. r_overnight and r_first_half_hour are not defined in the spec. They follow its price
   rule: previous 16:00 to 09:30, and 09:30 to 10:00, so that r_rod is their sum plus the
   10:00 to 15:30 move. No primary hypothesis uses them.

**Causality rule adopted.** Whether a feature exists, and its value, depend only on bars
that ended at or before its `available_at`. So r_rod at 15:30 does not wait to learn
whether the session will be complete; which sessions enter a sample is the frozen
session list's job. The range unit is stamped with the close of the previous calendar
session, the moment "the previous 20 counting sessions" is settled. A property test cuts
random tapes at random minutes and compares; a second test plants a leak and shows the
first one catches it.

**Consequence to know.** A partition is built from its own bars. Its first 20 counting
sessions have no range unit, because the sessions before them belong to another
partition. For 2022 that is January, whose unit would need December 2021, which is
sealed. After the tag the build can run across the boundary.

## D-028 The two rules in event-driven form; how a rule is driven (2026-12-11)
Tasks C3, C4, C5: `imom.core` (types), `imom.features.FeatureBook`, and in `imom.strategy`
the opening-range detector, `OrbStrategy`, `CloseMomentumStrategy` and a decision replay.
Synthetic tapes only; no market data was read in this step.

**How a rule is driven.** These conventions are fixed now because the rules are written
against them; the fill models (C7, C8) and the engine (C9) must honour them.
- `on_bar` is called when a bar has ended; the decision time is that bar's end.
- A market order is executed at that instant. The bar fill model prices it at the close
  of the bar that just ended, which is the spec's P(t).
- A stop order rests from that instant and can be triggered only by later bars.
- Orders sharing an `oco` name cancel each other. Two of them triggering inside one bar
  is settled by the fill model; the bar model voids both, the rule's "both sides in one
  bar voids the day".
- Resting orders do not survive the session close. If a rule holds a position and the
  bar ending at the close is missing, the engine closes the position and flags the session.

**The opening-range rule places its stops at 10:00 and never sees the bar that fills
them.** The alternative, emitting the stop on the bar that broke the level, is shorter and
gives the same trades, but it lets a rule look at a bar before "placing" the order that
fills inside it, and no truncation test can see inside a bar. Committing the orders
beforehand removes the question.

**Two additions to the spec's interface, and one omission.** `Context.session()`: a rule
must know when its session opens and closes. `OrderSpec.oco`: needed for the pair of
stops. No pydantic: plain dataclasses with their own checks, so no new dependency.

**Feature access is guarded in one place.** `FeatureBook.get` raises `LookaheadError` when
a feature is stamped later than the asking time, and `FeatureMissingError` when it does
not exist for the session. The rules treat the second as "no trade" and never catch the
first. The spec's planted-leak test passes.

**Readings, to settle in the pre-registration.**
1. The opening range needs all 30 of its bars. If one is missing the session gets no orders.
2. Close momentum does not trade when r_rod is exactly zero or does not exist.
3. Already raised in D-024: a bar that breaks both sides voids the day. This cannot be
   traded as written. With two resting stops a live account would be filled on whichever
   side came first and would hold that position. Bars cannot tell which came first, so
   the backtest drops the day. It happened on 0 of 1,108 sessions in 2022-2026; the count
   for 2010-2021 is unknown. With quotes (fill model b) the order can be resolved.

**Checks.** The detector's golden cases (break up, break down, both, none, a touch). The
rule's levels plus the detector agree with `orb_reference` on its nine hand-worked
sessions and on random tapes that reach all four outcomes. Decisions of both rules are
unchanged when later bars are removed; for close momentum the features are rebuilt from
the truncated bars as well. The comparison against the reference on the development
window is left to C9, where the spec puts it.

## D-029 Fee table, cost models and the bar fill model (2026-12-11)
Tasks C6 and C7: `configs/fees.yaml`, `imom.costs` (`FeeSchedule`, `TickFloor`,
`MeasuredSpread`, `TradeCosts`), `imom.execution.BarFillModel`, `scripts/show_costs.py`.
No bar was read and no payoff computed; the script does arithmetic on the fee table and
the spread table.

**Fee table, checked 2026-12-11. Status: proposed.** Per contract and side:
NQ 0.85 commission + 1.38 exchange + 0.01 regulatory = 2.24 dollars; MNQ 0.25 + 0.35 +
0.01 = 0.61 dollars. Broker: Interactive Brokers, lowest volume tier (up to 1,000
contracts a month), where Tiered and Fixed pricing are equal. The NQ total equals the
broker's own worked example for one E-mini contract. The regulatory fee is 0.01 only
until 2027-06-30 and returns to 0.02 on 2027-07-01; the table holds both entries.
Not checked against the exchange's own schedule: its PDF could not be read reliably, so
the exchange fees rest on the broker's pass-through page (details in the file).
For comparison, the legacy `futures-order-flow` config used 2.64 (NQ) and 0.99 (MNQ) a
side, with another commission and the earlier regulatory fee.

**Today's fees are applied to all of history.** The study has no fee history and the
spec defines its cost floor with current fees. A trade dated on or before the check date
pays the fees in force on the check date.

**Two cost models.** `TickFloor` is the spec's definition: half a tick a side for
crossing a one-tick spread, one more tick for a stop. `MeasuredSpread` charges half the
spread measured for the order's half-hour (docs/COSTS.md) plus an allowance for stops.
It reproduces the table's medians in all 13 half-hours, for either spread column.

**Finding: the spec's floor assumes a one-tick spread and the measured spread is about
two.** For one NQ contract, fees included: an opening-range round trip costs 0.724 points
on the floor and 0.90 to 0.97 points measured (with the floor's own one-tick stop
allowance); a close-momentum round trip 0.474 on the floor and 0.66 measured. The floor
stays what its name says. What these costs mean against a payoff is readout R2.

**The bar fill model (model a).** A market order fills at the close of the bar that had
just ended; a stop at its level, by the first later bar that trades strictly through it;
a cancelling pair with two triggers in one bar is voided. A stop whose bar opened beyond
the level is still booked at the level and marked `gapped`. Fills are stamped with the
open of their bar. With `OrbStrategy` and a plain loop it reproduces `orb_reference`
trade for trade on the nine hand-worked sessions and on random tapes. `Fill` carries
`side`, `reason` and `gapped` beyond the spec's fields.

**To settle in the pre-registration.** None of these has a default in the code.
1. Broker and tier. Proposed: Interactive Brokers, lowest tier.
2. Contract for any trading claim: NQ or MNQ. The micro pays less in dollars and 2.7
   times more in points (0.61 against 0.224 a round trip), and its own spread has not
   been measured; the spec's experiment for that needs a small quote purchase.
3. Which spread column the measured model uses. The two differ by at most 0.008 points a
   round trip. Proposed: by second, since the study's orders are sent at clock times.
4. The stop allowance until R2 measures real stop fills. Proposed: the spec's one tick.

## D-030 Session-loop backtester; the cross-check on the development window, declared first (2026-12-11)
Task C9: `imom.backtest` (`run`, `run_session`, `build_trades`, `account`,
`check_accounting`), `scripts/check_engine.py`.

**Declared before it is run.** The spec's cross-implementation test puts the opening-range
rule through the engine on development data and compares it with the vectorised
reference. D-025 said no further run of this rule on 2022-2026 without an entry first;
this is that entry. What is run: `OrbStrategy` with the bar fill model on the series and
sessions of trial T0002 (vendor NQ.v.0; full days with all 390 bars; roll-switch sessions
left out; 2022-01-03 to 2026-06-16), unchanged. What is compared, session by session,
against `orb_reference.first_break_trades`: the outcome, the entry bar, the entry price,
the exit price, and the payoff to 1e-9. What the script prints: how many sessions agree,
the largest difference found, and the outcome counts beside those T0002 already recorded.
It prints no mean, no t and no payoff, and it writes no trade table. It tests the code,
not the market, so it is not a trial. If the two disagree, the cause is found before
anything else is run.

**Result.** First run in a Linux VM on uncommitted code; my run from a clean commit on
macOS is the one that counts. 1,091 of 1,091 sessions agree. Largest difference in entry
price, exit price and payoff: 0. Outcome counts equal those recorded for T0002: 573 long,
514 short, 4 without a break, 0 void. 1,087 trades, none closed by the engine. Both
accounting identities hold on the run.

**How the engine works.** For every bar: resting orders are run against it first; then
the rule is shown the finished bar; then its market orders fill at that instant and its
stops start resting. Every session gets a fresh rule. At the close resting orders are
dropped; a position the rule left open is closed at the last bar's close and the session
is marked `forced_exit`.

**Accounting.** `build_trades` pairs fills into round trips and prices each in points,
dollars and range units. `account` adds up the same run a second way, fill by fill,
knowing nothing about trades. `check_accounting` asserts the spec's two identities: net =
gross - cost on every trade, and the trades add up to the change in equity (to a millionth
of a dollar; sums use exact summation). A rule that adds to a position or closes part of
one is refused: neither rule does, and silently mis-pairing fills would be worse.

**Beyond the spec's `trades_sim` columns:** qty, the kind of order on each side, the cost
model's name, `gapped`, `forced_exit`, and the result in points and dollars beside range
units. `Fill` gained `kind`, because a stop and a market order are charged differently.

**Tests.** Sixteen synthetic sessions with ten trades worked by hand to the tick (nine
opening-range sessions, seven close-momentum sessions, the latter in range units); both
identities, also on random tapes; tampered tables and a lost fill are caught; doubling
every cost never improves a trade; two runs give byte-identical tables; a position left
open is closed and flagged; a rule that looks ahead stops the run.

## D-031 Quote fill model; the fill comparison on the quote sessions, declared first (2026-12-11)
Task C8: `imom.execution` (`QuoteFillModel`, `QuoteTape`, `SessionQuotes`),
`scripts/compare_fill_models.py`.

Closing a loose end of D-030: my run of `scripts/check_engine.py` from clean
commit `6411d3e` gave the same output as the VM run, line for line.

**Model b as built. A proposal: how an order is assumed to fill is a cost assumption, and
it is fixed in the pre-registration.** The data show each trade with the quote that
stood before the order causing it; the quote after a trade is not in the data and is
bounded from what is. Model b takes the worst bound it can see. An "instant" is all
records sharing a timestamp.
- A stop is triggered by the first record trading strictly through its level, the bar
  model's test applied to single trades. A buy stop then pays the highest of: every price
  printed at the triggering instant, the ask shown before it, and the ask shown before the
  next instant. A sell stop mirrors this. It can never fill better than one tick beyond
  its level.
- A market order decided at a bar's end pays the worst of: the prices printed at the last
  instant before that moment, the quote shown before that instant, and the quote shown
  before the first instant at or after the moment.
- No latency is added and there is no parameter: the stop is treated as resting at the
  exchange. Missing or crossed quotes are not used as bounds.
- Within a pair of stops the first trigger wins, because records can tell which came
  first. This differs from the bar model, which voids a pair when one bar breaks both
  sides. On such a day model b has a trade and model a has none. (Reading 3 of D-028.)

**Declared before it is run.** The opening-range rule goes through the engine twice, once
with each fill model, on the sessions that have quotes and are eligible: 2025-06-23 to
2026-06-23, full days with all 390 bars, roll-switch sessions left out. The two runs are
compared fill by fill: same side, same minute, and how many ticks worse b is than a, for
the stop entry and for the exit at the close. The script prints counts and the
distribution of that gap in ticks. It stores one row per session with the gaps, the side
and the times, and no price. No payoff, mean payoff or net result is computed, printed or
stored. It is a cost measurement on the window the partition file keeps for cost
measurement, like the spread table (D-026): provenance in a report file, no trial row.
The spec's acceptance line: no fill of b is better than the same fill of a.

**Result.** First run in a Linux VM on uncommitted code; my run from a clean commit on
macOS is the one that counts. 245 eligible sessions. One has no trade under either
model. In the other 244 both models take the same side in the same minute. Model a voids
no pair in this year, so the difference in how the two treat a pair did not arise.

Stop entry, in ticks beyond the level (1 tick = 0.25 points). Model a books every entry
at 0.

| | Median | Mean | 90th | Largest |
| --- | ---: | ---: | ---: | ---: |
| First trade through the level | 1 | 1.08 | 1 | 6 |
| Average of what traded through it at that instant | 5.1 | 6.41 | 13.1 | 35 |
| Worst price of that instant | 8 | 11.80 | 26 | 74 |
| Model b | 9 | 11.97 | 26 | 75 |

Model b is one tick from the level in 11% of entries and five or more in 71%. Exit at
the close: model b is a median of 1 tick and a mean of 1.35 worse than the bar's close
(largest 15). Round trip: a median of 10 ticks (2.5 points) and a mean of 13.3 ticks
(3.33 points) worse than model a, before fees. On the same round trip the tick floor
charges 2 ticks and the measured-spread model about 3.

**Both numbers looked wrong, so both were audited before being written down.**

1. *The entry gap is in the records, not in the code.* The first trade through the level
   is one tick beyond it in 234 of 244 sessions. Under the same timestamp the records
   then show a median of 36 fills and 86 contracts (at most 178 and 735) reaching a
   median of 8 ticks through the level. The next order's quote, a median of 1.3
   milliseconds later, shows the market still there: it equals or sets the fill in 215
   sessions. One second before the trigger the quote stood a median of 17 ticks short of
   the level. A level is taken at speed and in one burst. The burst grows with the time
   the level has stood: 41 entries come within a second of 10:00:00 (median 5 fills in
   the instant, model b 2 ticks from the level), 56 in the rest of that minute (30 fills,
   10 ticks), 147 later (46 fills, 10 ticks). That fits stop orders collecting beyond a
   standing level; the records cannot show whose orders they are. Checked a second way:
   41 sessions (every sixth) recomputed from the quote files with separate code agree in
   all six measured fields.
2. *Eleven exits were better under b than the bar's close, because bars and quote file
   cut the minute a moment apart.* The bar counts trades stamped in the last instants of
   a minute in the next minute (docs/DATA_QUALITY.md: 355 such pairs of minutes in cash
   hours, the moved trades a median of 0.3 milliseconds before the boundary). The bar's
   16:00 close is then not the last trade before 16:00:00 by the exchange's clock.
   Against the last trade in the quote file itself no exit of b is better (0 of 244),
   and that is the comparison the script's exit code now rests on. It prints both.

**What the comparison says.** No stop can be filled at the level: the first trade through
it is already a tick beyond. Model a's entries are better than anything the records
support by at least that tick, and by a median of 9 under model b. Where between the two
a real one-contract stop would have filled is not in these records. If the burst is one
large order, the stop is released after it and gets the far end, which is model b. If it
is a chain of stops, the stop is inside the chain. Order-by-order data would tell; it is
not on disk. Every payoff computed so far for this rule (T0001, T0002) uses model a's
entries. What the gap does to a payoff is readout R2 and needs its ledger row first;
nothing was netted here.

**Limits.** One year, 244 breaks, NQ between about 21,600 and 31,000 points, where a tick
is about 0.001% of the price. Nothing carries back to 2010-2021. No latency: 41 of 244 entries are
triggered within a second of the orders being placed at 10:00:00, which a live order may
not make.

**To settle in the pre-registration.**
1. The definition of model b above. Proposed: keep it. It has no parameter, and it is
   the right answer if the burst is one order.
2. The stop allowance of the cost models (D-029, point 4). The spec's one tick is what
   the *first* trade through the level shows, the best case before any spread. Proposed:
   leave the tick floor as the spec wrote it, since a floor is what it is, and do not
   pick a figure in between. R2 then reports three pre-registered treatments and no
   others: model a with the tick floor, model a with the measured spread, model b with
   fees.
3. The gate "net mean above zero under the L1-pessimistic fill model at 1.5 times
   measured cost". Under model b the spread and the slip are inside the fill price, so a
   spread charge on top counts them twice. What the 1.5 multiplies has to be said.
   Proposed: model b's fills with fees once and no multiplier (it is already the
   pessimistic end), and the 1.5 on model a with the measured spread.
4. Whether the 41 entries within a second of 10:00:00 stay in. Proposed: yes, with the
   share reported; dropping them would be a rule change made after seeing them.

**Added to the code for this:** `trigger_instant`, which measures the three points of the
table without filling anything; `QuoteTape` carries sizes for it. Tests: 19 for the quote
model, among them fills worked by hand, "b never better than a" on random tapes, and the
measurement against a hand-worked sweep. Suite: 358 passed, 1 expected failure.

## D-032 The audit numbers of D-031 under committed code (2026-12-11)
Closing a loose end of D-031: my run of `scripts/compare_fill_models.py` from
clean commit `3eed6f2` gave the same output as the VM run, line for line. The table that
run wrote was checked once more: 41 further sessions, none among the 41 checked earlier,
recomputed from the quote files with separate code; no difference in six fields.

**Why this entry.** D-031 and the two documents quote numbers that came from one-off
scripts written during the audit. The rule here is that reported numbers come from
committed code on a clean tree. Two additions put them there. No number changed.

- **Where the bars cut the minute.** `imom.data.minute_cut` (`check_minute_cut`,
  `measure_minute_cut`), run at the end of `scripts/validate_quotes.py`, report
  `_minute_cut.json` beside the quotes. For every pair of neighbouring minutes in which
  the records hold k contracts more than the bar and then k fewer, it asks whether the k
  contracts are exactly the first minute's last records and how long before the
  minute's end they are stamped. It runs twice, on cash hours and with two minutes
  either side, because a pair across the open or the close is invisible to the first.
  It reproduces every count of that paragraph in docs/DATA_QUALITY.md: 892 minutes
  differing in volume, 355 pairs, 2 the other way, 178 left over, 354 exact, median 0.293
  milliseconds; with two minutes either side 1,046, 502, 2 and 38. New from it: with two
  minutes either side the last trade differs from the bar's close in 397 minutes, 369 of
  them in pairs and 367 where the close is the last price before the moved records.
  A blind spot is written down in the module: a run of three minutes hides its middle
  one, so the pair counts are a lower bound.
- **Around the trigger.** `trigger_instant` also returns the time to the next order, the
  quote that order saw, and the quote before the first order of the last second.
  `scripts/compare_fill_models.py` prints them and splits model b by how long the stops
  had been resting. Reproduced: first trade one tick through in 234 of 244; next order
  1.3 milliseconds later at the median, its quote being model b's fill in 215; the quote
  17 ticks short of the level a second before; 41, 56 and 147 entries within a second,
  in the rest of the first minute and later, with medians of 2, 10 and 10 ticks.

**Still from one-off code:** the two 41-session recomputations (checks of the table, not
results), and the price range of the quote year quoted under D-031's limits (lowest
trade 21,566.75, highest 30,968.00 in the bars).

A data check and a cost measurement, as declared in D-031: no payoff, no trial row.
Tests: 9 for the minute check (six minutes worked by hand, the blind spot, a pair across
the open), and the new fields of `trigger_instant` in the hand-worked sweeps.

## D-033 Power in range units; the dispersion run on the development window, declared first (2026-12-11)
Task D2: `imom.stats.power`, `imom.market.samples`, `scripts/power_table.py`, docs/POWER.md.

Closing a loose end of D-032: my runs of `scripts/validate_quotes.py` and
`scripts/compare_fill_models.py` from clean commit `878d1ae` gave the same output as the
VM runs, line for line.

**What the task is.** The spec's power table was computed from the October numbers in
points. Its own note says task D2 recomputes it on development data before the tag. Three
inputs are needed: sample sizes, the spread of the opening-range payoff in range units,
and the effect sizes to read power at.

**Sample sizes come from the sessions table, not from prices.** How many sessions of each
confirmatory window are full days with all their bars, are not roll-switch sessions, have
a range unit, and follow a session that has its 16:00 bar. That table holds bar counts
and contract ids only. No sealed price is read.

**Declared before it is run: the dispersion.** The opening-range rule goes through the
engine with the bar fill model and no costs, on the series and sessions of trial T0002,
unchanged (the run of D-030). From the trades that have a range unit the script computes:
how many there are, long and short; the standard deviation of the payoff in range units,
for all trades and for each side; the same in points for all trades, to be checked
against the 175.33 that T0002 recorded; the ratio of the Newey-West variance of the mean
to the plain one at the pre-registered lag and at half and double of it; and the median
range unit of those sessions. It prints no mean payoff, no t and no p-value, in points or
in range units, and stores none. A spread is not evidence for or against the rule, so
this is not a trial. The mean in range units belongs to readout R3 and its ledger row.

**Effect sizes to read power at are taken from the ledger, not computed anew.** "The
October effect" is the t of trial T0002 divided by the root of its trade count: the mean
in units of its own standard deviation. Reading power at that figure assumes the effect
per standard deviation is the same in range units as in points; R3 will say.

**Result.** First run in a Linux VM on uncommitted code; my run from a clean commit on
macOS is the one that counts. The table and its inputs are in docs/POWER.md.
- *Counts.* H1: 2,805 sessions can trade, about 2,795 trades (spec: about 2,790). H2a:
  2,524 sessions with both returns (spec: about 2,650). H2b: 1,311 dates by NQ's count
  (spec: about 1,375). Forward check: at most 149 sessions (spec: about 170). The spec
  counted calendar days; early closes, sessions with a missing bar, roll-switch sessions,
  the first 20 full days of each partition and sessions after a day without a 16:00 bar
  are out.
- *Spread.* 1,067 trades with a range unit: 0.6346 range units (long 0.6076 on 562,
  short 0.6638 on 505). In points over all 1,087 trades: 175.33, equal to T0002's
  figure. Newey-West variance over plain: 0.86, 0.82, 0.81 at lags 3, 6, 12. Median
  range unit 239.12 points.
- *H1.* Detectable mu_sym at 80% power: 0.030 range units = 0.047 standard deviations,
  the spec's figure. Power 0.99 at the October effect, 0.65 at half of it, 0.44 at 5
  points; at the strictest Holm level 0.97, 0.47 and 0.26.
- *H2.* Detectable correlation 0.050 for H2a and 0.069 for H2b (spec: 0.048 and 0.067).
  At half the published correlation (0.078) power is 0.99 and 0.88; at a quarter 0.63
  and 0.41.
- *Forward check.* 0.20 standard deviations detectable; power 0.24 at the October effect.

The spec's acceptance line is "reproduces the power table within rounding, or replaces
it". H1 is reproduced; the other rows are replaced, with fewer observations.

**Added after the declaration, said here so that it is not silent.** The published
effect for H2 (adjusted R2 2.45%, pooled equity index futures 1974-2020, Baltussen, Da,
Lammers and Martens 2021, Table 2) was looked up after the run, to have something to
read H2's power at. It is a constant in the script with its source. Of that paper the
pooled table was read, not the table by contract. And the third H1 reference effect is
the spec's "5 points", taken as 5 over T0002's recorded standard deviation.

**Choices made in the code, to confirm in the pre-registration.** Plain variance for the table
although the Newey-West ratio is below 1 (cautious). The mu_sym standard error with the
long share of the development window. The panel's dates taken as NQ's. The forward count
to 2027-02-26, assuming every bar arrives.

**Tests.** The two formulas against statsmodels; the spec's own table reproduced from
its inputs (2,915 sessions at 96%, 13.90 points, 175.13); the design factor by hand and
against `hac_mean`; the dispersion blind to the mean (adding a constant changes
nothing); session flags on a hand-worked partition; and, marked slow, the spec's
planted-effect and null lines by simulation with the study's Newey-West test.

## D-034 The three controls, and what calibrating them turned up (2026-12-11)
Task D3: `imom.stats.controls` (`mu_sym`, `randomise_sides`, `shuffled_predictor`) and
`OrbStrategy(range_start_minutes=...)`. Synthetic data only; no market data was read.

Closing a loose end of D-033: my run of `scripts/power_table.py` from clean
commit `6130929` gave the same output as the VM run, line for line.

**What each control is.**
- *Sign randomisation.* Every trade keeps its entry and exit and gets its side by a fair
  coin. A turned trade has the opposite payoff and counts on the other side. The
  statistic is mu_sym; the p-value is the share of draws at or above the observed value.
  A constant drift leaves mu_sym at exactly zero in every draw.
- *Time-shifted range.* The same rule and the same randomisation on the range 11:00 to
  11:29 with orders at 11:30. `OrbStrategy` takes `range_start_minutes` for it; the
  default 0 is the rule under study. The engine agrees with a separately written fast
  version on both ranges.
- *Shuffled predictor.* r_ROD is permuted within each year and the slope of r_LH on it
  re-estimated. What is compared is a heteroskedasticity-robust t of the slope (HC3).

**The spec's acceptance line: on a synthetic martingale each rejects in 4 to 6% of
runs.** Measured with the tests' generators and seeds, at a nominal 5%: sign
randomisation on the opening rule 5.17% and on the shifted rule 4.83% (8,000 runs of 80
sessions); shuffled predictor 5.43% (3,000 runs of 1,000 sessions).

**Three things the calibration turned up.**
1. *A stop booked at its level is not innocent on synthetic bars.* The first generator
   took each bar's high and low as the larger and smaller of its open and close. A level
   is then crossed only by a bar that closes beyond it, while the entry is booked at the
   level. A martingale showed a mean payoff of +0.03 standard deviations a trade, and
   sign randomisation rejected 7.3% of runs. The generator now draws each bar's true
   high and low; the mean payoff is zero and the rate 5.2%. A test keeps the faulty
   version as a warning. Consequences: every synthetic tape used to calibrate this rule
   needs true extremes, the spec's null-calibration test included. Real bars carry true
   highs and lows, so this artefact is not in T0001 or T0002; what remains there is the
   tick or more that D-031 measured. And the control cannot tell a fill artefact from a
   signal: it reports either.
2. *Comparing the two ranges directly is a little too eager.* With one coin per session
   turning both rules' trades, the difference of the two mu_sym rejected 6.2% of
   martingale runs. The later trade's side depends on how the earlier one has gone,
   which the coin ignores. Each range's own randomisation is unaffected.
3. *The shuffled predictor must compare a robust t.* On a day of high volatility both
   returns are large. Comparing raw slopes then rejected 16.8% of runs with nothing
   there; the robust t 5.43%.

**A boundary pass, met with more runs and the same seed.** Over 3,000 runs the first
seed gave exactly 6.00% for the opening rule. The count was raised to 8,000 with the
seed unchanged (5.17%).

**From one-off code, not from the tests:** a check over 24,000 runs with another seed
(opening rule 4.95%, shifted 5.42%, difference 5.80%); and a trial of the plain robust t
(HC0), which rejected 5.75% where HC3 rejected 5.45%, and 6.25% against 5.80% with much
wilder volatility. That is why HC3.

**To settle in the pre-registration.**
1. The shuffled-predictor control compares the robust t, not the slope the spec's table
   suggests. Proposed: yes, with the shuffled slopes' mean and spread reported beside it.
2. Readout R3 asks that "the 09:30 range beats the 11:00 range". Proposed reading: each
   range gets its own sign randomisation, and the difference of the two mu_sym is
   reported as a number, with its p-value labelled as eager.
3. 10,000 draws for both, as the spec says, with the seed in the config.

**Tests.** mu_sym and all eight coin patterns of three trades by hand; drift invisible;
a real effect found; two aligned series share one coin; the slope and its robust t by
hand; shuffling stays inside groups; the engine on the shifted range; and, marked slow,
the three calibration runs above. Suite: 388 passed, 1 expected failure.

## D-035 The pre-registration draft (2026-12-11)
Task A3, first half: `PREREGISTRATION.md` (a draft), `configs/study.yaml` (status
proposed), `tests/unit/test_study_config.py`. No market data was read.

Closing a loose end of D-034: my test run at commit `8d8c140` passed on macOS
(388 passed, 1 expected failure).

**What the draft is.** The spec's research decisions in one file: claims, samples,
definitions, inference, controls, fills and costs, gates, the power table of D-033, the
three readouts with their decision table, and the protocol. Where the spec left a gap,
could be read two ways, or was overtaken by something found while building, the draft
takes one reading and lists it in its section 12: 22 rows, each with the proposal and
the alternative. They gather the open points of D-026 to D-034 and of the earlier open
questions. The draft binds nothing until they are settled and it is signed and tagged.

**Three points that are new in the draft, not carried over from earlier entries.**
1. *Two tags.* The spec has the confirmatory script inside the one tag. The panel
   estimator, the flow measure and the other three indices do not exist before the go
   decision, while readout R1 needs the tag because it reads 2010-2020 returns. The draft
   proposes `prereg-v1` now for the text, the configs and the three readout scripts, and
   `confirm-v1` before any unsealing of H2b, H3 and H1, which may add code and data
   sources and may not change the text. The seal guard does not know the second tag yet.
2. *R1 with a t between 1 and 2.* The spec names t >= 2 and t < 1. The draft proposes no
   automatic decision there: a written one by me, and a stop without it.
3. *What R2 compares.* The draft proposes the cost under model b with fees, the
   pessimistic end. Both numbers of the opening-range half were already known when that
   line was drafted (3.55 points of cost, 13.63 of gross mean), and the draft says so.

**Sequence proposed before the tag.** I settle section 12. The three readout
scripts are then written against synthetic data and committed, so that the tag freezes
them. I sign and tag. Each readout runs once, its ledger row first.

**The config file.** `configs/study.yaml` holds the same parameters for code to read. A
test checks it against the code's defaults (range-unit window, the two rules, the tick
floor, the lag rule), against the partition file, and that it says "frozen" exactly when
the document no longer says DRAFT.

## D-036 Section 12 of the pre-registration settled (2026-12-14)
Closing a loose end of D-035: my test run at commit `2a1faba` passed on macOS
(391 passed, 1 expected failure).

**Decision.** All 22 rows of section 12 are settled as proposed, with
rows 2 and 20 revised from the first draft. The document stays a draft until the readout
scripts are committed and I sign and tag it.

**Row 2 revised: NQ 2022-2026 is left out of H2b.** The first draft kept it, as the
spec does. That window was explored in October for a related correlation (first half-hour
against last half-hour, -0.01; first half-hour against the rest of the day, +0.09), so it
is the one part of H2b already looked at. Leaving it out costs little: errors are
clustered by date, ES, RTY and YM cover the same dates, and the four indices move closely
together. H2b with NQ 2022-2026 added is the fixed robustness line instead.
`configs/study.yaml` gives H2b an `nq_end` of 2021-12-31.

**Row 20 revised: R1 has no grey zone.** The first draft left a t between 1 and 2 to a
written decision by me, which is a judgement made after seeing the number. Now:
pass needs beta > 0, t >= 2 and a shuffle p-value <= 0.05; anything else is a fail, a
pipeline audit follows, and the study stops unless the audit finds a defect (then fixed,
logged, and R1 rerun as a new trial). Why the line is fair: with 2,524 sessions, power
is 0.99 at half the published effect, so t below 2 means the effect in NQ is a small
fraction of the published one, a size H2b could not detect (0.41 at a quarter).

**Rows 7 and 8, from my own records and a search of my project folders.**
- Before 2022 on NQ: no opening-range, breakout or close-effect statistic was found. One
  related study, P1b in `futures-orderflow-trading` (July 2026), measured moves 5 to 30
  minutes after morning touches of prior-day levels and the overnight high and low, on
  NQ 2010-2026. `mid-frequency-trading-bot` tested opening ranges on single stocks
  (2020-2023) and daily momentum on SPY and QQQ. `ofi-trading` holds code for the close
  effect on ES from 2019, apparently never run: no ES data or result is on disk. The
  Fabervale-style work in `order-flow` used NQ 2022-2026 only. Only the folders under
  `~/projects` were searched.
- October: the rule is a published trader's method (Fabervale), tried over about five to
  six days; how many versions were tried is not known. The deflated Sharpe ratio is
  therefore reported as a lower bound on the deflation.

**Still to build for row 1.** The seal guard does not yet know the second tag,
`confirm-v1`. That is added before any `unseal` row for H2b, H3 or H1.

## D-037 The three readout scripts (2026-12-14)
Task A3, second half: `imom.readouts` (`common`, `r1`, `r2`, `r3`, `report`) and
`scripts/readout_r1.py`, `readout_r2.py`, `readout_r3.py`. Tested on synthetic data only;
on the real repository each refuses, because the tag does not exist. No market data was
read and nothing was computed from it.

Closing a loose end of D-036: committed as `5837380`.

**What every readout does first.** It refuses unless the tag `prereg-v1` exists,
PREREGISTRATION.md no longer says DRAFT, `configs/study.yaml` says frozen, and the tree is
clean apart from the ledger. A readout that already has a trial row refuses again unless
it is given a reason; the second run is a new trial that names the first. The row records
the tag's commit and whether the run came from it. All parameters come from
`configs/study.yaml`. The ledger row is written before anything is printed.

**R1** (kind confirmatory). Writes the `unseal` row for (the pre-sample partition, H2a),
citing the tag's commit, then loads NQ bars from the partition's first date to
2020-12-31 and nothing later. Builds r_ROD and r_LH with the feature code, keeps eligible
sessions with a range unit and both returns, and reports the slope with its Newey-West t
(and at half and double the lag), a bootstrap interval, the shuffled predictor, and the
close-momentum rule's mean payoff in range units, which R2 needs. Pass or fail only.

**R2** (kind exploratory). Needs T0002 and R1's row in the ledger. On the eligible quote
sessions, each rule runs with bar fills and no fees, bar fills with fees, and quote fills
with fees. Costs per trade under the three registered treatments; no payoff is stored.
The two lines of section 9.

**R3** (kind exploratory). The opening rule and the 11:00 rule on the development window,
bar fills, no costs, in range units: side means, mu_sym, a sign randomisation for each,
the eager difference, a bootstrap interval for the opening mu_sym, and a table by year.

**Tests.** The arithmetic of each by hand (R1: a planted slope found, an exact zero slope
and a t between 1 and 2 both fail; R3: side means and the by-year table worked out on six
sessions; R2: costs and both lines). The refusals one by one. And a whole run on a
synthetic, tagged repository with 64 sealed and 57 development sessions and 4 quote
sessions: refusals before the tag; the order unseal, access, trial; nothing loaded after
2020-12-31; R1's slope and close-momentum payoff equal to a recomputation from the
generated prices without the feature code; a rerun only with a reason and without a
second unseal; R2's tick-floor and measured-spread costs equal to the hand figures for a
two-tick spread (0.724 and 0.974 points for the opening range, 0.474 and 0.724 for close
momentum); R3's opening mu_sym equal to the one built from the vectorised reference
rule; and the ledger chain intact.

**Two corrections to the draft, made while writing the code.**
1. Section 3 said a session after a day that is not a counting session has no r_ROD.
   The code (D-027) and settled choice 4 say: after a day that closed early or has no
   bar ending at 16:00. The text now says that. The power table's sample count used the
   stricter reading, so R1's n may be slightly above its 2,524.
2. The observation for H2 and H3 now names r_LH as well as r_ROD.

**Choice 23, settled the same day: as proposed.** R2 has two lines, one per
rule, and the decision table has one R2 column. R2 is a Pass if at least one line passes, and
a live path is planned only for the rule whose line passed. Otherwise a failing
opening-range cost would block the close-momentum path, although the opening range is
only a falsification test. The code implements this and records the rules whose claim is
kept.

**What a crash would leave.** R1 writes `unseal` and `access` rows before it computes. A
crash after loading leaves those rows and no trial row; a run after the fix needs no
reason and does not unseal again, and the access rows show that the data was opened.

## D-038 R1 failed; the pipeline audit, declared before it is run (2026-12-14)
Closing loose ends of D-037: I committed the readout scripts and choice 23 as
`188cbfd`, signed the pre-registration as `021e598`, and created and pushed the annotated
tag `prereg-v1` on that commit. R1's unseal row in the ledger cites its hash.

**R1, run once on my Mac from the tagged commit (ledger rows 7 to 9: unseal
citing the tag, one access row ending 2020-12-31, trial T0003).** 2,530 sessions,
2010-07-06 to 2020-12-31. Slope of r_LH on r_ROD 0.0113, Newey-West t 1.44 at lag 8 (1.49
at lag 4, 1.37 at lag 16), one-sided p 0.075; bootstrap interval -0.0038 to 0.0281; R2
0.22%. Shuffled predictor p 0.063. Close-momentum rule on the same sessions: 2,525 trades,
mean 0.0056 range units. Verdict by the registered line (t >= 2 and shuffle p <= 0.05):
FAIL.

**What the pre-registration says now** (section 9, choice 20): a pipeline audit follows. If
it finds no defect, the study stops. A defect it finds is fixed, logged as a deviation,
and R1 runs again as a new trial.

**The audit, declared here before it is run.** It asks one question: does the code compute
what section 3 defines? It does not ask whether another definition would pass.
1. Recompute every observation from the curated bars with separate code that imports
   nothing from `imom.features` or `imom.readouts`: New York times by zoneinfo, the
   calendar read as a plain CSV, the range unit as the median range of the previous 20
   counting sessions of the partition, r_ROD and r_LH from the bars ending 15:30 and
   16:00, the same-contract rule, roll-switch sessions from the held contract. Compare the
   set of sessions and every value with what R1's code builds from the same bars.
2. Refit the regression with statsmodels (OLS, Newey-West, lag 8, no small-sample
   correction) on the independently built sample and compare slope and t with T0003.
3. Print the bars that give P(15:30), P(16:00) and the previous 16:00 for three dates
   (summer, winter, the week after a clock change), to check times by eye.
4. Check the ledger rows of the run.
Out of scope, because each would be a new hypothesis, not a defect: another lag, raw
returns instead of range units, other years, other instruments, dropping outliers or
days. The audit loads the H2a data through the seal guard (purpose confirm, hypothesis
H2a), which adds access rows to the ledger. Its numbers are checks of T0003, not trials.

**Audit result: no defect.** `scripts/audit_r1.py`, run in the Linux VM.
1. The independent rebuild finds the same 2,530 sessions as R1's code, none more and none
   fewer, and the same r_ROD and r_LH to the last bit (largest difference 0).
2. statsmodels on that sample: slope 0.011287, Newey-West t 1.4369 at lag 8, equal to T0003.
3. Times are right in winter, in summer and on the Monday after the March 2017 clock change:
   the 15:30 price is the close of the bar opening 15:29 New York, the 16:00 price the close
   of the bar opening 15:59. 2017-03-13 was also a roll-switch day, and it is out of the
   sample as the definitions require (the previous 16:00 is on the expiring contract).
4. Ledger: one unseal row, citing the tag; T0003 from the tagged commit; the chain
   verifies. The audit's three runs added three access rows (the first two stopped on a
   date-parsing error and a print error after loading; no number was printed by either).

**So R1 stands: FAIL. By PREREGISTRATION.md section 9 the study stops**, whatever R2 and R3
would show: H2b, H3 and H1 are not unsealed and the go/no-go memo reports a no-go. What
the result says: the slope in NQ 2010-2020 is positive but small (0.011, bootstrap
interval -0.004 to 0.028), against 0.0418 for the pooled equity index futures of the
published study (raw returns, 1974-2020; NQ's own row was not read). The published pooled
size lies outside the interval. The power table gave 0.63 at a quarter of the published
effect, roughly the size seen, so this sample cannot tell a small effect from none.
Running R1 again, on another definition or window, would be a new study on data now used.

## D-039 R2 and R3 run for the record, decided before either is seen (2026-12-14)
Closing a loose end of D-038: committed, with the ledger rows and the audit
script, as `d8714cb`.

I decided to run R3 and R2 once each, as registered, although the study has
stopped on R1. Neither can change that decision: the decision table sends any R1 fail to
"stop". They are run because they are pre-registered and cheap, and because they answer
two questions the negative result should carry: whether the October opening-range result
beats drift and chance on its own window (R3), and what the two trades cost (R2).

Bound in advance: each runs once, from a clean tree, with the parameters frozen by
`prereg-v1`; its verdict is read by its registered line and reported whatever it says; a
pass in either is not grounds to reopen anything sealed; no variant of either is run.

## D-040 R3 and R2: both pass their lines; the decision stays "stop" (2026-12-14)
Run once each on my Mac from commit `279de13` (ledger rows 13 and 14, trials
T0004 and T0005, kind exploratory). Each reports "not the tagged commit". The difference
between the tag and `279de13` is DECISIONS.md, the ledger and `scripts/audit_r1.py`;
nothing that R2 or R3 imports changed. Logged as a formal deviation without effect on any
number.

**R3, placebo decomposition, NQ 2022-02-01 to 2026-06-23 (1,074 sessions), zero costs, bar
fills, range units.** PASS on both lines.

| | 09:30 range | 11:00 range |
| --- | ---: | ---: |
| Trades (long, short) | 1,070 (565, 505) | 1,070 (596, 474) |
| Long mean, short mean | 0.0715, 0.0513 | 0.0231, -0.0039 |
| mu_sym | 0.0614 | 0.0096 |
| Sign randomisation p (10,000 draws) | 0.0003 | 0.27 |
| 95th percentile of the draws | 0.0319 | 0.0258 |

Bootstrap interval for the 09:30 mu_sym 0.027 to 0.097. Difference 0.052 (p 0.020, the
eager comparison of D-034). By year the 09:30 mu_sym is 0.098, 0.052, 0.058, 0.045, 0.043
(2022 to 2026), above the 11:00 range's in every year.

**R2, cost floor, quote year (245 sessions).** PASS on both lines. Mean round trip, index
points, fees included:

| | Trades | Model b | Tick floor | Measured spread |
| --- | ---: | ---: | ---: | ---: |
| Opening range | 244 | 3.554 | 0.724 | 0.959 |
| Close momentum | 242 | 1.028 | 0.474 | 0.661 |

Opening range: 3.554 below 40% of T0002's 13.63 (5.45). Close momentum: R1's 0.0056 RU
times the quote year's median range unit of 291.25 points is 1.64 points, above 1.028. The
opening-range costs equal D-031's comparison and docs/COSTS.md (3.55, 0.724, 0.96); close
momentum's measured cost equals show_costs (0.661).

**How to read them.**
- Neither changes the decision. R1 failed, so the study stops (D-038, D-039).
- R3 is not evidence for H1, by the design: the window is used up for breakouts. Its
  randomisation p (0.0003, two draws of 10,000 at or above) takes no account of the search
  on this window, at least 150 result sets of the same family (D-025's inventory) and the
  October exploration's untracked variants. It is also at zero cost, with entries booked at
  the level.
- R2's close-momentum line passes on R1's point estimate, which R1 could not tell from zero
  (t 1.44). The line holds only if that estimate is right.
- R2's opening-range line uses the quote year's cost against the 2022-2026 gross mean;
  at about 0.012 range units the cost is a fifth of R3's mu_sym.

**Left open.** The test that could confirm or refute the opening-range
rule, H1 on NQ 2010-2021, stays sealed: this pre-registration does not run it once R1 has
failed. Running it would be a new study, with its own pre-registration, which would have
to state that it was begun after these results were seen.


## D-041 Study H1: the opening-range test on NQ 2010-2021, as a new study (2026-12-14)
After reading R1, R2, R3 and the go/no-go memo, I decided to run the one test that can
confirm or refute the opening-range rule: H1 on NQ 2010-2021, sealed until now. The first
study's decision table does not allow it once R1 has failed (D-038), so it is a study of
its own: `PREREGISTRATION_H1.md`, `configs/study_h1.yaml`, `imom.readouts.h1` and
`scripts/readout_h1.py`, frozen by the tag `prereg-h1-v1`. Section 1 of that document says
it was begun after the first study's results were seen, and section 7 lists what was
known.

**What is the same.** The rule (30-minute range from 09:30, first break, flat at 16:00),
the range unit (20 sessions), mu_sym, the bar fills, the eligible sessions, NQ from
2010-06-08 to 2021-12-31, and gates G1, G2 and G3 of the first study. A test keeps the
config in step with `configs/study.yaml` and the code defaults.

**Choices, settled on 2026-12-14:**

| # | Settled | Reason |
| --- | --- | --- |
| 1 | One-sided 5% | One test, no family left to correct for. The first study's Holm levels covered tests that will not run |
| 2 | Pass needs G1, G2 and G3 | A t alone can pass on one side, one era or one range length |
| 3 | Costs reported under two scalings, not a gate | Costs were measured only on the quote year (T0005). A gate on a cost assumed for 2010-2021 would make the verdict depend on the assumption |
| 4 | The 11:00 placebo reported, with its own randomisation | Shows whether a pass belongs to the open or to any half-hour |

**Code.** Everything is new; nothing frozen under `prereg-v1` changed. `imom.readouts.h1`
imports the first study's helpers (`aligned`, `sides`, the eligibility filter) and adds:
mu_sym's Newey-West t from the regression of the trade payoffs on a long and a short
dummy (equal to statsmodels in a test), the era and year rules, the range-length rule, and
the two cost scalings. The costs are read from the ledger row of T0005 (3.5539 points; the
median range unit of 291.25 points), not restated. Seeds are new (bootstrap 20261214,
randomisation 20261215). The script refuses to run without the tag, from a draft, from
uncommitted code, or a second time without a reason; writes the `unseal` row for
(`nq_presample`, H1) citing the tag's commit before it loads anything; and records the
trial (kind confirmatory) before it prints. Tests: arithmetic by hand, both verdicts on
synthetic series, every refusal, and a whole run on a synthetic repository tagged
`prereg-h1-v1` whose mu_sym equals the vectorised reference rule's. The first study's tag
does not open this one (tested).

**What a pass would and would not mean.** A pass is a research claim about NQ 2010-2021
before costs. It is not a trading claim. A fail closes the opening-range rule for NQ in
this repository.

**Next.** Sign `PREREGISTRATION_H1.md` section 10, set the config's status to frozen,
commit, tag `prereg-h1-v1`, push the tag and record its hash. Then run
`scripts/readout_h1.py` once.

## D-042 Study H1 failed: the opening-range rule is closed for NQ (2026-12-14)
Run once on my Mac from the tagged commit `f9ba5b2` (tag `prereg-h1-v1`), no
deviations. Ledger rows 15 to 17: unseal (`nq_presample`, H1) citing the tag's commit,
access 2010-06-06 to 2021-12-31 (purpose confirm), trial T0006 (confirmatory). The chain
verifies over all 17 rows.

**Result, NQ 2010-07-06 to 2021-12-31, 2,805 sessions, 2,786 trades, bar fills, no costs,
range units.** FAIL on all three gates.

| Gate | Found |
| --- | --- |
| G1 | mu_sym -0.0098; Newey-West t -0.81 at lag 8 (-0.81 at half, -0.83 at double); one-sided p 0.79 |
| G2 | long +0.0069 (1,500), short -0.0265 (1,286); random-side p 0.79, 95th percentile 0.0205 |
| G3 | eras +0.013, -0.023, -0.020; summed payoff -23.8 RU (the year rule fails); 15 minutes -0.0024, 60 minutes -0.0020 |

Bootstrap 95% interval for mu_sym -0.033 to +0.014. By year mu_sym is below zero in 8 of
12 years. Reported, not gating: net of the quote year's 3.554-point round trip, -0.022
(scaled with volatility) and -0.090 (fixed in points; median unit 45.7 points); the 11:00
range +0.031 (random-side p 0.001).

**Checks.** The session count equals the power table's, computed before unsealing (2,805);
trades 2,786 against about 2,795 expected; long share 54% against 53% in development. A
result this far from the October one is not taken as a bug without a cause; none is known.
The engine matched the reference rule on all 1,091 development sessions (D-030) and R1's
audit checked the bars and session times of 2010-2020 (D-038).

**Reading.**
- The upper end of the interval, 0.014, is below the 0.030 RU this study could detect and
  below a quarter of R3's 0.061 on 2022-2026. The 2022-2026 result does not carry back;
  whether it belongs to that window or to the search on it, these data cannot say.
- The 11:00 range is a placebo, read once after a failed test. On 2022-2026 it gave +0.010
  (p 0.27). It is not a lead; taking it up would be a new hypothesis on data not yet seen.
- By D-041 the opening-range rule is closed for NQ in this repository. With R1 failed
  (D-038), neither rule passed on NQ data that had not been searched.

Open: whether to close milestone 1 and write the project up as a negative result, or to
test further only on data not yet seen, under a new pre-registration.

## D-043 A results site, built from recorded numbers only (2026-12-15)
`site/` is a Quarto dashboard published to GitHub Pages. `site/findings.py` reads the
trial ledger (T0001 to T0006), `docs/COSTS.md`, `docs/POWER.md` and
`ledger/legacy_inventory.jsonl`; `site/figures.py` draws the charts with plotly. It computes
no new statistic from market data and writes no ledger row: every number on it was
recorded before it existed. A test checks that the site's numbers are the ledger's.

Why Quarto and not Streamlit: the numbers are fixed, so a static page needs no server and
never sleeps (a free Streamlit app sleeps after 12 hours without visits). The tools sit in a
dependency group of their own, `site`, so the study's environment is unchanged.

Two details of the build. plotly.js is written beside the page and loaded once, so the page
works offline. Each chart is drawn after the page's load event: a chart drawn while the
dashboard is still laid out measures its labels as zero wide (overlapping buttons and
legends, clipped axis labels), and plotly keeps those sizes.
