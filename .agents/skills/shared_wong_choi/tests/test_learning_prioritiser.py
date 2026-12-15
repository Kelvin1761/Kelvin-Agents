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
        return {'power': .2, 'n_races': 1, 'n_subgroup_runners': 1, 'lord': {}}, {}
    monkeypatch.setattr(p.dev_judge, '_judge_fixed', judge)
    monkeypatch.setattr(p.dev_paired, 'validate_selection', lambda row: None)
    got = p.preflight(row(1), [race])
    assert got['power_at_dev'] == .2 and got['n_subgroup_runners'] == 1
    assert p.dev_judge.walk_forward_probabilities is sentinel


def test_absent_field_is_not_zero_power():
    race = {'rows': [{'_draw_group': 'inner'}]}
    result = p.preflight(row(1), [race])
    assert result['power_at_dev'] == 'needs_data'
    assert result['missing_fields'] == ['speed_score']


def test_no_pack_factory_produces_diverse_needs_data(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    import hypothesis_factory as factory
    monkeypatch.setattr(factory.specificity, 'load_dev_misses', lambda *a, **k: [])
    for domain in ('au', 'nba', 'tennis'):
        result = factory.build_queue(tmp_path, domain, {'items': []}, as_of=datetime.now(timezone.utc), limit=30)
        rows = result['created']
        assert rows and all(r['data_reason'] == 'no_dev_pack' for r in rows)
        assert {len(r['condition']) for r in rows} == {0, 1, 2}
        from collections import Counter
        assert max(Counter(tuple(sorted(r['condition'])) for r in rows).values()) <= len(rows) * .3
        ranked, _ = p.prioritise(rows, {})
        assert all(r['power_preflight']['reason'] == 'no_dev_pack' for r in ranked)
        assert p.scorecard(ranked)['sources']['template']['needs_data'] == len(rows)


def test_zero_condition_template_and_preflight(monkeypatch):
    import hypothesis_factory as factory
    fitted = [{'rows': [{'speed_score': 55, '_draw_group': 'inner', 'distance': 1200}]}]
    monkeypatch.setattr(factory.specificity, 'catalogue', lambda domain: {
        'fields': [{'name': 'speed_score', 'pit_safe': True}],
        'conditions': [{'name': '_draw_group', 'pit_safe': True}, {'name': 'distance', 'pit_safe': True}]})
    drafts = factory.covered_templates('hkjc', fitted, {'speed_score': 1, '_draw_group': 1, 'distance': 1}, 20)
    assert {len(d['condition']) for d in drafts} == {0, 1, 2}


def test_research_colab_helper_is_not_scripts_namesake():
    assert Path(p.dev_paired.colab_job.__file__).resolve() == Path(p.dev_paired.__file__).with_name('colab_job.py').resolve()
    assert callable(p.dev_paired.colab_job.resolution_iterations)


def test_score_preflight_counts_missing_races_and_power_threshold():
    import dev_judge
    proposal = {'domain': 'au', 'field': 'ability', 'condition': {}, 'comparator': {'op': 'gt', 'value': '同場賽前中位數'}, 'direction': 'model_under'}
    good = {'date': '2024-01-01', 'rows': [{'ability': 1, 'win_probability': .5}, {'ability': 2, 'win_probability': .5}]}
    missing = {'date': '2024-01-02', 'rows': [{'win_probability': .5}, {'ability': 2, 'win_probability': .5}]}
    result = p.preflight(proposal, [good, missing], rule=dev_judge.SCORE_RULE)
    assert result['excluded']['missing_fields'] == 1
    card = p.scorecard([{'domain': 'au', 'source': 'x', 'power_preflight': {'status': 'estimated', 'power_at_dev': .582, 'missing_fields': []}}])
    assert card['sources']['x'].get('estimated_underpowered', 0) == 0


def test_load_fitted_rejects_incomplete_dates(tmp_path):
    import json
    import pytest
    dates = tmp_path / 'dates.json'
    dates.write_text(json.dumps(['2024-01-01', '2024-01-02']))
    (tmp_path / 'au.p2g.dev.json').write_text(json.dumps({'domain': 'au', 'records': [{'date': '2024-01-01'}]}))
    with pytest.raises(ValueError, match='dates mismatch'):
        p.load_fitted(tmp_path, dates, tmp_path)
