import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_prioritiser as p


def row(i, domain='au', field='speed_score', condition=None):
    return {'id': str(i), 'domain': domain, 'field': field, 'condition': condition or {'_draw_group': 'inner'},
            'comparator': {'op': 'gt', 'value': 50}, 'direction': 'model_under', 'state': 'pending_review'}


def test_missing_pack_and_diversity_are_explicit():
    result, dist = p.prioritise([row(i, 'nba') for i in range(10)], {})
    assert all(r['power_at_dev'] == 'needs_data' and r['state'] == 'pending_review' for r in result)
    assert sum(r['diversity_excess'] for r in result) == 7
    assert dist['nba']['condition_keys'][0]['fraction'] == 1
    assert p.scorecard(result)['domains']['nba']['gaps'][0]['field'] == 'dev_pack:nba'


def test_preflight_calls_p2_with_temporary_state_and_restores(monkeypatch):
    race = {'date': '2024-01-01', 'rows': [{'speed_score': 55, '_draw_group': 'inner'}]}
    sentinel = p.dev_judge.walk_forward_probabilities
    def judge(records, proposal, **kw):
        assert kw['state'] == p.lord.initial_state()
        assert p.dev_judge.walk_forward_probabilities(records) == [race]
        return {'power': .2, 'n_races': 1, 'n_subgroup_runners': 1}, {}
    monkeypatch.setattr(p.dev_judge, 'judge', judge)
    monkeypatch.setattr(p.dev_paired, 'validate_selection', lambda row: None)
    got = p.preflight(row(1), [race])
    assert got['power_at_dev'] == .2 and got['n_subgroup_runners'] == 1
    assert p.dev_judge.walk_forward_probabilities is sentinel


def test_absent_field_is_not_zero_power():
    race = {'rows': [{'_draw_group': 'inner'}]}
    result = p.preflight(row(1), [race])
    assert result['power_at_dev'] == 'needs_data'
    assert result['missing_fields'] == ['speed_score']
