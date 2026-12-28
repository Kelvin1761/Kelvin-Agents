import sys
import pytest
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
    assert Path(p.dev_paired.day_bootstrap.__file__).resolve() == Path(p.dev_paired.__file__).with_name('day_bootstrap.py').resolve()
    assert callable(p.dev_paired.day_bootstrap.resolution_iterations)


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


def test_round_robin_scans_skips_without_spending():
    rows = [{**row(i, d), 'priority_score': priority} for i, d, priority in
            [('a', 'au', 2), ('b', 'au', 1), ('c', 'hkjc', 3), ('d', 'nba', 1)]]
    state = p.lord.initial_state()
    visited = []
    def skip(candidate, current):
        visited.append(candidate['id'])
        return {'lord': {'status': 'underpowered', 'reason': 'power'}, 'p': None}, current
    result, after = p.judge_first_eligible(rows, state, skip)
    assert visited == ['a', 'c', 'd', 'b']
    assert result['status'] == 'blocked_no_eligible' and after == state
    assert p.lord.next_alpha(after) == p.lord.next_alpha(state)


def test_batch_scores_stay_frozen_after_judgment(monkeypatch):
    monkeypatch.setattr(p, 'preflight', lambda proposal, fitted, **kw: {
        'power_at_dev': (.9 if proposal['id'] == 'a' else .8) if kw['state']['tested'] == 0 else (.1 if proposal['id'] == 'a' else .9),
        'status': 'estimated', 'missing_fields': []})
    rows = [row('a'), row('b')]
    first, _ = p.prioritise(rows, {'au': []})
    state, _ = p.lord.advance(p.lord.initial_state(), proposal=row('x', 'tennis'), p_value=1, power_at_dev=.8)
    second, _ = p.prioritise(first, {'au': []}, state=state)
    assert [(r['id'], r['priority_score']) for r in first] == [(r['id'], r['priority_score']) for r in second]


def test_rotation_follows_actual_last_judgment_after_skip():
    rows = [{**row(i, d), 'priority_score': 1} for i, d in [('a', 'au'), ('b', 'hkjc'), ('c', 'nba')]]
    visited = []
    def evaluate(candidate, state):
        visited.append(candidate['domain'])
        if candidate['domain'] == 'au':
            return {'lord': {'status': 'underpowered'}}, state
        after, decision = p.lord.advance(state, proposal=candidate, p_value=1, power_at_dev=.8)
        return {'lord': decision}, after
    _, state = p.judge_first_eligible(rows, p.lord.initial_state(), evaluate)
    assert visited == ['au', 'hkjc'] and state['last_domain'] == 'hkjc'
    visited.clear()
    p.judge_first_eligible(rows, state, evaluate)
    assert visited == ['nba']


def test_bad_version_rejected_even_without_pack():
    import pytest
    state = p.lord.initial_state(); state['gamma_version'] = 'unknown'
    with pytest.raises(ValueError, match='unknown gamma version'):
        p.prioritise([row(1)], {}, state=state)


def test_legacy_tested_ledger_requires_last_domain():
    import pytest
    state, _ = p.lord.advance(p.lord.initial_state(), proposal=row(1), p_value=1, power_at_dev=.8)
    del state['last_domain']
    with pytest.raises(ValueError, match='last judged domain'):
        p.judge_first_eligible([], state, lambda *args: None)


def test_cli_without_ledger_marks_dry_run(tmp_path, monkeypatch):
    import json
    queue = tmp_path / 'queue.jsonl'; queue.write_text(json.dumps(row(1)) + '\n')
    out = tmp_path / 'out'
    monkeypatch.setattr(p, 'load_fitted', lambda *args: {})
    monkeypatch.setattr(sys, 'argv', ['prioritiser', '--queue', str(queue), '--pack-dir', str(tmp_path), '--au-dev-dates', str(tmp_path), '--control-root', str(tmp_path), '--out', str(out)])
    p.main()
    assert json.loads((out / 'report.json').read_text())['dry_run'] is True
    assert json.loads((out / 'source_scorecard.json').read_text())['dry_run'] is True


def test_legacy_ledger_without_last_domain_starts_rotation_at_first_domain():
    import pytest
    import lord
    import learning_prioritiser as P
    legacy = {'method': 'LORD++', 'alpha': lord.ALPHA, 'initial_wealth': lord.INITIAL_WEALTH,
              'tested': 1, 'rejection_times': [], 'spent': 0.0125, 'wealth': 0.0125,
              'rejected': 0, 'fingerprints': ['a' * 64]}
    lord._validate(legacy)
    assert P.rotation_start(legacy) == 0
    new = lord.initial_state()
    new.update(tested=1, rejection_times=[], rejected=0, fingerprints=['a' * 64])
    new['spent'] = lord.INITIAL_WEALTH * lord.gamma(1, lord.GAMMA_VERSION)
    new['wealth'] = lord.INITIAL_WEALTH - new['spent']
    with pytest.raises(ValueError):
        P.rotation_start(new)  # 新版帳一定記 last_domain，冇就係壞帳


def test_prioritise_uses_each_frozen_rule(monkeypatch):
    import dev_judge
    seen = []
    def fake_preflight(proposal, fitted, *, rule, state):
        seen.append(rule)
        return {'power_at_dev': .7 if rule == dev_judge.SCORE_RULE else .5}
    monkeypatch.setattr(p, 'preflight', fake_preflight)
    rows = [dict(row(1, 'au'), rule=dev_judge.SCORE_RULE),
            dict(row(2, 'au'), rule=dev_judge.SCORE_RULE_V2)]
    ranked, _ = p.prioritise(rows, {'au': []}, rule=dev_judge.SCORE_RULE_V2)
    assert seen == [dev_judge.SCORE_RULE, dev_judge.SCORE_RULE_V2]
    assert [x['power_at_dev'] for x in ranked] == [.7, .5]


def test_null_rule_uses_caller_rule(monkeypatch):
    import learning_prioritiser as lp
    seen = []
    monkeypatch.setattr(lp, 'preflight', lambda row, fitted, *, rule, state: (seen.append(rule) or {'power_at_dev': 0}))
    lp.prioritise([{'id': 'x', 'domain': 'au', 'condition': {}, 'rule': None}], {'au': []}, rule='racing_dev_score_v2')
    assert seen == ['racing_dev_score_v2']


def test_unknown_rule_is_unmapped_even_with_data(monkeypatch):
    import dev_judge
    monkeypatch.setattr(p.dev_judge, '_judge_fixed', lambda *a, **kw: pytest.fail('unknown rule used fixed judge'))
    monkeypatch.setattr(p.dev_paired, 'validate_selection', lambda row: None)
    monkeypatch.setattr(p.dev_paired, 'validate_comparator', lambda row: None)
    proposal = dict(row(1), rule='racing_dev_score_v3')
    race = {'date': '2024-01-01', 'rows': [{'speed_score': 55, '_draw_group': 'inner'}]}
    result, _ = p.prioritise([proposal], {'au': [race]}, rule=dev_judge.SCORE_RULE)
    assert result[0]['power_preflight']['status'] == 'unmapped'
