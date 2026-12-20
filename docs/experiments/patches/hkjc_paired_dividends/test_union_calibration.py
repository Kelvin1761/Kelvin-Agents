from itertools import permutations

import numpy as np
import pytest
import union_calibration as calibration


def fixture():
    uniform = {o: 1/24 for o in permutations(range(1, 5), 3)}
    return uniform, dict(QIN=[(1, 2), (1, 3), (2, 3)],
                         QPL=[(1, 2), (1, 3), (2, 3)],
                         TCE=[(1, 2, 3), (1, 3, 2), (2, 1, 3)])


def test_qp_overlap_all_three_wins_only_once():
    p, tickets = fixture()
    union, expected = calibration.probabilities(p, p, tickets)
    assert np.allclose(union, [[.5]*3, [1.]*3, [.125]*3])
    assert expected == pytest.approx([.5, 1.5, .125])
    assert calibration.multiplicity((1, 2, 3), tickets) == (1, 3, 1)
    assert calibration.multiplicity((3, 2, 1), tickets) == (1, 3, 0)


def test_banker_qp_legs_overlap_and_weights_depend_on_order():
    p, tickets = fixture()
    tickets['QPL'] = [(1, 2), (1, 3), (1, 4)]
    model = {k: float(k == (2, 3, 4)) for k in p}
    union, expected = calibration.probabilities(model, p, tickets)
    assert np.allclose(union, [[1, .5, .5], [0, .75, .75], [0, .125, .125]])
    assert expected.tolist() == [1., 0., 0.]


@pytest.mark.parametrize('error', ['unknown', 'duplicate', 'negative', 'partial'])
def test_reject_invalid_combinations(error):
    p, tickets = fixture()
    if error == 'unknown':
        tickets['QIN'][1] = (1, 99)
    if error == 'duplicate':
        tickets['QPL'][2] = tickets['QPL'][1]
    if error == 'negative':
        p[1, 2, 3] = -1
    if error == 'partial':
        p.pop((1, 2, 3))
    with pytest.raises(ValueError):
        calibration.probabilities(p, p, tickets)
