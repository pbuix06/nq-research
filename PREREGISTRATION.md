# Pre-registration: intraday momentum in CME equity-index futures

**DRAFT. Not signed, not tagged. Nothing here is frozen yet.**
Drafted 2026-12-11 from the implementation spec and from DECISIONS D-001 to D-034.
Section 12 settled by the owner on 2026-12-14 (DECISIONS D-036; row 23, D-037); the text
below follows it. Still to do before the tag: commit the three readout scripts, then the owner checks
section 13, signs, deletes this paragraph and the word DRAFT, commits, and tags the
commit `prereg-v1`.

Frozen values that code reads are in `configs/study.yaml`, `configs/partitions.yaml`,
`configs/fees.yaml` and `configs/sessions_xnys.csv`. Where this text and a config
disagree, this text rules and the disagreement is a defect to log.

## 1. Question and claims

Does the return from the previous close to 15:30 New York continue into the 16:00 close
in equity-index futures after 2010, does that continuation scale with leveraged-fund
rebalancing flow, and is any of it larger than retail trading costs? The opening-range
breakout is kept as one falsification test. A well-bounded null is a reportable result.

| ID | Claim | Statistic and test | Confirmatory sample | Role |
| --- | --- | --- | --- | --- |
| H2a | The published close effect reproduces: beta > 0 in r_LH = alpha + beta x r_ROD + e | OLS, Newey-West errors, one-sided | NQ, 2010-06-08 to 2020-12-31 | Positive control, outside the error family. A failure triggers a pipeline audit |
| H2b | The effect persists after publication: beta > 0 | Panel OLS, instrument fixed effects, errors clustered by date, one-sided | ES, RTY, YM, 2021-01-01 to 2026-06-23; NQ 2021-01-01 to 2021-12-31 only (choice 2) | Primary |
| H3 | The effect scales with hedging flow: beta2 > 0 in r_LH = alpha_i + beta1 x r_ROD + beta2 x (r_ROD x F) + beta3 x (r_ROD x VIX of the day before) + beta4 x (r_ROD x trend) + e | Same panel estimator, one-sided on beta2 | NQ, ES, RTY, 2010-06-08 to 2026-06-23; RTY from its first CME session in July 2017 (choice 21) | Primary |
| H1 | The opening-range first break carries direction: mu_sym > 0 | One-sided t on mu_sym with Newey-West errors; sign-randomisation p-value as a check | NQ, 2010-06-08 to 2021-12-31 | Primary, framed as falsification |

Error family: Holm's procedure over {H2b, H3, H1} at 5%, one-sided. H2a is outside it.

A research claim needs gates G1, G2, G3 and G7 (section 7). A trading claim needs all
seven. Net profitability cannot be confirmed on history: quotes exist only for one year
that is already used up.

## 2. Samples

| Window | Instruments | History of use | Role |
| --- | --- | --- | --- |
| 2010-06-08 to 2020-12-31 | NQ | Bars used by an earlier level-reaction study; no momentum or breakout statistic computed (owner's statement, choice 7) | H2a |
| 2010-06-08 to 2021-12-31 | NQ | Same | H1 |
| 2021-01-01 to 2026-06-23 | ES, RTY, YM; NQ for 2021 only | NQ 2022-2026 was explored for breakouts and for first-against-last half-hour correlation, so it is left out (choice 2); the other three never downloaded | H2b |
| 2010-06-08 to 2026-06-23 | NQ, ES, RTY | As above | H3 |
| 2022-01-02 to 2026-06-23 | NQ | Used up for breakouts | Development; never evidence for H1 |
| 2025-06-23 to 2026-06-23 | NQ trades and quotes | Used up | Cost measurement only |
| 2026-06-24 onward | All | Sealed | Forward consistency check |

`configs/partitions.yaml` is the enforced form. A sealed partition cannot be loaded until
the ledger holds an `unseal` row for that partition and hypothesis, citing the tag's
commit. ES, RTY and YM may not be downloaded before the tag exists.

## 3. Definitions

- **Session.** 09:30 to 16:00 New York on the days of `configs/sessions_xnys.csv`.
- **Counting session.** A full day (no early close) that has every one of its 390
  one-minute bars.
- **Eligible session.** A counting session that is not a roll-switch session (the first
  session on which the vendor's continuous series holds a new contract).
- **Price.** P(t) is the close of the one-minute bar that ends at New York time t, for
  the one contract held that session. The exact bar is required; no neighbouring bar
  stands in for a missing one.
- **Range unit.** R_t is the median 09:30-16:00 high-minus-low range of the previous 20
  counting sessions, known before the open of session t. It is built partition by
  partition, so the first 20 counting sessions of a partition have none (choice 6).
  Payoffs and returns are divided by R_t and reported in range units (RU), with basis
  points as a secondary unit.
- **Returns.** r_ROD = [P_t(15:30) - P_{t-1}(16:00)] / R_t and
  r_LH = [P_t(16:00) - P_t(15:30)] / R_t. Session t-1 is the previous row of the
  calendar. If it closed early or has no bar ending at 16:00, session t has no r_ROD
  (choice 4). Both prices of a return must come from the same contract.
- **Observation for H2 and H3.** An eligible session with a range unit, r_ROD and r_LH.
- **Opening-range rule, exactly as explored in October 2026.** The range is the highest
  high and lowest low of the 30 bars 09:30 to 09:59; it exists only if all 30 are there.
  From 10:00 the first bar trading strictly through either level opens one position in
  that direction at the level. Exit at P(16:00). No stop, no second entry. A bar that
  trades through both levels voids the day.
- **Observation for H1.** A trade of that rule on an eligible session with a range unit.
  Its payoff is (exit - entry) x direction / R_t.
- **Symmetric payoff.** mu_sym is the average of the long-side mean payoff and the
  short-side mean payoff, in RU.
- **Close-momentum rule** (for the cost readout only). At 15:30 buy one contract if
  r_ROD > 0, sell one if r_ROD < 0, do nothing if it is zero or missing. Exit at 16:00.
- **Flow intensity.** F for index i on day t is the sum over leveraged funds k of
  A x L x (L - 1), divided by DV. A is the fund's net assets at the prior close, L its
  leverage multiple, DV the trailing 20-session mean dollar volume of future i between
  15:30 and 16:00. F is standardised over the panel. The list of funds and the source of
  their assets are not fixed yet (section 10).

## 4. Inference

- Tests are one-sided at 5%. Holm over {H2b, H3, H1}.
- Newey-West lag: floor(4 x (n/100)^(2/9)). Results at half and at double that lag are
  reported beside it.
- Confidence intervals: stationary bootstrap, mean block 10 sessions, 10,000 resamples,
  seed in `configs/study.yaml`.
- Panel errors are clustered by date; the effective sample is the number of dates.
- Out-of-sample R2 against the expanding-window mean, with the Clark-West test, is
  secondary.
- The deflated Sharpe ratio is reported only for development-sample results and uses the
  full trial count of the breakout family from the ledger, the imported earlier trials
  included (choice 8).

## 5. Controls

| Control | Construction | Rules out |
| --- | --- | --- |
| Drift | mu_sym by construction; an always-long position from 10:00 is reported beside it | Beta mistaken for signal |
| Sign randomisation | Every trade keeps its entry and exit; its side is drawn by a fair coin; a turned trade has the opposite payoff and counts on the other side. 10,000 draws. The p-value is the share of draws with mu_sym at or above the observed value | A payoff that needs no directional information |
| Time-shifted range | The same rule with the range 11:00 to 11:29 and entries from 11:30, with its own sign randomisation | An opening-specific story when the effect is generic intraday trend |
| Shuffled predictor | r_ROD permuted across sessions within each calendar year, 10,000 times. Compared: the slope's heteroskedasticity-robust t (HC3). The p-value is the share of shuffles with t at or above the observed t. The mean and spread of the shuffled slopes are reported (choice 17) | A spurious beta from heteroskedasticity or calendar structure |
| Placebo asset for H3 | The H3 regression on ZN returns with the equity flow measure | A flow proxy that is only a time trend |
| Planted effect and planted leak | Synthetic tapes with a known drift, and a feature built from the future return | A pipeline that cannot detect a real effect, or cannot catch a leak |

Calibrated on synthetic martingales (DECISIONS D-034): the two randomisations and the
shuffle each reject in 4 to 6% of runs at a nominal 5%.

## 6. Fills and costs

- **Fill model a (bars).** A market order fills at the close of the bar that has just
  ended. A stop fills at its level, in the first later bar that trades strictly through
  it. Every statistic of H1, H2 and H3 uses model a with no costs.
- **Fill model b (trades and quotes, pessimistic).** A stop is triggered by the first
  trade strictly through its level and fills at the worst of: every price traded at that
  timestamp, the quote before it, and the quote before the next order. A market order at
  a bar's end fills at the worst of the prices of the last timestamp before that moment,
  the quote before it, and the quote before the first order at or after it. No latency,
  no parameter. Usable only where quotes exist: NQ, 2025-06-23 to 2026-06-23.
- **Fees.** `configs/fees.yaml`: Interactive Brokers, lowest volume tier; NQ 2.24 US
  dollars a contract and side as checked on 2026-12-11. Today's fees are applied to all
  of history.
- **Tick floor.** Half a tick a side for the spread, one further tick for a stop entry,
  plus fees.
- **Measured spread.** Half the quoted spread measured for the order's half-hour (the
  by-second column of docs/COSTS.md), one further tick for a stop entry, plus fees.
- **Contract for any trading claim:** NQ. The micro contract's spread has not been
  measured.
- **Cost treatments reported, and no others:** model a with the tick floor; model a with
  the measured spread; model b with fees.

## 7. Gates

| Gate | Rule | Applies to |
| --- | --- | --- |
| G1 Existence | Holm-adjusted one-sided p <= 0.05 on the confirmatory sample | H1, H2b, H3 |
| G2 Direction | H1: long-side and short-side means both positive, and mu_sym above the 95th percentile of the sign-randomised draws. H2b: the observed slope's robust t above the 95th percentile of the shuffled-predictor draws (choice 17) | H1, H2b |
| G3 Stability | Positive in at least two of three equal eras; no calendar year above 50% of cumulative payoff. H1 also keeps its sign and half its size at 15- and 60-minute ranges | All |
| G4 Cost survival | Net mean above zero under fill model b with fees on the quote year, and under model a at 1.5 times the measured-spread cost (spread charge and fees) on the quote year, and under the tick floor on the last third of the confirmatory sample (choice 13) | Trading claim |
| G5 Forward consistency | Forward mean not below the confirmatory estimate by more than 1.645 forward standard errors | Trading claim |
| G6 Execution | Mean absolute paired fill difference, model against broker, at most one tick over 60 paper sessions, then over 100 live one-lot fills | Trading claim |
| G7 Integrity | The confirmatory script ran once from the tagged commit. Deviations are listed; one that touches a statistic voids the claim | All |

Robustness family, fixed here: Newey-West lag at half and double; range lengths of 15
and 60 minutes; the 11:00 range; three equal eras; calendar years; H2b with NQ 2022-2026
added (choice 2). Nothing else is varied.

## 8. Power, computed before anything is unsealed

From docs/POWER.md (DECISIONS D-033). One-sided 5%; "Holm" is 5% / 3.

| Test | Sample | Detected with 80% power | Power at reference effects (at 5%; at Holm) |
| --- | --- | --- | --- |
| H1 | 2,805 sessions, about 2,795 trades | mu_sym of 0.030 RU = 0.047 standard deviations | October effect in full 0.99; 0.97. Half 0.65; 0.47. 5 points 0.44; 0.26 |
| H2a | 2,524 sessions | Correlation 0.050 | Published effect in full 1.00. Half 0.99. A quarter 0.63 |
| H2b | 1,311 dates (NQ's calendar as a stand-in for the dates ES, RTY and YM will cover) | Correlation 0.069 | Published in full 1.00; 1.00. Half 0.88; 0.76. A quarter 0.41; 0.24 |
| H3 | 3,835 dates by NQ's count | Not computed: the flow measure is not built | |
| Forward check | At most 149 sessions to 2027-02-26 | 0.20 standard deviations | October effect 0.24. A consistency check; it confirms nothing |

"October effect": the mean of ledger trial T0002 over its standard deviation, 0.0777.
"Published effect": adjusted R2 of 2.45% for the same regression on pooled equity index
futures, 1974-2020 (Baltussen, Da, Lammers and Martens 2021, Table 2). Power below 0.6
is underpowered by the spec's line: H1 at half the October effect under Holm, H1 at 5
points, H2b at a quarter of the published effect, and the forward check. They stay in
as registered (choice 16).

## 9. The three readouts before any unsealing of H1, H2b and H3

Each is run once by a committed script, with its ledger row written before its result
is discussed.

| Readout | Question | Data | Method | Promising if | Stop or re-scope if |
| --- | --- | --- | --- | --- | --- |
| R1 Positive control (H2a) | Does the published close effect appear in these NQ bars? | NQ, 2010-06-08 to 2020-12-31 | Regression of r_LH on r_ROD, Newey-West errors, shuffled-predictor control | Pass: beta > 0 with t >= 2, and the shuffle p-value <= 0.05 | Anything else is a fail (choice 20). A pipeline audit follows; if it finds no defect, the study stops. A defect it finds is fixed, logged as a deviation, and R1 runs again as a new trial |
| R2 Cost floor | What do a stop entry at the range and a 15:30-16:00 round trip cost? | NQ trades and quotes, the quote year | Fill model b against model a at each break and at 15:30 and 16:00; fees | Opening range: mean round-trip cost under model b with fees below 40% of the development gross mean of T0002. Close momentum: its mean payoff in R1's sample, in RU, times the median range unit of the quote year, above its mean round-trip cost under model b with fees (choice 19) | Cost above either line. The matching trading claim is withdrawn; the research claim continues |
| R3 Placebo decomposition | Is the October result more than drift and chance? | NQ, 2022-01-02 to 2026-06-23, not evidence | mu_sym, sign randomisation, the 11:00 range, by-year table, all in RU | mu_sym above the 95th percentile of the sign-randomised draws, and mu_sym of the 09:30 range above mu_sym of the 11:00 range (choice 18) | Otherwise H1 is withdrawn from the confirmatory family before unsealing, and logged |

R1 has no middle ground (choice 20). With 2,524 sessions, half the published effect
would give power 0.99, so a t below 2 means the effect in NQ is at most a small fraction
of the published one, a size H2b could not detect either (power 0.41 at a quarter).

| R1 | R2 | R3 | Decision |
| --- | --- | --- | --- |
| Pass | Pass | Pass | Proceed to unsealing with H2b, H3 and H1 |
| Pass | Pass | Fail | Proceed with H2b and H3; H1 withdrawn |
| Pass | Fail | Either | Proceed as a mechanism study; no live path is planned |
| Fail | Either | Either | Stop. Write the negative result |

R2 has two lines, one per rule. In this table R2 is a Pass if at least one line passes; a
live path is planned only for a rule whose line passed, and the other rule's trading
claim is withdrawn (choice 23).

The memo reports three numbers whatever the outcome: per-trade dispersion in RU, the
minimum detectable effect of each confirmatory test, and the breakout-family trial count
from the ledger.

## 10. What this tag freezes, and what comes later

Frozen by `prereg-v1`: sections 1 to 9 and 11, the four config files, and the three
readout scripts, which must be committed before the tag: `scripts/readout_r1.py`,
`scripts/readout_r2.py`, `scripts/readout_r3.py` and the package `imom.readouts`. Each
refuses to run before the tag, from a draft, from uncommitted code, or a second time
without a stated reason; R1 writes its `unseal` row before it loads anything sealed.

Not built yet, and therefore not frozen by this tag: the panel estimator, the flow
measure (the fund list, the source of fund assets, the VIX and trend series), the session
lists of ES, RTY and YM, and the confirmatory script for H2b, H3 and H1. They are added
under a second tag, `confirm-v1`, after a "go" and before any `unseal` row for those
three hypotheses. That tag may add those items and nothing else. It may not change
sections 1 to 9. A point this text leaves open is settled there by a logged deviation,
written before the data is loaded (choice 1).

## 11. Protocol

1. This file, the configs and the readout scripts are committed and tagged `prereg-v1`
   by the owner.
2. The tag is pushed to the private remote, and its commit hash is written into the
   Trading project the same day.
3. No sealed partition is loaded before the ledger holds an `unseal` row citing that hash.
4. Each readout and each confirmatory script runs once. A rerun after any change is a
   new trial with a new number.
5. H1 may be withdrawn before unsealing only by readout R3's rule, and the withdrawal is
   logged.
6. Every statistic that could be read as evidence gets one ledger row, failures
   included, before it is discussed.
7. A change to this file after the tag is a deviation. It is listed in the report; one
   that touches a statistic voids the claim it touches.

Known when this was drafted, and stated so that it cannot be mistaken for foresight:
- The opening-range payoff on NQ 2022-2026 (ledger T0001, T0002): mean 13.63 points,
  t 2.56, zero costs, model a. Exploratory, on a used-up window.
- The fill comparison on the quote year (D-031): model b fills a stop a median of 9
  ticks and a mean of 12 from the level; a round trip costs a mean of 3.55 points with
  fees. So both inputs of the opening-range half of R2 were known when its line was
  written.
- The spread of the opening-range payoff: 0.63 RU (D-033). Its mean in RU has not been
  computed.
- No return r_ROD or r_LH has been computed from market data in this repository.

## 12. Choices, settled by the owner on 2026-12-14

Every row as in the column "Settled", which is what the text above says. Rows 2 and 20
were revised from the first draft (DECISIONS D-036); the first draft's reading is in
the column "Not taken".

| # | Question | Settled | Not taken | Source |
| --- | --- | --- | --- | --- |
| 1 | One tag or two | Two: `prereg-v1` now, `confirm-v1` before unsealing (section 10) | One tag after the panel estimator and the confirmatory script exist; R1 then moves past 10 January | Spec protocol, point 1 |
| 2 | NQ 2022-2026 inside H2b, although that window was explored in October for a related correlation | Leave it out. H2b uses NQ for 2021 only, and ES, RTY and YM for the whole window. Their dates are the same and the four move closely together, so little is lost. H2b with NQ 2022-2026 added is reported as one fixed robustness line | Keep it, as the spec says (the first draft) | D-027, D-036 |
| 3 | Which sessions count | Full days with all 390 bars; roll-switch sessions out | Allow sessions with a few missing bars | D-027, docs/DATA_QUALITY.md |
| 4 | Session after an early close or a missing 16:00 bar | No r_ROD, so no observation | Use the early close's 13:00 price | D-027 |
| 5 | Exact bar and same contract for every price | Yes | Nearest bar; allow a contract change | D-027 |
| 6 | Range unit at the start of a partition | Built per partition: the first 20 full days of 2022 have none (about 20 dates of H2b and H3) | Carry it across; needs the sealed 2021 ranges | D-033 |
| 7 | What was computed on NQ before 2022 | The statement in section 13, from a search of the owner's project folders on 2026-12-14 | | Open question 2, D-036 |
| 8 | How many opening-range variants were tried by hand in the October session | Unknown. The rule is a published trader's method (Fabervale), tried over about five to six days; the deflated Sharpe ratio is reported as a lower bound on the deflation | A count, if one is found | Open question 6, D-036 |
| 9 | Opening-range readings | Range needs all 30 bars; both sides in one bar voids the day; no trade on a zero or missing r_ROD | | D-028 |
| 10 | Broker, tier and contract | Interactive Brokers, lowest tier, NQ; today's fees for all of history | MNQ: 2.7 times the fee in points, spread unmeasured | D-029 |
| 11 | Spread column and stop allowance | By second; the tick floor's one tick, kept as written | A measured allowance; the fill comparison says one tick is the best case | D-029, D-031 |
| 12 | Definition of fill model b | As in section 6 | A model that fills inside the burst; needs order-by-order data | D-031 |
| 13 | Gate G4. The spec says "L1-pessimistic fill model at 1.5 times measured cost"; under model b the spread is already inside the fill | Model b with fees once; the 1.5 on model a with the measured spread | Model b with 1.5 times fees | D-031 |
| 14 | The 41 of 244 quote-year entries triggered within a second of 10:00:00 | They stay; the share is reported | Require the orders to rest some seconds first: a rule change | D-031 |
| 15 | Reference effects and plain variance for the power table | As in section 8 | | D-033 |
| 16 | What follows from the underpowered flags | H1 and H2b stay tests; the forward check stays a consistency check | Register H2b as estimation with an interval, the spec's fallback | D-033 |
| 17 | Shuffled predictor, in gate G2 for H2b and in R1. The spec says the shuffled beta should be "indistinguishable from zero" and "the control near zero"; shuffled slopes average zero by construction | Compare the robust t; the line in both places is the shuffle p-value <= 0.05 | Compare slopes, which rejects 17% of the time with nothing there | D-034 |
| 18 | "The 09:30 range beats the 11:00 range" in R3 | mu_sym of the one above mu_sym of the other, as numbers; the eager p-value of the difference is reported and labelled | Require the difference itself to be significant | D-034 |
| 19 | Which cost R2 compares, and what "today's R_t" is | Model b with fees: the pessimistic end. Today's R_t is the median range unit of the quote year. Both opening-range inputs were already known (section 11) | The measured-spread cost; the last range unit instead of the median | Spec, R2 |
| 20 | R1 with t between 1 and 2 | No middle ground: pass needs beta > 0, t >= 2 and the shuffle p-value <= 0.05; anything else is a fail (section 9) | A written decision by the owner in the grey zone (the first draft); counting it as a pass | Spec, R1; D-036 |
| 21 | RTY in H3 | From its first CME session in July 2017 | Drop RTY from H3 | Note of 2026-12-10 |
| 22 | Draws and seeds | 10,000 draws for bootstrap, sign randomisation and shuffle; seeds in `configs/study.yaml` | | Spec |
| 23 | How R2's two lines enter the decision table. Added 2026-12-14, while writing the readout scripts | R2 is a Pass if at least one line passes; a live path only for a rule whose line passed | R2 is a Pass only if both lines pass | Spec, R2; D-037 |

## 13. Signature

Until the owner signs, this document binds nothing. The two statements below were drafted
from what the owner said on 2026-12-14 and from a search of his project folders; he
corrects them if they are wrong.

- Section 12 settled: yes, on 2026-12-14, every row as in its column "Settled".
- Computed on NQ before 2022: no opening-range, breakout or close-effect statistic. One
  related study: "P1b" (folder `futures-orderflow-trading`, July 2026) measured price
  moves 5 to 30 minutes after touches of the prior day's levels and the overnight high
  and low between 09:30 and 11:00, on NQ 2010-2026. Elsewhere: opening-range tests on
  single stocks (2020-2023) and daily momentum on SPY and QQQ (folder
  `mid-frequency-trading-bot`); code for the close effect on ES that was apparently
  never run, as no ES data or result is on disk (folder `ofi-trading`). Only those
  folders were searched; work done outside them (charting tools, other machines) is not
  covered.
- Opening-range variants tried by hand in October 2026: unknown. The rule is a published
  trader's method (Fabervale), tried over about five to six days.
- Name:
- Date:
- Tag `prereg-v1` created on commit:
