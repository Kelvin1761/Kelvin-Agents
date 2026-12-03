from datetime import date
import pytest
import ablation_m3 as A


def test_drop_rule_respects_direction_and_uncertainty():
    assert A.drop_rule({'mean': -0.01, 'ci': [-0.02, 0.01]}) is True
    assert A.drop_rule({'mean': 0.01, 'ci': [-0.02, 0.02]}) is False
    assert A.drop_rule({'mean': -0.01, 'ci': [-0.03, -0.001]}) is True
    assert A.drop_rule({'mean': 0.0, 'ci': None}) is None


def test_paired_deltas_and_full_affected_population():
    rows = [dict(day=date(2026,1,i), y=1., m3=1., m2=0., reduced=2.) for i in (1,2,3)]
    out = A.compare(rows, 'reduced', 'm3')
    assert out['mean'] == pytest.approx(1.)
    assert out['ci'] == pytest.approx([1., 1.])
    assert A.compare(rows, 'reduced', 'm2')['mean'] == pytest.approx(0.)
    assert A.compare([], 'reduced', 'm2')['ci'] is None
