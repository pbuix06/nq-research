# Power: what each confirmatory test can detect

Status 2026-12-11. Computed before anything is unsealed (task D2, DECISIONS D-033). It
replaces the power table of the implementation spec, which was built from the October
numbers in points. Printed by `scripts/power_table.py`; report
`data/derived/power/power_table.json`. A proposal until the owner copies it into the
pre-registration.

All tests are one-sided at 5%. "Strictest Holm level" is 5% / 3, the level the smallest
of the three p-values (H2b, H3, H1) is tested at. Power below 0.6 is flagged, as the spec
asks.

## The table

| Test | Sample | Smallest effect detected with 80% power | Power at reference effects (at 5%; at the strictest Holm level) |
| --- | --- | --- | --- |
| H1, opening range, mu_sym | 2,805 sessions, about 2,795 trades | 0.030 range units = 0.047 standard deviations; 7.2 points at a 239-point range unit. At the strictest Holm level 0.036 range units | October effect in full: 0.99; 0.97. Half of it: 0.65; **0.47**. 5 points at the development scale: **0.44**; **0.26** |
| H2a, positive control | 2,524 sessions with both returns | Correlation 0.050 (R2 0.24%) | Published effect in full: 1.00. Half: 0.99. A quarter: 0.63. Outside the Holm family |
| H2b, after publication | 1,311 dates (NQ's count) | Correlation 0.069 (R2 0.47%). At the strictest Holm level 0.082 | Published effect in full: 1.00; 1.00. Half: 0.88; 0.76. A quarter: **0.41**; **0.24** |
| H3, flow interaction | 3,835 dates (NQ's count) | No figure yet | The test is on an interaction with a flow measure that is not built |
| Forward check | At most 149 sessions to 2027-02-26 | 0.20 standard deviations = 0.13 range units | October effect in full: **0.24**. It cannot confirm anything |

Bold: below 0.6.

Against the spec's table: H1 is reproduced (0.047 standard deviations; power 0.99, 0.65
against 0.68, 0.44 against 0.45). H2a, H2b and the forward check have fewer observations
than the spec assumed (2,524 against about 2,650; 1,311 against about 1,375; 149 against
about 170), so their detectable effects are a little larger.

## Where the inputs come from

**Sample sizes: the sessions table, no prices.** `imom.market.samples`. A session can
trade if it is a full day with all 390 bars, is not a roll-switch session and has a range
unit (20 such full days before it in its partition). It has both returns if, in addition,
the session before it has its 16:00 bar.

| Window | Calendar | Full, all bars | Also not a roll switch | Can trade | Has both returns |
| --- | ---: | ---: | ---: | ---: | ---: |
| H1: NQ 2010-06-08 to 2021-12-31 | 2,914 | 2,869 | 2,823 | 2,805 | 2,770 |
| H2a: NQ 2010-06-08 to 2020-12-31 | 2,662 | 2,618 | 2,576 | 2,558 | 2,524 |
| H2b: NQ 2021 | 252 | 251 | 247 | 247 | 246 |
| H2b: NQ 2022-01-01 to 2026-06-23 | 1,121 | 1,112 | 1,094 | 1,074 | 1,065 |
| Forward: 2026-06-24 to 2027-02-26, from the calendar | 171 | 169 | 169 | 149 | 147 |

The forward row assumes every bar arrives and no roll switch, so it is an upper count.
For H2b and H3 the panel's dates are taken as NQ's; the other three indices are not on disk.

**Spread of the opening-range payoff: the development window.** The rule on the 1,091
sessions of trial T0002 (2022-01-03 to 2026-06-16), bar fills, no costs. Spread only: no
mean payoff, t or p-value was computed.

| | Trades | Standard deviation |
| --- | ---: | ---: |
| All trades with a range unit | 1,067 | 0.6346 range units |
| Long | 562 | 0.6076 |
| Short | 505 | 0.6638 |
| All 1,087 trades, in points | 1,087 | 175.33 (T0002 recorded 175.33) |

- Median range unit of those sessions: 239.12 points (lowest 141.88, highest 515.12).
- Newey-West variance of the mean over the plain variance: 0.86, 0.82 and 0.81 at lags
  3, 6 and 12. Payoffs on neighbouring days lean against each other. The table uses the
  plain variance, which is the cautious choice here; with the ratio at lag 6 the H1
  figure would be 0.027 range units instead of 0.030.

**Reference effects.**
- *H1, "the October effect":* the mean of trial T0002 over its standard deviation, 0.0777
  (13.63 points over 175.33), read from the ledger. In range units that is taken as
  0.0777 x 0.6346 = 0.049. The mean in range units itself is readout R3's and has not
  been computed. With T0002's mean of the two side means (13.50) the figure is 0.0770.
- *H2, "the published effect":* adjusted R2 of 2.45% for the same regression, pooled over
  equity index futures, 1974 to 2020, raw returns (Baltussen, Da, Lammers and Martens,
  Journal of Financial Economics 142, 2021, Table 2 Panel A; t 7.29). A correlation of
  0.157. Gao, Han, Li and Zhou (JFE 129, 2018) report an R2 of 1.6% for the first
  half-hour as predictor on the S&P 500 fund, 1993 to 2013.

## What the figures assume
1. **Normal approximation** throughout (`imom.stats.power`): pinned to statsmodels in
   tests, and checked by simulation with the study's own Newey-West test: over 1,000
   series a planted effect of one detectable unit is found within 2.5 points of 80% of
   the time, and a false alarm raised within 1.4 points of 5%.
2. **The spread in range units is the same in 2010-2021 as in 2022-2026.** That is what
   dividing by the range unit is for, and it cannot be checked before unsealing.
3. **The October effect per standard deviation is the same in range units as in points.**
4. **Trigger rate (1,087 of 1,091 sessions) and long share (53%) as on the development
   window.** No voided day is assumed; none occurred in 2022-2026.
5. **H2: independent observations.** No allowance for volatility clustering, and for the
   panel one observation per date. A design factor above 1 would raise the detectable
   correlation by its square root.
6. **The published effect is a reading aid.** Other instruments, other years, raw returns
   instead of range units. Of the paper, the pooled table was read; the table by
   contract was not.

## For the owner, in the pre-registration
1. The reference effects power is stated at. Proposed: as above.
2. Plain variance (design factor 1) for the table. Proposed: yes.
3. The range unit across the partition boundary at 2022-01-01. Built partition by
   partition, the first 20 full days of 2022 have no unit, which costs H2b and H3 about
   20 dates. Carrying the unit across would need the last 20 ranges of 2021, which are
   sealed. Proposed: leave as built.
4. What follows from the flags. H1 has less than even odds of detecting half the October
   effect at the strictest Holm level. H2b falls below 0.6 only if the effect has shrunk
   to about a third of the published one (two fifths at the strictest Holm level).
   Proposed: both stay tests, with this
   table in the pre-registration; the forward check stays a consistency check.
