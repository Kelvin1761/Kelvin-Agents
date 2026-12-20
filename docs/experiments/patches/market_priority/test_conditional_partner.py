from pathlib import Path
import sys

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / '.agents/skills/shared_racing/scripts'))
from model_priority_audit import distributions, evaluate
from conditional_partner import metrics


def test_conditional_matches_existing_joint_and_hit():
    m = np.array([.4, .3, .2, .1])
    p = np.array([.2, .15, .4, .25])
    for first, second in ((0, 2), (2, 0)):
        got = metrics(m, p, first, second)
        existing = evaluate(m, p, first, second)
        assert got['leader_hit'] and got['leader_result'] == ('first' if first == 0 else 'second')
        assert not got['market_leader_same']
        for method, old in [('model', 'model'), ('market', 'power'), ('partner', 'partner')]:
            matrix = distributions(m, p)[old][1]
            q = matrix + matrix.T
            assert got['methods'][method]['conditional_nll'] == pytest.approx(-np.log(q[0, 2] / q[0].sum()))
            assert got['methods'][method]['hit1'] == existing[old][2]
            assert got['methods'][method]['hit1'] <= got['methods'][method]['hit2'] <= got['methods'][method]['hit3']


def test_miss_and_model_order_ties_and_small_fields():
    miss = metrics([.5, .3, .2], [.3, .4, .3], 1, 2)
    assert miss['leader_result'] == 'miss' and not miss['leader_hit']
    assert all(all(x is None for x in row.values()) for row in miss['methods'].values())
    tie = metrics([.5, .3, .2], [.4, .4, .2], 0, 1)
    assert tie['market_leader_same']
    small = metrics([.7, .3], [.3, .7], 0, 1)
    assert all(row['hit1'] == row['hit2'] == row['hit3'] == 1 for row in small['methods'].values())


@pytest.mark.parametrize('m,p,first,second', [
    ([.5, .5], [.5, .5], 0, 1), ([.6, .4], [.5, .5], True, 1),
    ([.6, .4], [.5, .5], 0., 1), ([.6, .4], [.5, .5], 0, 0),
    ([.6, .4], [.5, .5], 0, 2), ([.6, .4], [.2, .2], 0, 1),
    ([.6, .4], [.2, .3, .5], 0, 1)])
def test_invalid(m, p, first, second):
    with pytest.raises(ValueError):
        metrics(m, p, first, second)


def test_aggregate_denominator_and_subgroups():
    m, p = [.4, .3, .2, .1], [.2, .1, .3, .4]
    rows = [metrics(m, p, a, b) for a, b in [(0, 1), (2, 0), (1, 2), (0, 3)]]
    hit = [r for r in rows if r['leader_hit']]
    assert len(hit) == 3 and sum(r['leader_result'] == 'first' for r in hit) == 2
    assert sum(r['leader_result'] == 'second' for r in hit) == 1
    for arm in ('model', 'market', 'partner'):
        all_loss = sum(r['methods'][arm]['conditional_nll'] for r in hit)
        parts = sum(r['methods'][arm]['conditional_nll'] for r in hit if r['leader_result'] == 'first')
        parts += sum(r['methods'][arm]['conditional_nll'] for r in hit if r['leader_result'] == 'second')
        assert all_loss == pytest.approx(parts)
