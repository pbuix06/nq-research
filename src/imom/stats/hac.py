"""Newey-West (HAC) standard errors for a mean and for OLS coefficients.

Session payoffs are heteroskedastic (volatility clusters) and can be mildly
autocorrelated, so the textbook standard error s/sqrt(n) is not safe. The
Newey-West estimator replaces the variance with a long-run variance:

    S = G_0 + sum_{j=1..L} w_j (G_j + G_j'),   w_j = 1 - j/(L+1)   (Bartlett)
    G_j = sum_t (x_t e_t)(x_{t-j} e_{t-j})'
    cov(beta) = (X'X)^-1 S (X'X)^-1

No small-sample correction is applied; that matches statsmodels' default and is
what the tests pin against.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


def newey_west_lag(n: int) -> int:
    """Rule-of-thumb truncation lag, floor(4 * (n/100)^(2/9))."""
    if n < 2:
        raise ValueError("need at least 2 observations")
    return int(math.floor(4.0 * (n / 100.0) ** (2.0 / 9.0)))


def normal_sf(z: float) -> float:
    """P(Z > z) for a standard normal: the one-sided p-value of a z statistic."""
    return 0.5 * math.erfc(z / math.sqrt(2.0))


@dataclass(frozen=True)
class OlsHac:
    params: np.ndarray
    se: np.ndarray
    t: np.ndarray
    cov: np.ndarray
    resid: np.ndarray
    n: int
    lag: int


@dataclass(frozen=True)
class MeanHac:
    mean: float
    se: float
    t: float
    n: int
    lag: int

    @property
    def p_one_sided(self) -> float:
        """p-value for H1: mean > 0, using the normal approximation."""
        return normal_sf(self.t)


def ols_hac(y: np.ndarray, X: np.ndarray, lag: int | None = None) -> OlsHac:
    """OLS of y on X (include your own constant column) with Newey-West errors."""
    y = np.asarray(y, dtype=float)
    X = np.asarray(X, dtype=float)
    if X.ndim == 1:
        X = X[:, None]
    if y.ndim != 1 or X.ndim != 2 or X.shape[0] != y.shape[0]:
        raise ValueError("y must be 1-D and X must have one row per observation")
    n, k = X.shape
    if n <= k:
        raise ValueError("need more observations than regressors")
    if not (np.isfinite(y).all() and np.isfinite(X).all()):
        raise ValueError("inputs contain NaN or infinity; drop or explain them before inference")
    if lag is None:
        lag = newey_west_lag(n)
    if not 0 <= lag < n:
        raise ValueError("lag must satisfy 0 <= lag < n")

    xtx_inv = np.linalg.inv(X.T @ X)
    params = xtx_inv @ (X.T @ y)
    resid = y - X @ params
    scores = X * resid[:, None]  # row t is x_t * e_t
    S = scores.T @ scores
    for j in range(1, lag + 1):
        weight = 1.0 - j / (lag + 1.0)
        G = scores[j:].T @ scores[:-j]
        S += weight * (G + G.T)
    cov = xtx_inv @ S @ xtx_inv
    variances = np.diag(cov)
    if not (variances > 0).all():
        raise ValueError("degenerate long-run variance (constant or perfectly alternating series)")
    se = np.sqrt(variances)
    return OlsHac(params=params, se=se, t=params / se, cov=cov, resid=resid, n=n, lag=lag)


def hac_mean(x: np.ndarray, lag: int | None = None) -> MeanHac:
    """Mean of x with a Newey-West standard error (a regression on a constant)."""
    x = np.asarray(x, dtype=float)
    if x.ndim != 1:
        raise ValueError("x must be 1-D")
    fit = ols_hac(x, np.ones((x.shape[0], 1)), lag=lag)
    return MeanHac(mean=float(fit.params[0]), se=float(fit.se[0]), t=float(fit.t[0]), n=fit.n, lag=fit.lag)
