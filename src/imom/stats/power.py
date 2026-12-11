"""Power and minimum detectable effect for the study's one-sided tests (task D2).

Everything here is the normal approximation: a statistic that is its true value plus
normal noise of known standard error, tested one-sided at level alpha.

    power  = Phi(effect / se - z_alpha)
    MDE    = (z_alpha + z_power) * se          the effect detected with that power

The standard errors the study needs:
    a mean                     sd * sqrt(design / n)
    mu_sym                     half the root of sd_long^2 / n_long + sd_short^2 / n_short
                               (the average of the long-side and the short-side mean)
    a correlation              through Fisher's z: atanh(r) has standard error
                               sqrt(design / (n - 3))

`design` is the factor by which dependence inflates the variance of the estimate: the
Newey-West variance over the plain one for a mean, or the loss from clustering for a
panel. 1 means independent observations.

`payoff_dispersion` measures what these need from data: the spread of a payoff series,
by side, and its `design`. It returns no mean and no test statistic.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from math import atanh, sqrt, tanh
from statistics import NormalDist

import numpy as np

_NORMAL = NormalDist()


def _check(alpha: float, power: float | None = None) -> None:
    if not 0 < alpha < 1:
        raise ValueError(f"alpha must lie between 0 and 1, got {alpha}")
    if power is not None and not 0 < power < 1:
        raise ValueError(f"power must lie between 0 and 1, got {power}")


def z_upper(alpha: float) -> float:
    """The point a standard normal exceeds with probability alpha."""
    _check(alpha)
    return _NORMAL.inv_cdf(1 - alpha)


def power_one_sided(effect: float, se: float, alpha: float = 0.05) -> float:
    """Chance that a one-sided test at level alpha rejects when the true effect is `effect`."""
    if se <= 0:
        raise ValueError("the standard error must be positive")
    return _NORMAL.cdf(effect / se - z_upper(alpha))


def mde_one_sided(se: float, alpha: float = 0.05, power: float = 0.80) -> float:
    """The smallest true effect a one-sided test at level alpha detects with that power."""
    _check(alpha, power)
    if se <= 0:
        raise ValueError("the standard error must be positive")
    return (z_upper(alpha) + _NORMAL.inv_cdf(power)) * se


def se_mean(sd: float, n: int, design: float = 1.0) -> float:
    if n < 1 or sd < 0 or design <= 0:
        raise ValueError("need n >= 1, sd >= 0 and design > 0")
    return sd * sqrt(design / n)


def se_mu_sym(sd_long: float, n_long: int, sd_short: float, n_short: int, design: float = 1.0) -> float:
    """Standard error of the average of the long-side mean and the short-side mean."""
    if n_long < 1 or n_short < 1 or design <= 0:
        raise ValueError("need at least one trade on each side and design > 0")
    return 0.5 * sqrt(design * (sd_long**2 / n_long + sd_short**2 / n_short))


def mde_correlation(n: int, alpha: float = 0.05, power: float = 0.80, design: float = 1.0) -> float:
    """The smallest correlation a one-sided test detects with that power (Fisher's z)."""
    _check(alpha, power)
    if n < 4 or design <= 0:
        raise ValueError("need n >= 4 and design > 0")
    return tanh((z_upper(alpha) + _NORMAL.inv_cdf(power)) * sqrt(design / (n - 3)))


def power_correlation(rho: float, n: int, alpha: float = 0.05, design: float = 1.0) -> float:
    if n < 4 or design <= 0 or not -1 < rho < 1:
        raise ValueError("need n >= 4, design > 0 and a correlation strictly between -1 and 1")
    return _NORMAL.cdf(atanh(rho) * sqrt((n - 3) / design) - z_upper(alpha))


def holm_levels(alpha: float, m: int) -> list[float]:
    """The levels Holm's procedure tests at, strictest first: alpha/m, alpha/(m-1), ..., alpha."""
    _check(alpha)
    if m < 1:
        raise ValueError("need at least one hypothesis")
    return [alpha / (m - k) for k in range(m)]


@dataclass(frozen=True)
class Dispersion:
    """The spread of a payoff series. No mean, no test statistic."""

    n: int
    sd: float
    n_long: int
    sd_long: float
    n_short: int
    sd_short: float
    design: dict[int, float]  # lag -> Newey-West variance of the mean over the plain variance


def design_factor(x: np.ndarray, lag: int) -> float:
    """Newey-West variance of the mean over the plain one: 1 + 2 * sum of Bartlett-weighted autocorrelations."""
    x = np.asarray(x, dtype=float)
    n = len(x)
    if lag < 0 or n <= lag + 1:
        raise ValueError("need a lag >= 0 and more observations than lag + 1")
    d = x - x.mean()
    gamma0 = float(d @ d) / n
    if gamma0 == 0:
        raise ValueError("the series does not vary")
    total = 1.0
    for k in range(1, lag + 1):
        total += 2 * (1 - k / (lag + 1)) * (float(d[k:] @ d[:-k]) / n) / gamma0
    return total


def payoff_dispersion(payoff: np.ndarray, is_long: np.ndarray, lags: Sequence[int]) -> Dispersion:
    """Spread of `payoff` (in time order) for all trades and by side; `is_long` marks the long trades."""
    payoff, is_long = np.asarray(payoff, dtype=float), np.asarray(is_long, dtype=bool)
    if payoff.shape != is_long.shape or payoff.ndim != 1:
        raise ValueError("payoff and is_long must be one-dimensional and of equal length")
    if np.isnan(payoff).any():
        raise ValueError("payoff holds missing values")
    longs, shorts = payoff[is_long], payoff[~is_long]
    if len(longs) < 2 or len(shorts) < 2:
        raise ValueError("need at least two trades on each side")
    return Dispersion(
        n=len(payoff), sd=float(payoff.std(ddof=1)),
        n_long=len(longs), sd_long=float(longs.std(ddof=1)),
        n_short=len(shorts), sd_short=float(shorts.std(ddof=1)),
        design={int(lag): design_factor(payoff, int(lag)) for lag in lags},
    )
