# Data quality: NQ one-minute bars

Status 2026-12-11. Integrity work only: counts, dates and flagged bars. No return series and
no statistic about any hypothesis has been computed in the sealed years. Still to do: the
comparison with per-contract data for 2022-2026 (task B6) and the quote checks (task B8).

## Dataset
Databento GLBX.MDP3, `ohlcv-1m`, `NQ.v.0` (continuous, volume roll), fetched 2026-07-03,
adopted 2026-12-10. 5,431,940 bars, first 2010-06-07 00:00 UTC, last 2026-06-23 23:59 UTC.
Bars exist only for minutes with at least one trade.

## Cash sessions, 2010-06-07 to 2026-06-23
| | Count |
| --- | ---: |
| Stock-exchange sessions in the span | 4,036 |
| Full days (09:30-16:00 New York) | 4,002 |
| Full days with all 390 bars | 3,982 (99.50%) |
| Early closes (13:00) | 34 |
| Early closes with all 210 bars | 34 |
| Roll switches (first session on a new contract) | 65, each 1 to 4 days before expiry |
| Sessions with bars from two contracts | 0 |

## The 20 incomplete full sessions

**Vendor gaps: six sessions with no bars at all, two cut short.** On these days the file
has no bars in any hour, not only in cash hours, so this is missing data and not a quiet market.

| Session | Bars of 390 | What the file shows |
| --- | ---: | --- |
| 2014-06-12, 2014-06-13 | 0 | Nothing between 2014-06-11 17:14 and 2014-06-15 18:00 New York. The roll falls in this gap. |
| 2014-09-23, 2014-09-24, 2014-09-25 | 0 | Nothing between 2014-09-22 17:14 and 2014-09-26 07:22. |
| 2014-12-31 | 0 | Nothing between 2014-12-30 17:14 and 2015-01-01 18:00. |
| 2020-02-28 | 89 | Bars stop at 10:58 and resume on 2020-03-01 18:00. |
| 2020-06-30 | 41 | No bars from 10:11 to 20:00. |

Not yet known: whether Databento holds these days for the individual contracts (the gap
could be in the continuous mapping) or lacks them entirely. Its free `get_dataset_condition`
call would say; that needs an API key and no purchase.

**Market-wide trading halts: four sessions.** 2020-03-09 (376 bars), 2020-03-12 (377),
2020-03-16 (376) and 2020-03-18 (377). Each lacks 13 or 14 minutes, the length of the
15-minute circuit-breaker halts on those four days.

**Thin minutes: eight sessions lacking 1 to 4 bars.** 2010-09-10, 2010-12-23, 2010-12-28,
2010-12-29, 2010-12-30, 2012-03-09, 2012-03-12, 2013-12-13. Minutes without a trade in the
front contract, around rolls and year ends in the early years.

## Days outside the calendar
92 weekdays have bars between 09:30 and 16:00 while the stock exchange was shut (futures
trade on some holidays). None has a full 390 bars. They are not sessions of the study.
2013 has none at all, which suggests the vendor's history lacks the 2013 holiday sessions.

## Price checks, all 5,431,940 bars
Run by `scripts/validate_bars.py`; full output in `data/curated/bars_1m/NQ/_validation.json`.

| Rule | Bars breaking it |
| --- | ---: |
| Low above the open-close body, or high below it | 0 |
| A price off the 0.25 tick grid | 0 |
| A price at or below zero | 0 |
| Zero volume | 0 |
| Timestamp not on a whole minute | 0 |
| Timestamps out of order | 0 |

**Spike screen.** A bar is flagged when its one-minute move, or its wick, is more than 20
times the median of the previous 1,440 one-minute moves of the same contract. This is a
screen, not a rule; nothing is removed.

- 3,080 bars flagged (0.057%); 2,013 of them inside cash sessions.
- The largest flags are all at 08:30 New York on inflation and jobs release days (up to 190
  times normal), and the move stays. Inside cash sessions the largest is the Federal
  Reserve statement of 2013-12-18 (76 times).
- 29% of cash-session flags sit in five scheduled windows: the open, 10:00, 14:00, 14:30 and
  the last five minutes.
- 193 cash-session flags come back within a minute, the pattern a bad print would show:
  73 jumps (largest 76 times) and 120 wicks (largest 42 times). None is far outside what
  real news produces, so none is classified as an error. They were not checked one by one
  against a second source, because there is none on disk.

## Decisions this raises for the pre-registration (owner's)
1. Which sessions are usable. Proposed: full days with all 390 bars. That drops the 20
   sessions above (0.5%), including the four circuit-breaker days.
2. What to do the day after a gap. The close effect needs the previous session's 16:00
   price; proposed: also drop a session whose previous session is unusable.
3. The range unit over gaps. Proposed: the median range of the last 20 usable sessions.
