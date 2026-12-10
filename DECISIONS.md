# Decisions log

Engineering and process decisions, oldest first. Research decisions live in
`PREREGISTRATION.md` once it exists. Each entry is open to the owner's veto.

## D-001 Repository and legacy folders (2026-12-10)
New work lives in `~/projects/nq-research`. The four legacy futures folders stay exactly
where they are and are only read. Moving them into `_archive/` waits for the owner:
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
Once the owner has reviewed it, its file hash goes into the ledger as one row.
Reason: classifying old results needs the owner's judgment, and an append-only ledger
cannot absorb corrections.

## D-004 Seal guard (2026-12-10)
Access is default-deny, and unsealing is per partition and per hypothesis.
Reason: H2a runs on NQ 2010-2020 at milestone 1, while H1 uses an overlapping window and
must stay sealed until the go decision. One switch per partition would open both.
The guard is a tripwire, not a lock; reading sealed files directly is a visible bypass.

## D-005 Dependencies (2026-12-10)
Runtime: numpy, pyyaml. Test-only: pytest, hypothesis, statsmodels (reference
implementation). polars, duckdb, databento, exchange-calendars and pydantic arrive with
the tasks that need them (B1-B5), each with the owner's agreement.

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
The real adapter (`imom/data/databento.py`) is written once the owner approves the
`databento` dependency. Deviation from the spec: it listed one `databento.py` module.

## D-009 Storage layout (2026-12-10)
`data/raw/<fetch date>/<dataset id>/` or `data/sealed/<fetch date>/<dataset id>/`.
Dated snapshot folders follow the owner's rule in `quant-research`: raw data is never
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
OPEN, owner to confirm at pre-registration. Requests are in UTC calendar dates and
partitions in session dates. Regular trading hours sit inside one UTC date, so the two
agree for every bar the hypotheses use. They differ for overnight bars: the evening of
2026-06-23 UTC belongs to the session of 2026-06-24, the first forward-holdout session.
No hypothesis uses overnight bars, so this is accepted for now.

## D-012 Lesson: `.gitignore` hid source files (2026-12-10)
The pattern `data/` matched `src/imom/data/`, so the first commit lacked the seal guard.
Fixed to `/data/`. `tests/unit/test_repo_hygiene.py` now fails if git ignores any file
under `src`, `tests`, `scripts`, `configs` or `ledger`.

## D-013 No purchase for milestone 1; the vendor's roll mapping is used (2026-12-10)
The owner cancelled all Databento plans and delegated this decision. Milestone 1 runs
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

## D-014 Dependencies approved by the owner (2026-12-10)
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
test compares the file with the library. The spec said "CME sessions"; owner to confirm
this reading at pre-registration.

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
Run by the owner on macOS at clean commit `5f5621e`; ledger rows 4 and 5 (T0001, T0002),
both exploratory.
Run A (October series): 1,104 trades in 1,108 sessions, mean +13.90 points, t 2.64,
wins 55.2%, long +15.8, short +11.8, yearly means +7.7 to +24.9. Every line of the October
note is matched, so task B7's criterion (trades within 1%, mean within 0.5 points) is met.
Run B (vendor series, 17 roll-switch sessions removed): 1,087 trades, mean +13.63, t 2.56.
The roll rule moves the mean by 0.3 points; it is not what produces the number.
What the match shows: the new code computes what the October session computed.
What it does not show:
- Whether the effect is real. The legacy inventory holds at least 150 earlier result sets
  from the same family on this window. Nothing here is evidence.
- Whether the three readings in D-024 are the right ones. No bar broke both sides, no full
  session was incomplete, and touches without a break were not counted separately. The
  both-sides rule and the 390-bar rule will bind in 2010-2021 (20 incomplete sessions) and
  still need the owner's decision in the pre-registration.
- Anything net of costs. Payoffs are before costs and assume entry exactly at the level.
  In 5 of 1,104 trades the entry bar opened beyond the level, where that fill did not exist.
For the pre-registration: the Newey-West t is larger than the plain t in both runs
(2.88 against 2.64; 2.78 against 2.56). The H1 test statistic must be the one the
pre-registration names, not whichever is larger here.
No further run of this rule on 2022-2026 is made before the placebo decomposition (R3),
which needs its own entry first.
