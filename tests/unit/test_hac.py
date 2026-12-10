import numpy as np
import pytest
import statsmodels.api as sm
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from imom.stats import hac_mean, newey_west_lag, normal_sf, ols_hac


def ar1_heteroskedastic(rng, n, phi=0.4):
    """Errors with both autocorrelation and changing variance: the case HAC exists for."""
    shocks = rng.standard_normal(n) * (1.0 + 0.8 * np.sin(np.arange(n) / 25.0) ** 2)
    out = np.empty(n)
    out[0] = shocks[0]
    for t in range(1, n):
        out[t] = phi * out[t - 1] + shocks[t]
    return out


def test_rule_of_thumb_lag():
    assert newey_west_lag(100) == 4
    assert newey_west_lag(1000) == 6
    assert newey_west_lag(2790) == 8
    with pytest.raises(ValueError):
        newey_west_lag(1)


@pytest.mark.parametrize("lag", [0, 1, 5, 12])
def test_ols_matches_statsmodels(lag):
    rng = np.random.default_rng(7)
    n = 600
    X = np.column_stack([np.ones(n), rng.standard_normal(n), ar1_heteroskedastic(rng, n, 0.6)])
    y = X @ np.array([0.1, 0.5, -0.3]) + ar1_heteroskedastic(rng, n)
    ours = ols_hac(y, X, lag=lag)
    ref = sm.OLS(y, X).fit(cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": False})
    np.testing.assert_allclose(ours.params, ref.params, rtol=1e-8, atol=0)
    np.testing.assert_allclose(ours.se, ref.bse, rtol=1e-8, atol=0)
    np.testing.assert_allclose(ours.t, ref.tvalues, rtol=1e-8, atol=0)


@pytest.mark.parametrize("lag", [0, 3, 8])
def test_mean_matches_statsmodels(lag):
    rng = np.random.default_rng(11)
    x = 0.05 + ar1_heteroskedastic(rng, 2790, 0.2)
    ours = hac_mean(x, lag=lag)
    ref = sm.OLS(x, np.ones_like(x)).fit(cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": False})
    assert ours.mean == pytest.approx(ref.params[0], rel=1e-8)
    assert ours.se == pytest.approx(ref.bse[0], rel=1e-8)
    assert ours.t == pytest.approx(ref.tvalues[0], rel=1e-8)


def test_default_lag_is_the_rule_of_thumb():
    x = np.random.default_rng(3).standard_normal(1000)
    assert hac_mean(x).lag == 6
    assert hac_mean(x).se == hac_mean(x, lag=6).se


def test_lag_zero_on_white_noise_is_close_to_the_textbook_error():
    x = np.random.default_rng(5).standard_normal(5000)
    assert hac_mean(x, lag=0).se == pytest.approx(x.std(ddof=0) / np.sqrt(x.size), rel=1e-12)


def test_positive_autocorrelation_widens_the_error():
    rng = np.random.default_rng(13)
    x = ar1_heteroskedastic(rng, 4000, 0.5)
    assert hac_mean(x, lag=10).se > 1.3 * hac_mean(x, lag=0).se


def test_one_sided_p_value():
    assert normal_sf(0.0) == pytest.approx(0.5)
    assert normal_sf(1.6448536269514722) == pytest.approx(0.05, rel=1e-9)
    assert normal_sf(-1.6448536269514722) == pytest.approx(0.95, rel=1e-9)
    res = hac_mean(np.random.default_rng(1).standard_normal(500) + 0.2)
    assert res.p_one_sided == pytest.approx(normal_sf(res.t))


def test_bad_inputs_are_refused():
    x = np.random.default_rng(2).standard_normal(50)
    with pytest.raises(ValueError):
        hac_mean(np.append(x, np.nan))
    with pytest.raises(ValueError):
        hac_mean(np.ones(50))  # constant series: zero variance
    with pytest.raises(ValueError):
        hac_mean(x.reshape(10, 5))
    with pytest.raises(ValueError):
        hac_mean(x, lag=50)
    with pytest.raises(ValueError):
        ols_hac(x[:2], np.ones((2, 2)))


series = st.lists(st.floats(min_value=-100, max_value=100, allow_nan=False), min_size=30, max_size=120)


@settings(max_examples=60, deadline=None)
@given(xs=series, scale=st.floats(min_value=0.01, max_value=100), shift=st.floats(min_value=-50, max_value=50))
def test_scale_and_shift_behaviour(xs, scale, shift):
    """Rescaling the units must not change t; adding a constant must not change the error."""
    x = np.array(xs)
    assume(x.std() > 1e-3)
    try:
        base = hac_mean(x, lag=4)
    except ValueError:  # degenerate long-run variance, e.g. a perfectly alternating series
        assume(False)
    scaled = hac_mean(scale * x, lag=4)
    shifted = hac_mean(x + shift, lag=4)
    assert scaled.se == pytest.approx(scale * base.se, rel=1e-6)
    assert scaled.t == pytest.approx(base.t, rel=1e-6, abs=1e-9)
    assert shifted.se == pytest.approx(base.se, rel=1e-5)
    assert shifted.mean == pytest.approx(base.mean + shift, rel=1e-9, abs=1e-9)
