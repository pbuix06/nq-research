"""Holm's step-down correction for a small family of hypotheses.

Sort the m p-values. The smallest must clear alpha/m, the next alpha/(m-1), and
so on; the first one that fails stops the procedure and everything after it is
not rejected. Equivalent form used here: adjusted p-values, compared with alpha.
Holm controls the family-wise error rate under any dependence between the tests.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class HolmResult:
    reject: np.ndarray  # bool, in the order the p-values were given
    adjusted: np.ndarray  # Holm-adjusted p-values, same order


def holm(pvalues: np.ndarray | list[float], alpha: float = 0.05) -> HolmResult:
    p = np.asarray(pvalues, dtype=float)
    if p.ndim != 1 or p.size == 0:
        raise ValueError("pvalues must be a non-empty 1-D sequence")
    if not ((p >= 0.0) & (p <= 1.0)).all():  # also rejects NaN
        raise ValueError("p-values must lie in [0, 1]")
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be between 0 and 1")
    m = p.size
    order = np.argsort(p, kind="stable")
    stepped = (m - np.arange(m)) * p[order]
    adjusted_sorted = np.minimum(1.0, np.maximum.accumulate(stepped))
    adjusted = np.empty(m)
    adjusted[order] = adjusted_sorted
    return HolmResult(reject=adjusted <= alpha, adjusted=adjusted)
