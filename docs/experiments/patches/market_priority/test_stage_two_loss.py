"""Synthetic checks only. Never imports or reads any actual development file."""
from itertools import permutations
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stage_two_loss import losses, simulate
from stage_two_replay import SHAPE, score
from temperature_daily import GRID, START

V = np.array([[.4, .3, .2, .1], [.6, .2, .1, .1]])


def test_all_exponent_pairs_form_a_distribution_with_exact_harville_diagonal():
    total = 0
    for i, j in permutations(range(V.shape[1]), 2):
        data = np.exp(-losses(V, i, j))
        v = V[:, None, :] ** GRID[:, None]
        v /= v.sum(axis=-1, keepdims=True)
        a, b = v[..., i], v[..., j]
        np.testing.assert_allclose(data[..., 0], a, atol=1e-13)
        np.testing.assert_allclose(data[..., 1], b/(1-a), atol=1e-13)
        q = data[..., 2:]
        total += q/2
        assert np.array_equal(q, np.exp(-losses(V, j, i)[..., 2:]))
        np.testing.assert_allclose(np.diagonal(q, axis1=1, axis2=2), a*b*(1/(1-a)+1/(1-b)))
        np.testing.assert_allclose(q, a[..., None]*(b/(1-a))[:, None, :]
                                   + b[..., None]*(a/(1-b))[:, None, :])
    np.testing.assert_allclose(total, np.ones_like(total), atol=1e-12, rtol=0.)


@pytest.mark.parametrize('basis,first,second', [
    (V, 0, 0), (V, -1, 2), (V, 0, True), (V, 1, 5), (V, 1.5, 1),
    (V[0], 0, 2), (V*2, 0, 1), (V*np.nan, 1, 2), (V[:, :3], 1, 2),
    (np.array([[.4, .3, .3, 0]]), 0, 2)])
def test_invalid_inputs(basis, first, second):
    with pytest.raises(ValueError):
        losses(basis, first, second)


def _counts():
    return [28]*85 + [42]


def test_late_data_and_embargo_cannot_change_selections():
    d = np.ones(SHAPE)
    stats = score(d, _counts())
    assert stats['test_days'] == 58 and stats['test_races'] == 2422-START*28
    d[-8:, :, 2, :2] = 0
    assert score(d, _counts()) == stats
    d[-9, :, 2, 1] = 0
    d[-9, :, 1:, 1] += 100
    d[-9, :, 0, 1] = 0
    updated = score(d, _counts())
    assert updated['win_grid'] == stats['win_grid']
    for histogram in updated['second_grid']:
        assert histogram[0] == 1 and histogram[8] == 57
    with pytest.raises(ValueError):
        score(d[:-1], _counts())
    d[-1, 1, 0, 0] = np.nan
    with pytest.raises(ValueError):
        score(d, _counts())


def test_precheck_is_deterministic_and_requires_full_coverage():
    assert simulate(_counts(), 4) == simulate(_counts(), 4)
    with pytest.raises(ValueError):
        simulate([True] * 86)
