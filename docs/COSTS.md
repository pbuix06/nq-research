# Costs: what the quotes show

Status 2026-12-11. A measurement of the market on the development window (NQ, cash hours,
2025-06-23 to 2026-06-23). No trading rule was run and no payoff computed. The cost model
(task C6) and the cost-floor readout (R2) come later and will build on this.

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
  fills later than the standing quote suggests. That is measured at the historical breaks
  in R2.
- **One year only.** Quotes cover 2025-06-23 to 2026-06-23. A tick was a much larger share
  of the price in earlier years; nothing here carries back to 2010-2021.
- **Fees are not included.**
- **Roll weeks are in.** On the last day or two before each quarterly switch the series
  holds the expiring contract, which is less traded.
- **Quotes are seen only when a trade happens.** The spread during a second without a
  trade is not observed.
