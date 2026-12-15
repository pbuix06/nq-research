"""The three controls (task D3): worked by hand, then calibrated on synthetic martingales."""

from datetime import timedelta
from functools import partial

import numpy as np
import polars as pl
import pytest
from conftest import TAPE_DAYS, at, make_calendar

from imom.backtest import run
from imom.execution import BarFillModel
from imom.stats import mu_sym, randomise_sides, shuffled_predictor
from imom.strategy import OrbStrategy, sessions_from_calendar

MINUTES = 390
SHIFT = 90  # the time-shifted range starts 90 minutes after the open: 11:00


# ------------------------------------------------------------------ synthetic martingales

def martingale_days(rng, days, *, persistence=0.9, vol_of_vol=0.25):
    """Minute closes for `days` sessions (days x 391; column 0 is the previous close) and each day's volatility.

    A driftless random walk. Each day has its own volatility, which follows a persistent
    process: calm days cluster and so do wild ones.
    """
    shocks = rng.standard_normal(days) * vol_of_vol
    log_vol = np.empty(days)
    level = 0.0
    for d in range(days):
        level = persistence * level + shocks[d]
        log_vol[d] = level
    sigma = np.exp(log_vol)
    steps = rng.standard_normal((days, MINUTES)) * sigma[:, None]
    overnight = rng.standard_normal(days) * sigma * 5.0
    closes = np.empty((days, MINUTES + 1))
    last = 1000.0
    for d in range(days):
        closes[d, 0] = last + overnight[d]
        closes[d, 1:] = closes[d, 0] + np.cumsum(steps[d])
        last = closes[d, -1]
    return closes, sigma


def true_extremes(rng, closes, sigma):
    """Each bar's high and low as a continuous path between its open and close would have made them.

    The largest value of a Brownian path pinned at both ends is (a + b + sqrt((b - a)^2 - 2 s^2 ln U)) / 2
    for a uniform U; the smallest mirrors it. Without this a level is only ever crossed by a bar that
    closes beyond it, and a stop booked at the level gets the overshoot for nothing (see the last test).
    """
    opens, last = closes[:, :-1], closes[:, 1:]
    spread = lambda: np.sqrt((last - opens) ** 2 - 2 * (sigma**2)[:, None] * np.log(rng.random(opens.shape)))  # noqa: E731
    return 0.5 * (opens + last + spread()), 0.5 * (opens + last - spread())


def naive_extremes(closes):
    opens, last = closes[:, :-1], closes[:, 1:]
    return np.maximum(opens, last), np.minimum(opens, last)


def first_break_fast(closes, high, low, start, minutes=30):
    """The opening-range rule on every row at once: (payoff, direction), direction 0 where there is no trade.

    Entry at the level, exit at the last close; a bar through both levels voids the day.
    """
    last = closes[:, 1:]
    level_high = high[:, start:start + minutes].max(axis=1)
    level_low = low[:, start:start + minutes].min(axis=1)
    up = high[:, start + minutes:] > level_high[:, None]
    down = low[:, start + minutes:] < level_low[:, None]
    broke = up | down
    first = broke.argmax(axis=1)
    rows = np.arange(len(closes))
    any_break = broke.any(axis=1)
    is_up, is_down = up[rows, first] & any_break, down[rows, first] & any_break
    direction = np.where(is_up & ~is_down, 1, np.where(is_down & ~is_up, -1, 0))
    entry = np.where(direction > 0, level_high, level_low)
    payoff = np.where(direction != 0, direction * (last[:, -1] - entry), 0.0)
    return payoff, direction


def bars_frame(closes, high, low, days):
    rows = []
    for d, day in enumerate(days):
        for m in range(MINUTES):
            rows.append((at(day, 13, 30) + timedelta(minutes=m), float(closes[d, m]), float(high[d, m]), float(low[d, m]), float(closes[d, m + 1])))
    return pl.DataFrame(
        {
            "ts_open": pl.Series([r[0] for r in rows]).cast(pl.Datetime("ns", "UTC")),
            "open": [r[1] for r in rows], "high": [r[2] for r in rows], "low": [r[3] for r in rows], "close": [r[4] for r in rows],
        }
    )


@pytest.mark.parametrize("start", [0, SHIFT])
def test_the_engine_runs_the_shifted_rule_and_agrees_with_the_fast_version(start):
    rng = np.random.default_rng(7 + start)
    closes, sigma = martingale_days(rng, len(TAPE_DAYS))
    high, low = true_extremes(rng, closes, sigma)
    payoff, direction = first_break_fast(closes, high, low, start)
    sessions = sessions_from_calendar(make_calendar(TAPE_DAYS))
    runs = run(partial(OrbStrategy, range_start_minutes=start), BarFillModel("NQ"), bars_frame(closes, high, low, TAPE_DAYS), sessions)
    assert len(runs) == len(TAPE_DAYS) and (direction != 0).sum() >= 8  # nearly every day trades
    for d, session in enumerate(runs):
        if direction[d] == 0:
            assert session.fills == ()
            continue
        entry, exit_ = session.fills
        assert (1 if entry.side == "buy" else -1) == direction[d]
        assert direction[d] * (exit_.px - entry.px) == pytest.approx(payoff[d], abs=1e-9)
        # No entry before the orders exist: 10:00 for the opening range, 11:30 for the shifted one.
        assert entry.ts >= sessions[d].open_ns + (start + 30) * 60 * 10**9
    with pytest.raises(ValueError):
        OrbStrategy(range_start_minutes=-1)


# ------------------------------------------------------------------ sign randomisation, by hand

def test_mu_sym_by_hand():
    payoff = np.array([2.0, 4.0, -1.0, 3.0, 99.0])
    direction = np.array([1, 1, -1, -1, 0])  # the last session has no trade; its payoff is ignored
    assert mu_sym(payoff, direction) == pytest.approx(0.5 * (3.0 + 1.0))
    with pytest.raises(ValueError, match="at least one long and one short"):
        mu_sym(np.array([1.0, 2.0]), np.array([1, 1]))
    with pytest.raises(ValueError):
        mu_sym(np.array([1.0, np.nan]), np.array([1, -1]))
    with pytest.raises(ValueError):
        mu_sym(np.array([1.0, 2.0]), np.array([1, 2]))


def test_turning_a_trade_over_moves_it_to_the_other_side_with_the_opposite_payoff():
    # Three trades. All eight coin patterns, enumerated by hand below, then compared with the draws.
    payoff, direction = np.array([3.0, 1.0, 2.0]), np.array([1, 1, -1])
    values = set()
    for a in (1, -1):
        for b in (1, -1):
            for c in (1, -1):
                p, d = payoff * (a, b, c), direction * (a, b, c)
                if (d > 0).any() and (d < 0).any():
                    values.add(round(0.5 * (p[d > 0].mean() + p[d < 0].mean()), 12))
    # Observed: longs 3 and 1, short 2: 0.5 * (2 + 2) = 2. It is the largest value any pattern gives.
    assert mu_sym(payoff, direction) == 2.0 and max(values) == 2.0
    got = randomise_sides([payoff], [direction], n_draws=4000, seed=1)
    assert got.observed == 2.0
    # Two of the eight patterns leave one side empty (all long, all short).
    assert got.n_invalid / 4000 == pytest.approx(2 / 8, abs=0.03) and got.n_draws + got.n_invalid == 4000
    # One of the six valid patterns reaches the observed value.
    assert got.p_value == pytest.approx(1 / 6, abs=0.03)
    assert got.draw_q95 <= 2.0 and min(values) <= got.draw_mean <= max(values)


def test_a_payoff_that_follows_the_side_is_found_and_one_that_ignores_it_is_not():
    rng = np.random.default_rng(3)
    n = 400
    direction = rng.integers(0, 2, n) * 2 - 1
    noise = rng.standard_normal(n)
    # The market rises all the time: every long gains half a unit, every short loses it, whatever the rule knows.
    # mu_sym is exactly zero, and it stays zero however the sides are drawn: a turned trade lands on the other side.
    drift_only = direction * 0.5
    assert mu_sym(drift_only, direction) == 0.0
    blind = randomise_sides([drift_only], [direction], n_draws=999, seed=4)
    assert blind.observed == 0.0 and blind.draw_sd == pytest.approx(0.0, abs=1e-12) and blind.p_value == 1.0
    # The rule is right more often than not, on both sides.
    informed = 0.3 + noise
    found = randomise_sides([informed], [direction], n_draws=999, seed=4)
    assert found.p_value <= 0.002 and found.observed > found.draw_q95
    # Same seed, same answer; another seed, the same conclusion.
    assert randomise_sides([informed], [direction], n_draws=999, seed=4) == found
    assert randomise_sides([informed], [direction], n_draws=999, seed=5).p_value <= 0.002


def test_two_aligned_series_share_one_coin_per_session():
    rng = np.random.default_rng(11)
    n = 300
    direction = rng.integers(0, 2, n) * 2 - 1
    payoff = 0.4 + rng.standard_normal(n)
    # The same trades in both series: whatever the coins, the difference is exactly zero in every draw.
    same = randomise_sides([payoff, payoff], [direction, direction], (1.0, -1.0), n_draws=500, seed=2)
    assert same.observed == 0.0 and same.draw_sd == pytest.approx(0.0, abs=1e-12) and same.p_value == 1.0
    # A second rule with nothing in it: the first beats it.
    other = rng.standard_normal(n)
    other_direction = rng.integers(0, 2, n) * 2 - 1
    better = randomise_sides([payoff, other], [direction, other_direction], (1.0, -1.0), n_draws=999, seed=2)
    assert better.observed > 0.2 and better.p_value <= 0.01
    with pytest.raises(ValueError, match="aligned"):
        randomise_sides([payoff, other[:-1]], [direction, other_direction[:-1]], (1.0, -1.0), n_draws=10, seed=1)
    with pytest.raises(ValueError):
        randomise_sides([payoff], [direction], (1.0, -1.0), n_draws=10, seed=1)


# ------------------------------------------------------------------ shuffled predictor, by hand

def test_slope_and_robust_t_by_hand_and_shuffling_inside_groups_only():
    x = np.array([-1.0, 0.0, 1.0, -2.0, 0.0, 2.0])
    y = np.array([-1.0, 1.0, 0.0, -2.0, 1.0, 4.0])
    groups = np.array([2020, 2020, 2020, 2021, 2021, 2021])
    # Slope: sum(x*y) / sum(x^2) = (1 + 0 + 0 + 4 + 0 + 8) / 10 = 1.3 (x has mean 0; y's mean 0.5 drops out).
    # Residuals of y - 0.5 - 1.3x: -0.2, 0.5, -1.8, 0.1, 0.5, 0.9. Leverage 1/6 + x^2/10: 4/15 where |x| = 1 and
    # 17/30 where |x| = 2, so the residuals there are divided by 11/15 and 13/30. Robust variance of the slope:
    # sum(x^2 * scaled residual^2) / 10^2.
    variance = ((0.2 * 15 / 11) ** 2 + (1.8 * 15 / 11) ** 2 + 4 * (0.1 * 30 / 13) ** 2 + 4 * (0.9 * 30 / 13) ** 2) / 100
    got = shuffled_predictor(y, x, groups, n_draws=2000, seed=1)
    assert got.slope == pytest.approx(1.3) and got.t == pytest.approx(1.3 / np.sqrt(variance))
    # Within a year there are 6 orders of x, 36 in all. The shuffled slopes average to zero over them.
    assert got.shuffled_slope_mean == pytest.approx(0.0, abs=0.06) and got.n_draws == 2000
    # One group of a single session cannot move: with every session its own group nothing is shuffled.
    alone = shuffled_predictor(y, x, np.arange(6), n_draws=50, seed=1)
    assert alone.shuffled_slope_sd == pytest.approx(0.0, abs=1e-12) and alone.p_value == 1.0
    for bad in (lambda: shuffled_predictor(y, x[:-1], groups), lambda: shuffled_predictor(y, np.zeros(6), groups, seed=1),
                lambda: shuffled_predictor(np.array([1.0, np.nan, 2.0, 3.0, 4.0, 5.0]), x, groups, seed=1)):
        with pytest.raises((ValueError, TypeError)):
            bad()


def test_a_real_slope_is_found_by_the_shuffle():
    rng = np.random.default_rng(8)
    n = 600
    x = rng.standard_normal(n)
    y = 0.2 * x + rng.standard_normal(n)
    got = shuffled_predictor(y, x, np.repeat([1, 2, 3], n // 3), n_draws=999, seed=2)
    assert got.p_value <= 0.002 and got.slope == pytest.approx(0.2, abs=0.1)
    assert abs(got.shuffled_slope_mean) < 0.01 and got.shuffled_slope_sd == pytest.approx(1 / np.sqrt(n), rel=0.15)


# ------------------------------------------------------------------ the acceptance line: 4 to 6% on a martingale

RUNS, DRAWS = 3000, 199  # with 199 draws, p <= 0.05 means at most 9 draws at or above the observed value: 10 in 200


def randomisation_rates(runs=RUNS, *, true_bars=True, seed=20261211):
    """Share of martingale runs rejected at 5%: the opening rule, the shifted rule, their difference; and the
    average over runs of the opening rule's mean payoff over its standard deviation."""
    rng = np.random.default_rng(seed)
    opening, shifted, difference, ratio = 0, 0, 0, []
    for i in range(runs):
        closes, sigma = martingale_days(rng, 80)
        high, low = true_extremes(rng, closes, sigma) if true_bars else naive_extremes(closes)
        open_payoff, open_side = first_break_fast(closes, high, low, 0)
        late_payoff, late_side = first_break_fast(closes, high, low, SHIFT)
        traded = open_payoff[open_side != 0]
        ratio.append(traded.mean() / traded.std())
        opening += randomise_sides([open_payoff], [open_side], n_draws=DRAWS, seed=i).p_value <= 0.05
        shifted += randomise_sides([late_payoff], [late_side], n_draws=DRAWS, seed=i).p_value <= 0.05
        difference += randomise_sides([open_payoff, late_payoff], [open_side, late_side], (1.0, -1.0), n_draws=DRAWS, seed=i).p_value <= 0.05
    return opening / runs, shifted / runs, difference / runs, float(np.mean(ratio))


def shuffle_rates(runs=RUNS, *, n=1000, warm_up=20, seed=20261212):
    """Share of runs rejected at 5% by the control (robust t) and by the raw slope.

    Daily returns with clustered volatility, divided by a noisy trailing measure of it, as the range unit does.
    """
    rng = np.random.default_rng(seed)
    by_t, by_slope = 0, 0
    years = np.repeat(np.arange(4), n // 4)
    for i in range(runs):
        level, sigma = 0.0, np.empty(n + warm_up)
        for d, shock in enumerate(rng.standard_normal(n + warm_up) * 0.25):
            level = 0.9 * level + shock
            sigma[d] = np.exp(level)
        day_range = sigma * np.exp(0.25 * rng.standard_normal(n + warm_up))
        unit = np.median(np.lib.stride_tricks.sliding_window_view(day_range, warm_up)[:-1], axis=1)  # the 20 days before
        r_rod = sigma[warm_up:] * rng.standard_normal(n) * np.sqrt(385.0) / unit  # previous close to 15:30
        r_lh = sigma[warm_up:] * rng.standard_normal(n) * np.sqrt(30.0) / unit  # 15:30 to 16:00, same day's volatility
        got = shuffled_predictor(r_lh, r_rod, years, n_draws=DRAWS, seed=i)
        by_t += got.p_value <= 0.05
        by_slope += got.p_value_raw_slope <= 0.05
    return by_t / runs, by_slope / runs


@pytest.mark.slow
def test_on_a_martingale_sign_randomisation_rejects_in_4_to_6_percent_of_runs_for_either_range():
    # 8,000 runs: over 3,000 the first seed gave exactly 6.0% for the opening rule, a boundary pass. A separate
    # check over 24,000 runs gave 4.95%, so the count was raised rather than the seed changed (DECISIONS D-034).
    opening, shifted, difference, ratio = randomisation_rates(8000)
    assert 0.04 <= opening <= 0.06
    assert 0.04 <= shifted <= 0.06
    assert abs(ratio) < 0.005  # nothing to find: the mean payoff is zero
    # The direct comparison of the two rules is known to be a little too eager (module docstring).
    assert 0.04 <= difference <= 0.075


@pytest.mark.slow
def test_on_a_martingale_the_shuffled_predictor_rejects_in_4_to_6_percent_of_runs_and_the_raw_slope_does_not():
    by_t, by_slope = shuffle_rates()
    assert 0.04 <= by_t <= 0.06
    # Why the control compares t and not the slope: shared volatility makes the raw comparison reject far too often.
    assert by_slope > 0.10


@pytest.mark.slow
def test_bars_without_true_extremes_hand_the_rule_a_free_overshoot_which_the_control_catches():
    # High and low taken as the larger and smaller of open and close: a level is crossed only by a bar that closes
    # beyond it, yet the entry is booked at the level. A martingale then shows a positive payoff. Any synthetic tape
    # used to calibrate this rule needs true extremes; and booking a stop at its level is not innocent (D-031).
    opening, _, _, ratio = randomisation_rates(1500, true_bars=False, seed=20261213)
    assert ratio > 0.02  # mean payoff over its standard deviation, per trade
    assert opening > 0.07
