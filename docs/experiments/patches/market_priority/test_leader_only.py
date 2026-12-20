"""Independent synthetic active-set oracle; no source or results data."""
import itertools
import math
import numpy as np
import pytest
from leader_only import metrics, project


def oracle(model, market):
    model, market = np.array(model), np.array(market)
    blend = .6 * model + .4 * market
    leader = int(np.argmax(model))
    rest = [i for i in range(len(model)) if i != leader]
    candidates = []
    for size in range(len(rest) + 1):
        for subset in itertools.combinations(rest, size):
            group = [leader, *subset]
            x = blend.copy()
            x[group] = blend[group].mean()
            if all(x[leader] >= x[i] - 1e-14 for i in rest):
                candidates.append((np.sum((x - blend) ** 2), x))
    return min(candidates, key=lambda a: a[0])[1]


@pytest.mark.parametrize('m,p', [
    ([.4, .3, .2, .1], [.1, .2, .3, .4]),
    ([.31, .30, .25, .14], [.05, .50, .4, .05]),
    ([.7, .1, .1, .1], [.1, .3, .3, .3]),
    ([.35, .25, .22, .18], [.1, .7, .1, .1]),
])
def test_projection_matches_exhaustive_independent_l2_oracle(m, p):
    result = project(m, p)
    assert result == pytest.approx(oracle(m, p), abs=1e-14)
    assert result.sum() == pytest.approx(1)
    assert result[np.argmax(m)] == max(result)
    permutation = [3, 1, 0, 2]
    reordered = project(np.array(m)[permutation], np.array(p)[permutation])
    assert reordered == pytest.approx(result[permutation])


def test_metrics_are_python_floats_and_match_hand_computed_harville():
    m, p = [.4, .3, .2, .1], [.1, .2, .3, .4]
    result = metrics(m, p, 0, 1)
    assert set(result) == {'leader', 'model', 'blend', 'ranked', 'power', 'tied', 'changed'}
    q = m[0]*m[1]/(1-m[0]) + m[1]*m[0]/(1-m[1])
    top2 = m[0] + sum(m[i]*m[0]/(1-m[i]) for i in range(1,4))
    assert result['model'] == pytest.approx((-math.log(m[0]), -math.log(q), (top2-1)**2))
    assert all(type(v) is float for name in ('leader','model','blend','ranked','power') for v in result[name])
    assert type(result['tied']) is bool and type(result['changed']) is bool
    assert result['changed'] is False


def test_strict_overtake_and_projection_tie():
    result = metrics([.31,.30,.25,.14], [.05,.50,.40,.05], 1, 2)
    assert result['changed'] is True and result['tied'] is True


@pytest.mark.parametrize('m,p,first,second', [
    ([.5,.5], [.5,.5], 0, 1), ([.6,.4], [.7,.2], 0, 1),
    ([.6,float('nan')], [.5,.5], 0, 1), ([.6,.4], [.5,.5], True, 1),
    ([.6,.4], [.5,.5], 0.0, 1), ([.6,.4], [.5,.5], 0, 0),
    ([.6,.4], [.5,.5], -1, 1), ([.6,.4], [.5,.5], 0, 2),
    ([True,False], [.5,.5], 0, 1),
])
def test_invalid_input_is_rejected(m,p,first,second):
    with pytest.raises(ValueError):
        metrics(m,p,first,second)
