# Pre-registration H1: the opening-range first break in NQ, 2010-2021

**DRAFT. Not signed, not tagged. Nothing here is frozen yet.**
Drafted 2026-12-14. The four choices of section 9 were settled by the owner the same day.
To freeze: the owner reads it, fills in section 10, deletes this paragraph and the word
DRAFT, sets `status: frozen` in `configs/study_h1.yaml`, commits, and tags the commit
`prereg-h1-v1`.

Frozen values that code reads are in `configs/study_h1.yaml`, `configs/partitions.yaml`
and `configs/sessions_xnys.csv`. Where this text and a config disagree, this text rules
and the disagreement is a defect to log.

## 1. Why this study exists, and when it was decided

The first study (PREREGISTRATION.md, tag `prereg-v1`) stopped on 2026-12-14 when its
positive control for the close effect, R1, failed. Its decision table stops everything
after that, so its test of the opening-range rule, H1, was never run. That rule's own
gate, the placebo readout R3, had passed.

This is a separate study of H1 alone, decided on 2026-12-14 **after** the results of R1,
R2 and R3 were seen (DECISIONS D-041). It departs from the first study's decision table
on purpose, and says so here. The rule, the sample and the test statistic are those
frozen in `prereg-v1` before any of those results existed.

## 2. Claim and test

| | |
| --- | --- |
| Claim | The opening-range first break carries direction: mu_sym > 0 |
| Statistic | mu_sym, the average of the long-side and the short-side mean payoff, in range units, before costs, bar fills |
| Test | One-sided t on mu_sym with Newey-West errors (lag floor(4 x (n/100)^(2/9)), n = trades in time order), at 5% (choice 1) |
| Sample | NQ, eligible sessions from 2010-06-08 to 2021-12-31 that have a range unit |
| Data | The vendor's `NQ.v.0` one-minute bars on disk, partition `nq_presample`, sealed. No purchase |

## 3. Definitions

As in PREREGISTRATION.md section 3, unchanged: session, counting session, eligible
session, price, range unit (built from the partition's first date, 2010-06-06), the
opening-range rule exactly as explored in October 2026, the observation for H1 and
mu_sym. That includes the settled readings of choices 3, 5, 6 and 9 there: counting
sessions need all 390 bars; prices need the exact bar and one contract; the range unit
is built partition by partition; the range needs all 30 bars and a bar through both
levels voids the day.

## 4. What counts as a pass (choice 2)

The research claim "the rule carries direction in NQ 2010-2021, before costs" needs all
three gates of the first study, unchanged in substance:

| Gate | Rule |
| --- | --- |
| G1 Existence | One-sided p of the t on mu_sym at most 0.05 |
| G2 Direction | The long-side and the short-side mean both above zero, and mu_sym above the 95th percentile of 10,000 sign-randomised draws |
| G3 Stability | mu_sym above zero in at least two of three equal eras (thirds of the sample's sessions in date order); no calendar year above 50% of the summed trade payoffs (a non-positive sum fails); with ranges of 15 and 60 minutes, mu_sym above zero and at least half its size with 30 minutes |

Anything short of all three is a fail. A pass is a research claim about 2010-2021 before
costs. It is not a trading claim: none can be made from history here.

## 5. Reported, not gating

Each is computed once and reported whatever it shows; none changes the verdict.

1. **Costs, under two assumptions (choice 3).** Costs were measured only on the quote
   year, 2025-06-23 to 2026-06-23 (trial T0005): a mean round trip of 3.554 index points
   under pessimistic fills, fees included, when the median range unit was 291.25 points.
   - Cost that scales with volatility: every trade pays 3.554 / 291.25 = 0.0122 RU.
   - Cost fixed in points: every trade pays 3.554 points divided by its own range unit.
   Reported: mu_sym net of each. The first is likely too kind and the second too harsh
   for the early years, when a tick was a larger share of the range.
2. **The 11:00 placebo (choice 4).** The same rule with the range 11:00 to 11:29 and
   orders at 11:30: its mu_sym and its own sign randomisation.
3. A stationary-bootstrap 95% interval for mu_sym (mean block 10 sessions, 10,000
   resamples); the t at half and at double the lag; side means and counts; mu_sym by
   calendar year.

## 6. Power, computed before anything is unsealed

From docs/POWER.md (DECISIONS D-033), at one-sided 5%: about 2,795 trades; the smallest
mu_sym detected with 80% power is 0.030 RU (0.047 standard deviations). Power is 0.99 if
the October effect is real in full (0.0777 standard deviations), 0.65 at half of it and
0.44 at 5 points.

## 7. Known when this was drafted

- On NQ 2022-2026, a window used up for breakouts (R3, trial T0004): mu_sym 0.061 RU,
  above all but 2 of 10,000 sign-randomised draws; the 11:00 range 0.010 RU. Positive in
  every year 2022 to 2026.
- The October numbers (T0001, T0002): a mean of 13.6 to 13.9 points a trade at zero cost.
- The pessimistic round-trip cost on the quote year: 3.554 points (T0005).
- R1 failed: the close effect is too weak in NQ 2010-2020 (T0003). It bears on a
  different rule.
- At least 154 breakout-family result sets exist, all on 2022-2026 or on other
  instruments. No opening-range or breakout statistic has been computed on NQ before
  2022 (PREREGISTRATION.md section 13). R1 read the same bars for the close effect: its
  returns at 15:30 and 16:00, nothing about the opening range.

## 8. Protocol

1. This file, `configs/study_h1.yaml` and `scripts/readout_h1.py` (with
   `imom.readouts.h1`) are committed and tagged `prereg-h1-v1` by the owner, the tag
   pushed, and its hash written into the Trading project the same day.
2. The script refuses to run before that tag, from a draft, from uncommitted code, or a
   second time without a stated reason.
3. It writes the `unseal` row for (`nq_presample`, H1), citing the tag's commit, before it
   loads anything, and loads nothing after 2021-12-31.
4. It runs once. Its ledger row is written before anything is printed. A rerun after any
   change is a new trial.
5. A change to this file after the tag is a deviation, listed in the report; one that
   touches the statistic voids the claim.

## 9. Choices, settled by the owner on 2026-12-14

| # | Question | Settled | Not taken |
| --- | --- | --- | --- |
| 1 | Level of the test | One-sided 5%: one test, no family to correct for | 5% / 3, the strictest Holm level of the first study |
| 2 | What counts as a pass | Gates G1, G2 and G3 of the first study, all three | A t-test alone |
| 3 | Costs | Reported under two scalings, not a gate: costs before 2025 were not measured | A cost gate on an assumed cost |
| 4 | The 11:00 placebo | Reported, with its own randomisation | Not computed |

Carried over unchanged from PREREGISTRATION.md: choices 3, 5, 6 and 9 (section 3 above),
and 22 for draws (10,000 each; the seeds of this study are new and in its config).

## 10. Signature

Until the owner signs, this document binds nothing.

- Section 9 settled: yes, on 2026-12-14.
- Name:
- Date:
- Tag `prereg-h1-v1`: a file cannot hold the hash of its own commit. The hash is written
  into the Trading project the same day, and the `unseal` row in the ledger cites it.
