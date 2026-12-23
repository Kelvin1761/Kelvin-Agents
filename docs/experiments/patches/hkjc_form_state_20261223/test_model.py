import math
import numpy as np
import model


def row(date, race, ids, pos, raw=None):
    return {'date': date, 'meeting': date + '_ST', 'race': race, 'picks': list(range(1, len(ids) + 1)),
            'horses': [{'n': j + 1, 'id': i, 'pos': p, 'raw': (raw or [60.] * len(ids))[j]} for j, (i, p) in enumerate(zip(ids, pos))]}


A = [row('2020-10-01', 1, 'ABCD', [1, 2, 3, 4]), row('2020-10-01', 2, 'AEFG', [4, 1, 2, 3]),
     row('2020-10-20', 1, 'ABCE', [1, 2, None, 3]), row('2020-11-20', 1, 'ABCD', [2, 1, 3, 4])]
PAR = (0.001, 0.8, 0.3, 0.0, 90.0)


def test_same_day_races_do_not_see_each_other():
    st, _, _ = model.track(*model.compact(A), PAR)
    assert st[1][0][0] == 0 and not st[1][2].any()


def test_first_step_matches_hand_calculation():
    st, _, _ = model.track(*model.compact(A[:1] + A[2:]), PAR)
    z = model.ND.inv_cdf(1 - 0.5 / 4)
    assert math.isclose(st[1][0][0], 0.3 / 1.1 * z, rel_tol=1e-12)
    assert math.isclose(st[1][1][0], 0.3 - 0.09 / 1.1 + 0.001 * 19, rel_tol=1e-12)


def test_future_rows_never_change_the_past():
    full, _, _ = model.track(*model.compact(A), (0.001, 0.8, 0.3, 1e-6, 90.0))
    cut, _, _ = model.track(*model.compact(A[:3]), (0.001, 0.8, 0.3, 1e-6, 90.0))
    for i in cut:
        assert all((a == b).all() for a, b in zip(full[i], cut[i]))


def test_nonfinisher_is_not_an_observation():
    st, _, _ = model.track(*model.compact(A), PAR)
    assert st[3][0][2] == model.track(*model.compact(A[:2] + A[3:]), PAR)[0][2][0][2]


def test_debut_is_neutral():
    st, _, _ = model.track(*model.compact(A), PAR)
    assert (model.feature(st[0]) == 0).all()
    x = model.feature((np.array([.5, .1, 0.]), None, np.array([True, True, False])))
    assert x[2] == 0 and math.isclose(x[0], .2)


def test_beating_stronger_rivals_earns_more():
    st, _, _ = model.track(*model.compact(A + [row('2020-12-01', 1, 'XY', [1, 2])]), PAR)
    hist = [row('2020-10-01', 1, 'SABC', [1, 2, 3, 4]), row('2020-10-01', 2, 'WDEF', [4, 1, 2, 3]),
            row('2020-10-10', 1, 'XS', [1, 2]), row('2020-10-10', 2, 'YW', [1, 2]), row('2020-10-20', 1, 'XY', [1, 2])]
    m = model.track(*model.compact(hist), PAR)[0][4][0]
    assert m[0] > m[1]
