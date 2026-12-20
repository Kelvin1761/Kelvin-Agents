"""Perturb synthetic future days, embargo and priors independently."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chronological_pairs import controls
from chronological_reference import selected, reference


def sample():
    return np.ones((86, 3, 21, 23), float), np.ones(86, dtype=int), np.asarray(controls())


def test_identical_grid_ties_use_original_and_zero_difference():
    data, n, w = sample()
    assert all(np.all(c == 8) for c in selected(data, w))
    assert np.all(reference(data, n, w) == 0.)


def test_intervention_moves_first_eligible_day_only_after_embargo():
    x, _, w = sample()
    x[27, :, 8, :] = 999.
    for choice in selected(x, w):
        assert (choice[0, :7] == 8).all()
    for choice in selected(x, w)[:5]:
        assert (choice[0, 7:] != 8).all()
    # Day 78 cannot be used even in the final training window.
    x.fill(1.)
    x[78] *= 9
    x[78, :, 8] *= 9
    assert all((choice == 8).all() for choice in selected(x, w))


def test_one_asymmetric_solution_separate_from_diagonal():
    data, n, w = sample()
    data[:, 0, 6, 2+12] = .25
    values = reference(data, n, w[:1])
    assert np.allclose(values, [[0., 0., 0., -.75, 0., 0., 0., 0.]])


def test_emphasis_changes_future_only():
    x, n, w = sample()
    x[28:, 1] *= 2
    x[28:, 2] *= 3
    x[85, 1] += 58
    assert np.allclose(reference(x, n, w[:1]), [[0., 0., 0., 0., 0., -2., -2., 0.]])
    w[0, 85] = 0
    assert np.allclose(reference(x, n, w[:1])[0, 5], -1.)


@pytest.mark.parametrize('which', ['count', 'no_future', 'negative', 'nan', 'fractional'])
def test_bad_inputs(which):
    x, n, w = sample()
    if which == 'count':
        n[0] = 0
    if which == 'no_future':
        w[:, 28:] = 0
    if which == 'negative':
        w[0, 5] = -1
    if which == 'nan':
        x[0, 1, 0, 0] = np.nan
    if which == 'fractional':
        w = w.astype(float)
    with pytest.raises(ValueError):
        reference(x, n, w)
