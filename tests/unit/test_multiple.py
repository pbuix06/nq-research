import numpy as np
import pytest
from statsmodels.stats.multitest import multipletests

from imom.stats import holm


def test_thresholds_for_the_three_hypothesis_family():
    """The spec's family {H2b, H3, H1}: ordered p-values must clear 0.0167, 0.025, 0.05."""
    assert holm([0.049, 0.016, 0.024]).reject.tolist() == [True, True, True]
    # The smallest misses 0.05/3, so nothing is rejected, whatever the others are.
    assert holm([0.02, 0.02, 0.02]).reject.tolist() == [False, False, False]
    # First clears, second misses 0.025: the procedure stops there.
    assert holm([0.001, 0.03, 0.04]).reject.tolist() == [True, False, False]


def test_adjusted_p_values_by_hand():
    res = holm([0.01, 0.04, 0.03])
    np.testing.assert_allclose(res.adjusted, [0.03, 0.06, 0.06])
    assert res.reject.tolist() == [True, False, False]


def test_matches_statsmodels_on_random_families():
    rng = np.random.default_rng(17)
    for m in (1, 2, 3, 7, 25):
        for _ in range(40):
            p = rng.uniform(0, 0.2, size=m) ** rng.uniform(0.5, 3)
            ours = holm(p, alpha=0.05)
            ref_reject, ref_adjusted, _, _ = multipletests(p, alpha=0.05, method="holm")
            np.testing.assert_allclose(ours.adjusted, ref_adjusted, rtol=1e-12, atol=0)
            np.testing.assert_array_equal(ours.reject, ref_reject)


def test_order_of_inputs_is_preserved_and_ties_are_handled():
    res = holm([0.5, 0.001, 0.001])
    assert res.reject.tolist() == [False, True, True]
    np.testing.assert_allclose(res.adjusted, [0.5, 0.003, 0.003])


def test_bad_inputs_are_refused():
    for bad in ([], [0.1, np.nan], [1.2], [-0.1], [[0.1, 0.2]]):
        with pytest.raises(ValueError):
            holm(bad)
    with pytest.raises(ValueError):
        holm([0.1], alpha=0)
