"""Stationary bootstrap (Politis & Romano, 1994) for confidence intervals.

Resampling single sessions would destroy any dependence between neighbouring
sessions. The stationary bootstrap resamples runs of consecutive sessions
instead: each run starts at a random session and continues for a random length
that is geometric with the chosen mean, wrapping around at the end of the sample.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass

import numpy as np


def stationary_bootstrap_indices(
    n: int,
    mean_block: float,
    n_resamples: int,
    rng: np.random.Generator,
    chunk: int = 256,
) -> Iterator[np.ndarray]:
    """Yield index arrays of shape (m, n), m <= chunk, until n_resamples rows are produced.

    Row r holds the positions of the original observations that make up resample r.
    """
    if n < 2:
        raise ValueError("need at least 2 observations")
    if mean_block < 1:
        raise ValueError("mean_block must be >= 1")
    if n_resamples < 1 or chunk < 1:
        raise ValueError("n_resamples and chunk must be positive")
    p_new = 1.0 / mean_block
    position = np.arange(n)
    produced = 0
    while produced < n_resamples:
        m = min(chunk, n_resamples - produced)
        starts_new_block = rng.random((m, n)) < p_new
        starts_new_block[:, 0] = True
        random_start = rng.integers(0, n, size=(m, n))
        # For each position, the position at which its block began.
        block_origin = np.maximum.accumulate(np.where(starts_new_block, position, 0), axis=1)
        first_index = np.take_along_axis(random_start, block_origin, axis=1)
        yield (first_index + (position - block_origin)) % n
        produced += m


@dataclass(frozen=True)
class BootstrapCI:
    estimate: float
    lo: float
    hi: float
    level: float
    n_resamples: int
    mean_block: float
    seed: int


def stationary_bootstrap_ci(
    x: np.ndarray,
    *,
    seed: int,
    stat: Callable[[np.ndarray], np.ndarray] | None = None,
    mean_block: float = 10.0,
    n_resamples: int = 10_000,
    level: float = 0.95,
) -> BootstrapCI:
    """Percentile confidence interval for a statistic of a 1-D series.

    `stat` must reduce along the last axis (it receives a 1-D array for the point
    estimate and a 2-D array, one resample per row, for the draws). Default: the mean.
    `seed` has no default on purpose: every reported interval records its seed.
    """
    x = np.asarray(x, dtype=float)
    if x.ndim != 1:
        raise ValueError("x must be 1-D; for several series resample jointly with stationary_bootstrap_indices")
    if not np.isfinite(x).all():
        raise ValueError("x contains NaN or infinity")
    if not 0.0 < level < 1.0:
        raise ValueError("level must be between 0 and 1")
    if stat is None:
        stat = lambda a: a.mean(axis=-1)  # noqa: E731
    rng = np.random.default_rng(seed)
    draws = np.concatenate(
        [np.atleast_1d(stat(x[idx])) for idx in stationary_bootstrap_indices(x.shape[0], mean_block, n_resamples, rng)]
    )
    tail = (1.0 - level) / 2.0
    lo, hi = np.quantile(draws, [tail, 1.0 - tail])
    return BootstrapCI(
        estimate=float(stat(x)),
        lo=float(lo),
        hi=float(hi),
        level=level,
        n_resamples=n_resamples,
        mean_block=float(mean_block),
        seed=seed,
    )
