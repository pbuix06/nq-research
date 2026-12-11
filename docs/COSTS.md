# Costs: what the quotes show

Status 2026-12-11. Measurements on the development window (NQ, cash hours, 2025-06-23 to
2026-06-23): the quoted spread, the fees, and how far a stop at the opening-range level
fills from that level. No payoff is computed anywhere on this page. What these costs mean
against a payoff is the cost-floor readout (R2), which comes later.

Table: `data/curated/cost_tables/NQ/spread_by_half_hour.parquet`, one row per session and
half-hour, 3,258 rows, 252 sessions. Built by `scripts/build_cost_tables.py`; definitions
in `imom.costs.spread`. One tick of NQ is 0.25 index points, $5 a contract.

## How to read it
- **Order.** All records sharing a timestamp and an initiating side: one incoming order,
  however many prices it filled at.
- **Spread at orders.** The width of the quote just before each order, averaged over the
  orders of the half-hour.
- **Spread by second.** The same, but one look per clock second (the quote before that
  second's first order), so that busy seconds do not count more than quiet ones.
- **Paid.** Distance from the midpoint to the fill price, averaged over every contract
  traded. A one-lot order pays half the spread. The figure is higher because larger orders
  sweep past the best quote.
- **Sweeps.** Share of orders with at least one fill beyond the best quote.
- **Size at touch.** Contracts shown at the best quote on the side the order took (median).

## Summary over the 249 full sessions
Median and 90th percentile are across sessions. Spread and paid are in ticks.

| Half-hour (New York) | Orders per session | Spread at orders, median | p90 | Spread by second, median | p90 | Worst session | Quote 1 tick wide | 3+ ticks wide | Sweeps | Paid | Size at touch |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 09:30 | 40,548 | 2.33 | 3.29 | 2.31 | 3.26 | 7.62 | 17.0% | 43.8% | 7.5% | 1.92 | 1 |
| 10:00 | 26,694 | 2.19 | 3.23 | 2.17 | 3.10 | 6.47 | 20.2% | 38.8% | 7.5% | 1.76 | 2 |
| 10:30 | 21,992 | 1.97 | 3.04 | 1.97 | 2.94 | 6.97 | 25.8% | 31.2% | 7.1% | 1.52 | 2 |
| 11:00 | 18,111 | 1.87 | 2.86 | 1.92 | 2.77 | 5.33 | 27.5% | 28.6% | 6.8% | 1.39 | 2 |
| 11:30 | 16,399 | 1.87 | 2.80 | 1.88 | 2.70 | 6.16 | 28.9% | 27.8% | 6.6% | 1.40 | 2 |
| 12:00 | 13,291 | 1.81 | 2.75 | 1.85 | 2.70 | 6.70 | 30.6% | 25.5% | 6.4% | 1.30 | 2 |
| 12:30 | 12,197 | 1.77 | 2.78 | 1.80 | 2.75 | 6.27 | 31.0% | 26.1% | 6.4% | 1.30 | 2 |
| 13:00 | 11,529 | 1.80 | 2.79 | 1.82 | 2.73 | 5.56 | 30.3% | 26.8% | 6.5% | 1.37 | 2 |
| 13:30 | 10,844 | 1.73 | 2.70 | 1.77 | 2.63 | 7.04 | 32.4% | 24.9% | 6.4% | 1.29 | 2 |
| 14:00 | 11,002 | 1.78 | 2.77 | 1.81 | 2.68 | 5.99 | 31.9% | 24.9% | 6.3% | 1.34 | 2 |
| 14:30 | 10,241 | 1.68 | 2.63 | 1.73 | 2.56 | 5.76 | 33.7% | 24.3% | 6.2% | 1.24 | 2 |
| 15:00 | 10,950 | 1.68 | 2.68 | 1.74 | 2.60 | 5.67 | 34.3% | 23.6% | 6.1% | 1.21 | 2 |
| 15:30 | 20,132 | 1.75 | 2.56 | 1.75 | 2.63 | 4.94 | 37.6% | 20.7% | 5.9% | 1.38 | 2 |

"Worst session" is the highest by-second spread of any one session in that half-hour.
Pooled over all 59,731,165 orders of the full sessions: 2.23 ticks at orders, 2.08 by
second; the quote is one tick wide for 27.3% of orders and three or more for 30.6%; 6.8%
of orders sweep.

## What it says
- The NQ quote is typically about two ticks wide, not one. It is widest in the first
  half-hour and narrows through the day.
- Little is shown at the best quote: a median of two contracts, one in the first half-hour.
- The two ways of averaging the spread agree to within 0.07 ticks in every half-hour.

## What it does not say
- **Not the cost of the study's orders.** A stop order triggers during a fast move and
  fills later than the standing quote suggests. See "Where a stop at the level fills"
  below: at the opening-range breaks of this year it is several ticks, not one.
- **One year only.** Quotes cover 2025-06-23 to 2026-06-23. A tick was a much larger share
  of the price in earlier years; nothing here carries back to 2010-2021.
- **Fees are not included.**
- **Roll weeks are in.** On the last day or two before each quarterly switch the series
  holds the expiring contract, which is less traded.
- **Quotes are seen only when a trade happens.** The spread during a second without a
  trade is not observed.

## Fees (checked 2026-12-11, proposed)
Source and dates are in `configs/fees.yaml`. Interactive Brokers, lowest volume tier, US
dollars per contract and side.

| Contract | Commission | Exchange | Regulatory | A side | Round trip | In points | In ticks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| NQ | 0.85 | 1.38 | 0.01 | 2.24 | 4.48 | 0.224 | 0.90 |
| MNQ | 0.25 | 0.35 | 0.01 | 0.61 | 1.22 | 0.610 | 2.44 |

The regulatory fee returns to 0.02 on 2027-07-01. Today's fees are applied to all of
history. The exchange fees were read from the broker's pass-through page, not from the
exchange's own schedule.

## What a round trip costs under each model
One NQ contract, index points, fees included. Printed by `scripts/show_costs.py`.

- **Tick floor** (the spec's definition): half a tick a side, one more tick for a stop.
- **Measured**: half the measured spread of the order's half-hour, plus the same one-tick
  allowance for a stop. The allowance is the floor's figure, not a measurement.

| Trade | Tick floor | Measured, spread at orders | Measured, spread by second |
| --- | ---: | ---: | ---: |
| Opening range: stop entry 10:00-10:30, market exit 16:00 | 0.724 | 0.967 | 0.964 |
| Opening range: stop entry 12:00-12:30 | 0.724 | 0.919 | 0.923 |
| Opening range: stop entry 15:00-15:30 | 0.724 | 0.902 | 0.910 |
| Close momentum: market entry 15:30, market exit 16:00 | 0.474 | 0.662 | 0.661 |

The floor assumes a one-tick spread; the measured spread is about two ticks, so the
measured cost is 25% to 40% above the floor. The two spread columns give the same answer
to within 0.008 points. MNQ's own spread has not been measured.

## Where a stop at the level fills (fill models a and b)
`scripts/compare_fill_models.py`; table `data/curated/cost_tables/NQ/fill_gap.parquet`, one
row per session, no prices. The opening-range rule is run on the 245 eligible sessions of
the quote year with each fill model. 244 have a trade, the same side in the same minute
under both. Background and audit: DECISIONS D-031.

- **Model a (bars)** books the stop at the level and the exit at the bar's close.
- **Model b (quotes, pessimistic)** books the stop at the worst price or quote seen at the
  instant the level is first traded through, and the exit at the worst seen around 16:00.

Stop entry, ticks beyond the level:

| | Median | Mean | 90th | 99th | Largest |
| --- | ---: | ---: | ---: | ---: | ---: |
| Model a | 0 | 0 | 0 | 0 | 0 |
| First trade through the level | 1 | 1.08 | 1 | 3 | 6 |
| Average of what traded through it at that instant | 5.1 | 6.41 | 13.1 | 27.1 | 35 |
| Worst price of that instant | 8 | 11.80 | 26 | 56 | 74 |
| Model b | 9 | 11.97 | 26 | 56 | 75 |

By how long the two stops had been resting when the level went (they are placed at
10:00:00):

| Entry | Sessions | Model b, median | Mean | Fills in the instant, median |
| --- | ---: | ---: | ---: | ---: |
| Within a second of 10:00:00 | 41 | 2 | 4.71 | 5 |
| Rest of the first minute | 56 | 10 | 12.12 | 30 |
| Later | 147 | 10 | 13.93 | 46 |

Exit at the close, ticks worse than model a: median 1, mean 1.35, 90th 3, largest 15.

Round trip, one NQ contract, in index points with fees (0.224):

| | Ticks against model a's prices | Points with fees |
| --- | ---: | ---: |
| Tick floor | 2 | 0.724 |
| Measured spread, entry 10:00-10:30 | 2.96 | 0.964 |
| Model b, median session | 10 | 2.72 |
| Model b, mean | 13.3 | 3.55 |

What it says:
- **The level itself is not a fill a stop can get.** The first trade through it is a tick
  beyond in 234 of 244 sessions, before any spread.
- **The level goes in a burst.** A median of 36 fills and 86 contracts share the
  triggering timestamp and reach 8 ticks through. The longer the level has stood, the
  larger the burst.
- **Models a and b are the two ends.** Where a one-contract stop fills inside the burst
  is not in these records. If the burst is one large order, model b is the answer; if it
  is a chain of stops, the fill is somewhere inside.
- **The one-tick stop allowance of both cost models is the best case, not a typical one.**

What it does not say: anything about 2010-2021, when a tick was a larger share of the
price; anything about a payoff; and nothing about an order that arrives late, since no
latency is modelled (41 entries are triggered within a second of the orders being placed).
