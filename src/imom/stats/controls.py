"""The study's three controls (task D3). Each asks: would this result appear with the information removed?

Sign randomisation (H1, readout R3)
    Keep every trade's entry and exit, draw its side by a fair coin. A trade whose side
    is turned over has the opposite payoff and counts on the other side. The statistic
    is mu_sym, the average of the long-side and the short-side mean. The p-value is the
    share of draws at or above the observed value. It rules out a payoff that needs no
    directional information.

Time-shifted range (readout R3)
    The same rule and the same sign randomisation on a range taken later in the day
    (11:00 to 11:29, entries from 11:30; `OrbStrategy(range_start_minutes=90)`). It rules
    out an opening-specific story when the effect is generic intraday trend. The two
    rules can also be compared directly: mu_sym of the one minus mu_sym of the other,
    with one coin per session turning both rules' trades of that session. That
    comparison is a little too eager: the later trade's side depends on how the earlier
    one has gone, which the coin ignores. On a martingale it rejects in about 6% of runs,
    not 5%.

Shuffled predictor (H2, readout R1)
    Permute r_ROD across sessions within each year and re-estimate the slope of r_LH on
    it. Compared on a heteroskedasticity-robust t of the slope (the HC3 form), not on
    the slope: on a day when volatility is high both returns are large, and a comparison
    of raw slopes then rejects three times too often with nothing there. The mean and
    spread of the shuffled slopes are returned as well ("the control near zero").

The tests check the three on synthetic martingales with volatility clustering: each
rejects in 4 to 6% of runs when there is nothing to find.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Randomisation:
    observed: float
    p_value: float  # (1 + draws at or above the observed value) / (1 + valid draws)
    n_draws: int  # valid draws
    n_invalid: int  # draws that left one side of one series without a trade
    draw_mean: float
    draw_sd: float
    draw_q95: float  # the 95th percentile of the draws


@dataclass(frozen=True)
class ShuffledPredictor:
    slope: float
    t: float  # heteroskedasticity-robust (HC3), no lags
    p_value: float  # (1 + shuffles with t at or above the observed t) / (1 + shuffles)
    p_value_raw_slope: float  # the same comparison on the slope itself; not the control, kept to show the difference
    n_draws: int
    shuffled_slope_mean: float
    shuffled_slope_sd: float


def _side_means(payoff: np.ndarray, direction: np.ndarray) -> np.ndarray:
    """mu_sym for each row of (draws x sessions) arrays; NaN where a side has no trade."""
    long, short = direction > 0, direction < 0
    n_long, n_short = long.sum(axis=1), short.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        mean_long = np.where(long, payoff, 0.0).sum(axis=1) / n_long
        mean_short = np.where(short, payoff, 0.0).sum(axis=1) / n_short
    return 0.5 * (mean_long + mean_short)


def mu_sym(payoff: np.ndarray, direction: np.ndarray) -> float:
    """The average of the long-side mean and the short-side mean. `direction` is +1, -1, or 0 for no trade."""
    payoff, direction = _clean(payoff, direction)
    value = float(_side_means(payoff[None, :], direction[None, :])[0])
    if np.isnan(value):
        raise ValueError("mu_sym needs at least one long and one short trade")
    return value


def _clean(payoff: np.ndarray, direction: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    payoff, direction = np.asarray(payoff, dtype=float), np.asarray(direction)
    if payoff.ndim != 1 or payoff.shape != direction.shape:
        raise ValueError("payoff and direction must be one-dimensional and of equal length")
    if not np.isin(direction, (-1, 0, 1)).all():
        raise ValueError("direction must be +1, -1, or 0 for a session without a trade")
    traded = direction != 0
    if np.isnan(payoff[traded]).any():
        raise ValueError("a trade has no payoff")
    return np.where(traded, payoff, 0.0), direction.astype(np.int8)


def randomise_sides(
    payoffs: Sequence[np.ndarray],
    directions: Sequence[np.ndarray],
    weights: Sequence[float] = (1.0,),
    *,
    n_draws: int = 10_000,
    seed: int,
    chunk: int = 500,
) -> Randomisation:
    """Draw every session's side by a fair coin and recompute sum of weights[k] * mu_sym(series k).

    One series with weight 1 is the sign randomisation. Two series aligned by session with
    weights (1, -1) is the time-shifted comparison: one coin per session turns both.
    """
    if not (len(payoffs) == len(directions) == len(weights) >= 1):
        raise ValueError("need one payoff array, one direction array and one weight per series")
    if n_draws < 1:
        raise ValueError("need at least one draw")
    series = [_clean(p, d) for p, d in zip(payoffs, directions, strict=True)]
    n = len(series[0][0])
    if any(len(p) != n for p, _ in series):
        raise ValueError("the series must be aligned: one entry per session in each")

    def statistic(flip: np.ndarray) -> np.ndarray:
        total = np.zeros(flip.shape[0])
        for (payoff, direction), weight in zip(series, weights, strict=True):
            total += weight * _side_means(flip * payoff, flip * direction)
        return total

    observed = float(statistic(np.ones((1, n), dtype=np.int8))[0])
    if np.isnan(observed):
        raise ValueError("every series needs at least one long and one short trade")
    rng = np.random.default_rng(seed)
    draws = []
    for start in range(0, n_draws, chunk):
        flip = rng.integers(0, 2, size=(min(chunk, n_draws - start), n), dtype=np.int8) * 2 - 1
        draws.append(statistic(flip))
    values = np.concatenate(draws)
    valid = values[~np.isnan(values)]
    if len(valid) == 0:
        raise ValueError("no draw left both sides with a trade")
    return Randomisation(
        observed=observed,
        p_value=float((1 + (valid >= observed).sum()) / (1 + len(valid))),
        n_draws=len(valid), n_invalid=len(values) - len(valid),
        draw_mean=float(valid.mean()), draw_sd=float(valid.std(ddof=1)) if len(valid) > 1 else 0.0,
        draw_q95=float(np.quantile(valid, 0.95)),
    )


def _slope_and_t(xc: np.ndarray, yc: np.ndarray, sxx: float) -> tuple[np.ndarray, np.ndarray]:
    """Slope of y on x and its heteroskedasticity-robust t (HC3), for each row of centred x (rows x n).

    HC3 divides each residual by one minus its leverage, 1/n + x^2 / sum(x^2). With the plain form
    (HC0) a few wild days pull the standard error down and the t is too large too often.
    """
    slope = xc @ yc / sxx
    resid = (yc[None, :] - slope[:, None] * xc) / (1.0 - 1.0 / xc.shape[1] - xc**2 / sxx)
    se = np.sqrt((xc**2 * resid**2).sum(axis=1)) / sxx
    return slope, slope / se


def shuffled_predictor(
    y: np.ndarray, x: np.ndarray, groups: np.ndarray, *, n_draws: int = 10_000, seed: int, chunk: int = 500
) -> ShuffledPredictor:
    """Permute x within each group (the study: within each year) and compare the slope's robust t."""
    y, x, groups = np.asarray(y, dtype=float), np.asarray(x, dtype=float), np.asarray(groups)
    if y.ndim != 1 or y.shape != x.shape or y.shape != groups.shape:
        raise ValueError("y, x and groups must be one-dimensional and of equal length")
    if not (np.isfinite(y).all() and np.isfinite(x).all()):
        raise ValueError("inputs contain NaN or infinity")
    if len(y) < 4 or n_draws < 1:
        raise ValueError("need at least four observations and one draw")
    xc, yc = x - x.mean(), y - y.mean()
    sxx = float(xc @ xc)
    if sxx == 0 or float(yc @ yc) == 0:
        raise ValueError("x and y must vary")
    slope, t = _slope_and_t(xc[None, :], yc, sxx)
    members = [np.flatnonzero(groups == g) for g in np.unique(groups)]
    rng = np.random.default_rng(seed)
    slopes, ts = [], []
    for start in range(0, n_draws, chunk):
        rows = min(chunk, n_draws - start)
        shuffled = np.empty((rows, len(x)))
        for index in members:
            shuffled[:, index] = rng.permuted(np.broadcast_to(xc[index], (rows, len(index))), axis=1)
        s, tt = _slope_and_t(shuffled, yc, sxx)
        slopes.append(s)
        ts.append(tt)
    slopes, ts = np.concatenate(slopes), np.concatenate(ts)
    return ShuffledPredictor(
        slope=float(slope[0]), t=float(t[0]),
        p_value=float((1 + (ts >= t[0]).sum()) / (1 + n_draws)),
        p_value_raw_slope=float((1 + (slopes >= slope[0]).sum()) / (1 + n_draws)),
        n_draws=n_draws,
        shuffled_slope_mean=float(slopes.mean()), shuffled_slope_sd=float(slopes.std(ddof=1)) if n_draws > 1 else 0.0,
    )
