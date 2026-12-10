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
