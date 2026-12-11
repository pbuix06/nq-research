"""Inference utilities. Each estimator is written out by hand and pinned to a reference in tests."""

from .bootstrap import BootstrapCI, stationary_bootstrap_ci, stationary_bootstrap_indices
from .hac import MeanHac, OlsHac, hac_mean, newey_west_lag, normal_sf, ols_hac
from .multiple import HolmResult, holm
from .power import (
    Dispersion,
    design_factor,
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

__all__ = [
    "BootstrapCI",
    "Dispersion",
    "HolmResult",
    "MeanHac",
    "OlsHac",
    "design_factor",
    "hac_mean",
    "holm",
    "holm_levels",
    "mde_correlation",
    "mde_one_sided",
    "newey_west_lag",
    "normal_sf",
    "ols_hac",
    "payoff_dispersion",
    "power_correlation",
    "power_one_sided",
    "se_mean",
    "se_mu_sym",
    "stationary_bootstrap_ci",
    "stationary_bootstrap_indices",
    "z_upper",
]
