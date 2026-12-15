import numpy as np
import pytest

from imom.stats import stationary_bootstrap_ci, stationary_bootstrap_indices


def all_indices(n, mean_block, n_resamples, seed, chunk=256):
    rng = np.random.default_rng(seed)
    return np.concatenate(list(stationary_bootstrap_indices(n, mean_block, n_resamples, rng, chunk=chunk)))


def test_shape_range_and_determinism():
    idx = all_indices(50, 5, 700, seed=1)
    assert idx.shape == (700, 50)
    assert idx.min() >= 0 and idx.max() <= 49
    np.testing.assert_array_equal(idx, all_indices(50, 5, 700, seed=1))
    assert not np.array_equal(idx, all_indices(50, 5, 700, seed=2))


def test_resamples_are_runs_of_consecutive_observations():
    n, mean_block = 2000, 10
    idx = all_indices(n, mean_block, 200, seed=3)
    step = (idx[:, 1:] - idx[:, :-1]) % n
    share_of_breaks = np.mean(step != 1)
    # A new run starts with probability 1/mean_block at every position.
    assert 0.095 < share_of_breaks < 0.105


def test_mean_block_of_one_is_ordinary_resampling():
    n = 2000
    idx = all_indices(n, 1, 100, seed=4)
    step = (idx[:, 1:] - idx[:, :-1]) % n
    assert np.mean(step != 1) > 0.99


def test_every_observation_is_equally_likely():
    n = 40
    idx = all_indices(n, 8, 5000, seed=5)
    share = np.bincount(idx.ravel(), minlength=n) / idx.size
    assert np.abs(share - 1.0 / n).max() < 0.002  # includes the wrap-around at the ends


def test_interval_is_reproducible_and_brackets_the_estimate():
    x = np.random.default_rng(6).standard_normal(300) + 0.1
    a = stationary_bootstrap_ci(x, seed=42, n_resamples=2000)
    b = stationary_bootstrap_ci(x, seed=42, n_resamples=2000)
    assert a == b
    assert a.lo < a.estimate < a.hi
    assert a.estimate == pytest.approx(x.mean())
    assert (a.seed, a.n_resamples, a.mean_block, a.level) == (42, 2000, 10.0, 0.95)
    assert stationary_bootstrap_ci(x, seed=43, n_resamples=2000) != a


def test_custom_statistic():
    x = np.random.default_rng(8).standard_normal(400)
    ci = stationary_bootstrap_ci(x, seed=1, n_resamples=1000, stat=lambda a: np.median(a, axis=-1))
    assert ci.estimate == pytest.approx(np.median(x))
    assert ci.lo < ci.estimate < ci.hi


def test_bad_arguments_are_refused():
    x = np.random.default_rng(9).standard_normal(100)
    with pytest.raises(ValueError):
        stationary_bootstrap_ci(x, seed=1, mean_block=0.5)
    with pytest.raises(ValueError):
        stationary_bootstrap_ci(x, seed=1, level=1.0)
    with pytest.raises(ValueError):
        stationary_bootstrap_ci(x.reshape(10, 10), seed=1)
    with pytest.raises(ValueError):
        stationary_bootstrap_ci(np.append(x, np.inf), seed=1)
    with pytest.raises(TypeError):
        stationary_bootstrap_ci(x)  # the seed is mandatory


# --- coverage simulations (slow) ---------------------------------------------------------


def coverage(generate, n=400, sims=600, n_resamples=800, mean_block=10):
    """Share of simulated zero-mean samples whose 95% interval contains zero."""
    rng = np.random.default_rng(20261210)
    hits = 0
    for s in range(sims):
        ci = stationary_bootstrap_ci(generate(rng, n), seed=s, mean_block=mean_block, n_resamples=n_resamples)
        hits += ci.lo <= 0.0 <= ci.hi
    return hits / sims


def heavy_tailed_iid(rng, n):
    return rng.standard_t(5, size=n)


def garch_11(rng, n, burn=200):
    """Zero mean, no autocorrelation in levels, strong volatility clustering (persistence 0.95)."""
    z = rng.standard_normal(n + burn)
    h = np.empty(n + burn)
    x = np.empty(n + burn)
    h[0] = 1.0
    for t in range(n + burn):
        if t:
            h[t] = 0.05 + 0.10 * x[t - 1] ** 2 + 0.85 * h[t - 1]
        x[t] = np.sqrt(h[t]) * z[t]
    return x[burn:]


@pytest.mark.slow
def test_coverage_on_independent_heavy_tailed_data():
    """Spec acceptance for D1: 93-97% coverage in simulation. Measured 0.942 on 2026-12-10."""
    assert 0.93 <= coverage(heavy_tailed_iid) <= 0.97


@pytest.mark.slow
@pytest.mark.xfail(
    strict=True,
    reason="Known shortfall: under volatility clustering at n=400 the percentile interval is too "
    "narrow (measured 0.917 on 2026-12-10; see DECISIONS.md D-007). strict=True makes this test "
    "fail loudly the day the interval method is improved, so the note gets updated.",
)
def test_coverage_under_volatility_clustering():
    assert 0.93 <= coverage(garch_11) <= 0.97
