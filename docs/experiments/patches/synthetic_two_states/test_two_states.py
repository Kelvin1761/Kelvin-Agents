from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cpu_control as control


def test_equal_six_and_two_item_limits():
    assert np.allclose(control.joint([[.5, .5], [.98, .02]]), 1.)
    assert np.allclose(control.joint([[1/6]*6]), 1/15)


def test_invariant_marginals_with_changed_first_pair():
    p = np.array([[.32, .28, .22, .18]])
    u = np.array([[.43, .17, .29, .11]])
    v = 2*p-u
    observed = (control.joint(u)+control.joint(v))/2
    assert np.allclose((u+v)/2, p) and np.isclose(observed.sum(), 1)
    assert observed[0, 0] < .92 * control.joint(p)[0, 0]


@pytest.mark.parametrize('n', [6, 10, 14])
def test_moments_partition_pairs_and_respond_to_scenarios(n):
    size = 1025
    values = control.verify(n, size, control.calculate(n, size=size))
    assert values[3, 0, 4] > 0 and values[0, 0, 4] == 0
    values[2, 1, 3] += 1
    with pytest.raises(AssertionError):
        control.verify(n, size, values)
