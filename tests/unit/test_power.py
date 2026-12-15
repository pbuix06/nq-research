"""Power and minimum detectable effect (task D2): against statsmodels, against the spec's table, and by simulation."""

from datetime import date, timedelta
from math import sqrt

import numpy as np
import polars as pl
import pytest
from statsmodels.stats.power import NormalIndPower, normal_power

from imom.market import COUNT_NAMES, count_sessions, flag_sessions
from imom.stats import (
    design_factor,
    hac_mean,
    holm_levels,
    mde_correlation,
    mde_one_sided,
    payoff_dispersion,
    power_correlation,
    power_one_sided,
    se_mean,
    se_mu_sym,
    z_upper,
)


def test_quantiles_and_the_two_formulas_agree_with_statsmodels():
    assert z_upper(0.05) == pytest.approx(1.6448536269514722, abs=1e-12)
    for d, n, alpha in ((0.05, 2790, 0.05), (0.0398, 2790, 0.05 / 3), (0.19, 170, 0.05), (0.0, 500, 0.05), (-0.02, 900, 0.10)):
        ours = power_one_sided(d, se_mean(1.0, n), alpha)
        assert ours == pytest.approx(normal_power(d, n, alpha, alternative="larger"), abs=1e-10)
    for n, alpha, power in ((2790, 0.05, 0.80), (170, 0.05, 0.80), (1375, 0.05 / 3, 0.90)):
        ours = mde_one_sided(se_mean(1.0, n), alpha, power)
        theirs = NormalIndPower().solve_power(nobs1=n, alpha=alpha, power=power, ratio=0, alternative="larger")
        assert ours == pytest.approx(theirs, rel=1e-4)  # statsmodels searches numerically; the exact check is the next line
        assert power_one_sided(ours, se_mean(1.0, n), alpha) == pytest.approx(power, abs=1e-12)  # the two are inverses


def test_the_specs_power_table_is_reproduced_within_rounding():
    # H1: 2,915 sessions at a 96% trigger rate ("about 2,790 trades"); the October run had a mean of 13.90 points
    # and a per-trade spread of 175.13 (ledger row T0001).
    n, sd, october = round(2915 * 0.96), 175.13, 13.90
    assert round(mde_one_sided(se_mean(1.0, n)), 3) == 0.047
    assert round(mde_one_sided(se_mean(sd, n))) == 8  # "about 8 points"
    assert round(power_one_sided(october, se_mean(sd, n)), 2) == 0.99
    assert round(power_one_sided(october / 2, se_mean(sd, n)), 2) == 0.68
    assert round(power_one_sided(5.0, se_mean(sd, n)), 2) == 0.45
    assert power_one_sided(october / 2, se_mean(sd, n), holm_levels(0.05, 3)[0]) == pytest.approx(0.50, abs=0.015)  # "about 0.50"
    # Forward check: about 170 sessions.
    assert round(mde_one_sided(se_mean(1.0, 170)), 2) == 0.19 and round(mde_one_sided(se_mean(sd, 170))) == 33
    # H2a and H2b: correlations.
    assert round(mde_correlation(2650), 3) == 0.048 and round(mde_correlation(2650) ** 2 * 100, 2) == 0.23
    assert round(mde_correlation(1375), 3) == 0.067 and round(mde_correlation(1375) ** 2 * 100, 2) == 0.45


def test_correlation_power_inverts_its_mde_and_design_scales_the_sample():
    rho = mde_correlation(1375, 0.05, 0.80)
    assert power_correlation(rho, 1375) == pytest.approx(0.80, abs=1e-12)
    assert power_correlation(0.0, 1375) == pytest.approx(0.05, abs=1e-12)
    # A design factor of 2 is the same as half the sample (through n - 3).
    assert mde_correlation(2003, design=2.0) == pytest.approx(mde_correlation(1003), abs=1e-12)
    assert mde_one_sided(se_mean(1.0, 1000, design=2.0)) == pytest.approx(mde_one_sided(se_mean(1.0, 500)), abs=1e-12)


def test_mu_sym_standard_error():
    # Equal sides of equal spread: the same as the plain mean of all trades.
    assert se_mu_sym(2.0, 500, 2.0, 500) == pytest.approx(se_mean(2.0, 1000), abs=1e-15)
    # Worked by hand: half the root of 3^2/90 + 4^2/160 = half the root of 0.2.
    assert se_mu_sym(3.0, 90, 4.0, 160) == pytest.approx(0.5 * sqrt(0.2), abs=1e-15)
    # An uneven split costs a little: 573 long and 514 short against 1,087 pooled.
    assert se_mu_sym(1.0, 573, 1.0, 514) / se_mean(1.0, 1087) == pytest.approx(1.0015, abs=2e-4)


def test_holm_levels():
    assert holm_levels(0.05, 3) == pytest.approx([0.05 / 3, 0.025, 0.05])
    assert holm_levels(0.05, 1) == [0.05]


def test_bad_arguments_are_refused():
    for call in (
        lambda: z_upper(0.0), lambda: power_one_sided(1.0, 0.0), lambda: mde_one_sided(1.0, 0.05, 1.0),
        lambda: se_mean(1.0, 0), lambda: se_mu_sym(1.0, 0, 1.0, 5), lambda: mde_correlation(3),
        lambda: power_correlation(1.0, 100), lambda: holm_levels(0.05, 0), lambda: design_factor(np.ones(10), 2),
        lambda: design_factor(np.arange(3.0), 2), lambda: payoff_dispersion(np.array([1.0, 2.0, 3.0]), np.array([True, False, False]), [1]),
        lambda: payoff_dispersion(np.array([1.0, np.nan, 3.0, 4.0]), np.array([True, True, False, False]), [1]),
    ):
        with pytest.raises(ValueError):
            call()


def test_design_factor_by_hand_and_against_the_hac_mean():
    x = np.array([1.0, 3.0, 2.0, 5.0, 4.0])  # deviations -2, 0, -1, 2, 1; sum of squares 10
    # lag 1: products of neighbours 0 + 0 - 2 + 2 = 0, so the factor is 1. lag 2 adds the second-order
    # products (2 + 0 - 1 = 1) with weight 1/3: 1 + 2 * (2/3 * 0 + 1/3 * 1/10) = 1 + 1/15.
    assert design_factor(x, 0) == 1.0
    assert design_factor(x, 1) == pytest.approx(1.0, abs=1e-15)
    assert design_factor(x, 2) == pytest.approx(1 + 1 / 15, abs=1e-15)
    # It is the factor by which the Newey-West standard error of `hac_mean` differs from its lag-0 one.
    rng = np.random.default_rng(5)
    y = np.empty(4000)
    y[0] = rng.standard_normal()
    for t in range(1, len(y)):
        y[t] = 0.5 * y[t - 1] + rng.standard_normal()
    for lag in (1, 6, 12):
        assert design_factor(y, lag) == pytest.approx((hac_mean(y, lag).se / hac_mean(y, 0).se) ** 2, rel=1e-9)
    assert 2.3 < design_factor(y, 12) < 3.0  # an AR(1) of 0.5 has a long-run factor of 3; Bartlett weights fall short of it


def test_dispersion_reports_spread_and_nothing_else():
    payoff = np.array([1.0, -1.0, 3.0, -3.0, 2.0, 0.0, 5.0, -4.0])
    is_long = np.array([True, False, True, False, True, False, True, False])
    got = payoff_dispersion(payoff, is_long, [1, 2])
    assert (got.n, got.n_long, got.n_short) == (8, 4, 4)
    assert got.sd == pytest.approx(payoff.std(ddof=1)) and got.sd_long == pytest.approx(np.std([1, 3, 2, 5], ddof=1))
    assert got.sd_short == pytest.approx(np.std([-1, -3, 0, -4], ddof=1))
    assert set(got.design) == {1, 2} and got.design[1] == pytest.approx(design_factor(payoff, 1))
    assert not any("mean" in name or name == "t" for name in got.__dataclass_fields__)
    # Adding a constant to every payoff changes no field: the measurement cannot see the mean.
    shifted = payoff_dispersion(payoff + 7.0, is_long, [1, 2])
    assert (shifted.sd, shifted.sd_long, shifted.sd_short) == pytest.approx((got.sd, got.sd_long, got.sd_short))
    assert shifted.design[2] == pytest.approx(got.design[2])


@pytest.mark.slow
def test_a_planted_effect_of_one_mde_is_detected_four_times_in_five_and_the_null_one_time_in_twenty():
    # The spec's two lines: 80% +/- 2.5 points with the effect planted, 5% +/- 1.4 points without, over 1,000 series.
    # The test applied is the study's own: the Newey-West t of the mean, one-sided at 5%.
    rng = np.random.default_rng(20261211)
    n, runs, sd = 2790, 1000, 0.62
    mde = mde_one_sided(se_mean(sd, n))
    crit = z_upper(0.05)
    hits = sum(hac_mean(mde + sd * rng.standard_normal(n)).t > crit for _ in range(runs))
    false_alarms = sum(hac_mean(sd * rng.standard_normal(n)).t > crit for _ in range(runs))
    assert abs(hits / runs - 0.80) <= 0.025
    assert abs(false_alarms / runs - 0.05) <= 0.014


# ------------------------------------------------------------------ sample counts

def sessions(rows):
    """rows: (early close, complete, roll switch), one per consecutive day from 1 June 2020."""
    return pl.DataFrame(
        {
            "session_date": [date(2020, 6, 1) + timedelta(days=i) for i in range(len(rows))],
            "is_early_close": [r[0] for r in rows],
            "is_complete": [r[1] for r in rows],
            "is_roll_switch": [r[2] for r in rows],
        }
    )


FULL, EARLY, HOLE, ROLL = (False, True, False), (True, True, False), (False, False, False), (False, True, True)


def test_flags_of_a_hand_worked_partition():
    #        day:  1     2     3      4     5     6     7     8     9
    table = sessions([FULL, FULL, EARLY, FULL, HOLE, FULL, ROLL, FULL, FULL])
    got = flag_sessions(table, window=3)
    assert got["counting"].to_list() == [True, True, False, True, False, True, True, True, True]
    # Three counting sessions are behind it from day 5 on (days 1, 2 and 4).
    assert got["has_unit"].to_list() == [False, False, False, False, True, True, True, True, True]
    assert got["eligible"].to_list() == [True, True, False, True, False, True, False, True, True]
    assert got["trade"].to_list() == [False, False, False, False, False, True, False, True, True]
    # Day 6 follows a day with a hole: no 16:00 price behind it. Day 8 follows the roll-switch day, which has one.
    assert got["pair"].to_list() == [False, False, False, False, False, False, False, True, True]
    assert tuple(count_sessions(table, date(2020, 6, 1), date(2020, 6, 9), window=3)) == COUNT_NAMES
    assert count_sessions(table, date(2020, 6, 1), date(2020, 6, 9), window=3) == {
        "calendar": 9, "counting": 7, "eligible": 6, "has_unit": 5, "trade": 3, "pair": 2,
    }
    # A window inside the partition keeps the flags of the whole partition: day 8 still has its unit.
    assert count_sessions(table, date(2020, 6, 8), date(2020, 6, 9), window=3) == {
        "calendar": 2, "counting": 2, "eligible": 2, "has_unit": 2, "trade": 2, "pair": 2,
    }
    # Order of the rows does not matter, and a first session never has a previous one.
    assert flag_sessions(table.reverse(), window=3).equals(got)
    assert flag_sessions(sessions([FULL, FULL]), window=1)["pair"].to_list() == [False, True]
    with pytest.raises(ValueError):
        flag_sessions(table, window=0)
