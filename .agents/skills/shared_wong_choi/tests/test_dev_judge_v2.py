import json
import sys
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_judge
import day_bootstrap


def test_triage_keeps_drafts_and_sports_pending(tmp_path):
    path = tmp_path / 'hypothesis_queue.jsonl'
    rows = [{'id': 'a', 'domain': 'au', 'state': 'pending_review'},
            {'id': 'b', 'domain': 'nba', 'state': 'pending_review'},
            {'id': 'c', 'domain': 'tennis', 'state': 'dev_rejected'}]
    path.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    before = path.read_bytes()
    preview = dev_judge.run_queue(path, limit=2)
    assert path.read_bytes() == before
    assert preview[0]['state'] == 'pending_review'
    assert preview[1]['state'] == 'pending_pack'
    assert dev_judge.run_queue(path, dry_run=False, limit=2) == preview
    assert json.loads(path.read_text().splitlines()[2]) == rows[2]


def test_pack_checks_all_dates_and_duplicates(monkeypatch, tmp_path):
    split = {'keys': ['2024-01-01', '2024-01-02'], 'manifest_sha256': 'a' * 64}
    rows = [{'date': '2024-01-01', 'meeting': 'm', 'race': 1}]
    monkeypatch.setattr(dev_judge.learning_split, 'read_split', lambda *args: split)
    monkeypatch.setattr(dev_judge.learning_split, 'read_dev', lambda *args, **kwargs: (rows, 'b' * 64))
    with pytest.raises(ValueError, match='every'):
        dev_judge.racing_pack(tmp_path, 'hkjc')
    rows.append({'date': '2024-01-02', 'meeting': 'n', 'race': 1})
    pack = dev_judge.racing_pack(tmp_path, 'hkjc')
    dev_judge.write_pack(tmp_path, 'hkjc')
    assert (tmp_path / 'learning/splits_v2/hkjc.dev.json').exists()
    with pytest.raises(FileExistsError):
        dev_judge.write_pack(tmp_path, 'hkjc')
    rows.append(rows[-1])
    with pytest.raises(ValueError, match='duplicate'):
        dev_judge.racing_pack(tmp_path, 'hkjc')


def test_paired_bootstrap_direction_and_validation():
    pairs = [{'id': str(i), 'date': f'2024-01-{i:02d}', 'baseline_loss': 1., 'candidate_loss': .9} for i in range(1, 6)]
    result = day_bootstrap.paired_bootstrap(pairs, seed=7, iterations=1000)
    assert result['effect_candidate_minus_baseline'] == pytest.approx(-.1)
    assert result['p_one_sided'] == pytest.approx(1 / 1001)
    assert day_bootstrap.paired_bootstrap(pairs, seed=7, iterations=1000) == result
    with pytest.raises(ValueError, match='duplicate'):
        day_bootstrap.paired_bootstrap(pairs + [pairs[0]], seed=7)


def test_queue_requires_specificity_and_explicit_path(tmp_path, monkeypatch, capsys):
    proposal = {'id': 'valid', 'domain': 'hkjc', 'state': 'pending_review',
                'field': 'speed_score', 'condition': {'distance': 1200},
                'comparator': {'op': 'gt', 'value': 50}, 'direction': 'model_under',
                'mechanism': 'speed', 'pit_safe': True}
    path = tmp_path / 'queue.jsonl'
    path.write_text(json.dumps(proposal) + '\n')
    assert dev_judge.main(['--queue', str(path)]) == 0
    assert json.loads(capsys.readouterr().out)[0]['state'] == 'queued'
    assert json.loads(path.read_text())['state'] == 'pending_review'
    dev_judge.main(['--queue', str(path), '--apply'])
    assert json.loads(path.read_text())['state'] == 'queued'


def test_replay_respects_frozen_dates_and_does_not_decode_later_record(tmp_path, monkeypatch):
    import replay_dev_pack as packs
    day = '2024-07-14'
    replay = tmp_path / 'hk.jsonl'
    race = {'date': day, 'meeting': 'm', 'race': 1, 'venue': '沙田', 'distance': 1200,
            'awt': False, 'picks': [1], 'horses': [{'n': 1, 'pos': 1, 'f': {'speed_score': 60}}]}
    replay.write_text(json.dumps(race) + '\n' + '{"date": "2024-08-01", invalid later content\n')
    monkeypatch.setattr(packs.learning_split, 'read_split', lambda *args: {'keys': [day], 'manifest_sha256': 'a' * 64})
    pack = packs.build(tmp_path, 'hkjc', replay)
    assert pack['race_count'] == 1
    assert pack['records'][0]['rows'][0]['features']['speed_score'] == 60


def test_au_replay_is_not_opened_when_frozen_dates_differ(tmp_path):
    import replay_dev_pack as packs
    folder = tmp_path / 'pack'
    folder.mkdir()
    (folder / 'manifest.json').write_text(json.dumps({'dev_end': '2026-11-23', 'dev_dates_count': 1}))
    (folder / 'dev_dates.json').write_text(json.dumps(['2026-11-23']))
    with pytest.raises(ValueError, match='replay not opened'):
        list(packs.au_records(tmp_path, {'2026-11-19'}))


def test_structured_selection_priority_and_catalogue():
    def draft(domain, identity, priority):
        return {'id': identity, 'domain': domain, 'state': 'pending_review',
                'field': 'speed_score' if domain == 'hkjc' else 'days_since_last_run',
                'condition': {'distance': 1200} if domain == 'hkjc' else {'stage': 'first_up'},
                'comparator': {'op': 'gt', 'value': '同場賽前中位數'},
                'direction': 'model_under', 'mechanism': 'test', 'pit_safe': True,
                'priority_score': priority}
    rows = [draft(d, d + str(i), i) for d in ('au', 'hkjc') for i in range(4)]
    rows.append(dict(draft('au', 'unsafe', 100), pit_safe=False))
    assert [x['id'] for x in dev_judge.select_structured(rows)] == [
        'au3', 'au2', 'au1', 'hkjc3', 'hkjc2', 'hkjc1']
    with pytest.raises(ValueError, match='duplicate'):
        dev_judge.select_structured(rows + rows[:1])


def test_au_replay_cutoff():
    from datetime import date
    import dev_inventory
    days = ['2026-11-19', '2026-11-20', '2026-11-23', '2026-11-24']
    selected = dev_inventory.au_dates(days, as_of=date(2026, 12, 1))
    assert selected == days[:3]
    inv = dev_inventory.build('au', [{'id': d} for d in selected], selected,
                              as_of=date(2026, 12, 1), source_sha256='a' * 64,
                              au_date_index=days)
    assert len(inv['entries']) == 3
    with pytest.raises(ValueError, match='replay date index'):
        dev_inventory.build('au', [{'id': d} for d in days], days,
                            as_of=date(2026, 12, 1), source_sha256='a' * 64,
                            au_date_index=days)


def test_fixed_tilt_median_and_condition(monkeypatch):
    import learning_specificity
    monkeypatch.setattr(learning_specificity, "catalogue", lambda domain: {"fields": [{"name": "x", "pit_safe": True}], "conditions": [{"name": "group", "pit_safe": True}]})
    import math
    import dev_paired
    race = {'date': '2024-01-01', 'meeting': 'm', 'race': 1, 'rows': [
        {'x': 1, 'group': 'a', 'win_probability': .2, 'pos': 2},
        {'x': 2, 'group': 'a', 'win_probability': .3, 'pos': 1},
        {'x': 3, 'group': 'a', 'win_probability': .5, 'pos': 3}]}
    proposal = {'domain': 'au', 'field': 'x', 'condition': {'group': 'a'}, 'comparator': {'op': 'gt', 'value': '同場賽前中位數'}, 'direction': 'model_under'}
    pair = dev_paired.pairs_for_race(race, proposal)
    assert pair['baseline_loss'] == pytest.approx(-math.log(.3))
    assert pair['candidate_loss'] == pytest.approx(-math.log(.3 / 1.05))
    proposal['condition'] = {'group': 'b'}
    assert dev_paired.pairs_for_race(race, proposal) is None


def test_evaluator_rejects_holdout_before_race_processing():
    import dev_paired
    import lord
    with pytest.raises(ValueError, match='outside dev'):
        dev_paired.evaluate([{'date': '2024-08-01'}], {}, allowed_dates={'2024-07-31'},
                            power_at_dev=.1, state=lord.initial_state())


def test_evaluator_underpowered_does_not_spend():
    import dev_paired
    import lord
    state = lord.initial_state()
    pairs, result, new, decision = dev_paired.evaluate([], {}, allowed_dates={'2024-01-01'},
                                                        power_at_dev=.49, state=state)
    assert pairs == [] and result is None and new == state
    assert decision['status'] == 'underpowered'


def test_required_coverage_reports_missing_inputs_without_inference():
    import dev_paired
    races = [{'venue': '沙田', 'rows': [
        {'n': 1, 'prep_stage': 'second_up', 'days_since_last': 20,
         'features': {'jockey_score': 60}},
        {'n': 2, 'prep_stage': 'second_up', 'days_since_last': None,
         'features': {'jockey_score': 70}}]}]
    result = dev_paired.required_field_coverage(races, {
        'field': 'days_since_last_run',
        'condition': {'stage': 'second_up', '_draw_group': 'inner'}})
    assert result == {'rows': 2, 'present': {'days_since_last_run': 1, 'stage': 2, '_draw_group': 0},
                      'missing_entirely': ['_draw_group']}


def test_formguide_last_run_strictly_earlier_and_trial_excluded(tmp_path):
    import replay_dev_pack as pack
    folder = tmp_path / 'pack/corpus/au_dev_racing/2026-08-05 Belmont Race 1-8'
    folder.mkdir(parents=True)
    (folder / '08-05 Race 1 Formguide.md').write_text('''[1] Horse (2)
Track R1 2026-08-05 999m cond:Good $1000
Track **(TRIAL)** R1 2026-08-04 800m cond:Good $0
Track R1 2026-08-03 900m cond:Good $1200 RaceClass:[Barrier Trial]
Track R1 2026-08-01 1200m cond:Good $1000
Track R1 2026-07-01 1400m cond:Good $1000
''')
    result = pack.au_formguide_fields(tmp_path, {'meeting': folder.name, 'date': '2026-08-05', 'race': 1})
    assert [x['distance'] for x in result[1]] == [1200, 1400]


def test_walk_forward_uses_only_previous_dates(monkeypatch):
    import numpy as np
    import market_ruler
    calls = []
    monkeypatch.setattr(market_ruler, 'WARMUP_DAYS', 2)
    monkeypatch.setattr(market_ruler, 'REFIT_EVERY', 1)
    def fit(fn, initial, training, use_model):
        calls.append(len(training))
        return np.array([0., 1.])
    monkeypatch.setattr(market_ruler, '_fit', fit)
    records = [{'date': f'2024-01-0{day}', 'meeting': 'm', 'race': 1,
                'rows': [{'ability': 0, 'pos': 1}, {'ability': 1, 'pos': 2}]}
               for day in range(1, 5)]
    fitted = dev_judge.walk_forward_probabilities(records, allowed_dates={r['date'] for r in records})
    assert calls == [2, 3]
    assert len(fitted) == 2 and fitted[0]['rows'][1]['win_probability'] > .5


def test_judge_simulation_power_and_no_alpha_spending(monkeypatch):
    import learning_specificity
    monkeypatch.setattr(learning_specificity, "catalogue", lambda domain: {"fields": [{"name": "x", "pit_safe": True}], "conditions": [{"name": "group", "pit_safe": True}]})
    import numpy as np
    import lord
    rng = np.random.default_rng(17)
    def races(n, factor):
        result = []
        for i in range(n):
            winner = int(rng.choice(2, p=[1 / (1 + factor), factor / (1 + factor)]))
            result.append({'date': f'day-{i // 10:04}', 'meeting': 'm', 'race': i,
                           'rows': [{'x': 0, 'group': 'a', 'pos': 1 if winner == 0 else 2, 'win_probability': .5},
                                    {'x': 1, 'group': 'a', 'pos': 1 if winner == 1 else 2, 'win_probability': .5}]})
        return result
    monkeypatch.setattr(dev_judge, 'walk_forward_probabilities', lambda records, **kw: records)
    proposal = {'domain': 'au', 'field': 'x', 'condition': {'group': 'a'}, 'comparator': {'op': 'gt', 'value': 0}, 'direction': 'model_under'}
    records = races(12000, 1.1)
    outcome, _ = dev_judge._judge_fixed(records, proposal, allowed_dates={'synthetic'}, state=lord.initial_state(),
                                  simulations=30, bootstrap_iterations=300)
    assert outcome['delta'] < 0 and outcome['power'] >= .5
    small = races(20, 1.)
    state = lord.initial_state()
    outcome, after = dev_judge._judge_fixed(small, proposal, allowed_dates={'synthetic'}, state=state,
                                     simulations=30, bootstrap_iterations=300)
    assert outcome['power'] is None and after == state and outcome['lord'] == {'status': 'underpowered', 'reason': 'min_sample'}


def test_underpowered_null_never_exposes_p(monkeypatch):
    import learning_specificity
    monkeypatch.setattr(learning_specificity, "catalogue", lambda domain: {"fields": [{"name": "x", "pit_safe": True}], "conditions": [{"name": "group", "pit_safe": True}]})
    import numpy as np
    import lord
    rng = np.random.default_rng(123)
    monkeypatch.setattr(dev_judge, 'walk_forward_probabilities', lambda records, **kw: records)
    proposal = {'domain': 'au', 'field': 'x', 'condition': {'group': 'a'}, 'comparator': {'op': 'gt', 'value': 0}, 'direction': 'model_under'}
    ps = []
    for trial in range(80):
        records = []
        for i in range(300):
            winner = int(rng.integers(2))
            records.append({'date': f'day-{i // 5:03}', 'meeting': 'm', 'race': i,
                            'rows': [{'x': x, 'group': 'a', 'pos': 1 if x == winner else 2,
                                      'win_probability': .5} for x in range(2)]})
        result, _ = dev_judge._judge_fixed(records, proposal, allowed_dates={'synthetic'}, state=lord.initial_state(),
                                    seed=trial, simulations=1, bootstrap_iterations=300)
        if result['p'] is not None:
            ps.append(result['p'])
        else:
            assert result['lord']['status'] == 'underpowered'
    assert not ps


def test_hkjc_results_extracts_real_barrier(tmp_path):
    import gzip
    import replay_dev_pack as packs
    path = tmp_path / '2024-01-01_1.html.gz'
    with gzip.open(path, 'wt') as fh:
        fh.write('<table><tr><th>名次</th><th>馬號</th><th>檔位</th></tr>'
                 '<tr><td>1</td><td>9</td><td>2</td></tr></table>')
    assert packs.hkjc_barriers('2024-01-01', 1, tmp_path) == {9: (1, 2)}


def test_hkjc_pack_rejects_outside_dev_before_opening_replay(tmp_path, monkeypatch):
    import replay_dev_pack as packs
    monkeypatch.setattr(packs.learning_split, 'read_split',
                        lambda *args: {'keys': ['2024-08-01'], 'manifest_sha256': 'a' * 64})
    with pytest.raises(ValueError, match='boundary'):
        packs.build(tmp_path, 'hkjc', tmp_path / 'not-opened')


def test_nested_date_cannot_mask_top_date_and_mismatch_count(tmp_path, monkeypatch):
    import replay_dev_pack as pack
    assert pack._top_date('{"date":"2025-01-01","nested":{"date":"2024-01-01"}}') == '2025-01-01'
    assert pack._top_date('{"nested":{"date":"2024-01-01"},"date":"2025-01-01"}') == '2025-01-01'
    race = {'date': '2024-01-01', 'nested': {'date': '2023-01-01'}, 'horses': []}
    path = tmp_path / 'replay'
    path.write_text(json.dumps(race) + '\n')
    counts = {'nested_date_mismatch': 0}
    assert list(pack.hkjc_records(path, {'2024-01-01'}, counts)) == []
    assert counts['nested_date_mismatch'] == 1


def test_selection_rejects_outcome_fields():
    import dev_paired
    for field, condition in [('pos', {}), ('raw', {'pos': 1}), ('win_probability', {})]:
        with pytest.raises(ValueError, match='whitelist'):
            dev_paired.candidate_distribution({'rows': []}, {'domain': 'au', 'field': field, 'condition': condition})


def test_alpha_resolution_and_duplicate_before_processing(monkeypatch):
    import lord
    proposal = {'domain': 'au', 'field': 'raw', 'condition': {}, 'comparator': {'op': 'gt', 'value': 0}, 'direction': 'model_under'}
    state = lord.initial_state()
    for i in range(36):
        state, _ = lord.advance(state, proposal={**proposal, 'comparator': {'op': 'gt', 'value': i}}, p_value=1, power_at_dev=1)
    result, after = dev_judge._judge_fixed([], {**proposal, 'comparator': {'op': 'gt', 'value': 999}}, allowed_dates={'2024-01-01'}, state=state)
    assert result['lord'] == {'status': 'underpowered', 'reason': 'min_sample'} and after == state
    with pytest.raises(ValueError, match='duplicate'):
        dev_judge._judge_fixed([], {**proposal, 'comparator': {'op': 'gt', 'value': 1}}, allowed_dates={'2024-01-01'}, state=state)


def test_power_uses_current_alpha_and_increases_resolution(monkeypatch):
    import lord
    proposal = {'domain': 'au', 'field': 'raw', 'condition': {}, 'comparator': {'op': 'gt', 'value': 0.5}, 'direction': 'model_under'}
    state = lord.initial_state()
    for i in range(6):
        state, _ = lord.advance(state, proposal={**proposal, 'comparator': {'op': 'gt', 'value': i}}, p_value=1, power_at_dev=1)
    races = [{'date': f'day-{i % 20:02}', 'meeting': 'm', 'race': i,
              'rows': [{'raw': 0, 'pos': 1, 'win_probability': .5},
                       {'raw': 1, 'pos': 2, 'win_probability': .5}]} for i in range(1, 101)]
    monkeypatch.setattr(dev_judge, 'walk_forward_probabilities', lambda records, **kw: records)
    result, after = dev_judge._judge_fixed(races, proposal, allowed_dates={r['date'] for r in races}, state=state,
                                     simulations=10, bootstrap_iterations=100)
    assert result['bootstrap_iterations'] == int(1 / lord.next_alpha(state))
    assert 1 / (result['bootstrap_iterations'] + 1) < lord.next_alpha(state)
    assert 0 <= result['power'] <= 1
    if result['power'] < .5:
        assert after == state


def test_au_nested_mismatched_date_is_excluded(tmp_path, monkeypatch):
    import replay_dev_pack as pack
    (tmp_path / 'pack').mkdir()
    (tmp_path / 'job').mkdir()
    (tmp_path / 'pack/manifest.json').write_text(json.dumps({'dev_end': '2026-11-23', 'dev_dates_count': 1}))
    (tmp_path / 'pack/dev_dates.json').write_text(json.dumps(['2026-11-23']))
    (tmp_path / 'job/au_dev_replay_rerun.json').write_text(json.dumps({'races': [
        {'date': '2026-11-23', 'rows': [{'date': '2026-11-24'}]}]}))
    monkeypatch.setattr(pack, 'au_formguide_fields', lambda *args: pytest.fail('excluded race processed'))
    counts = {'nested_date_mismatch': 0}
    assert list(pack.au_records(tmp_path, {'2026-11-23'}, counts)) == []
    assert counts['nested_date_mismatch'] == 1


def test_comparator_changes_selection_and_unsupported(monkeypatch):
    import dev_paired
    import lord
    monkeypatch.setattr(dev_paired, 'validate_selection', lambda proposal: None)
    race = {'date': '2024-01-01', 'meeting': 'm', 'race': 1, 'rows': [
        {'raw': x, 'win_probability': 1/3, 'pos': 1 if x == 3 else 2} for x in (1, 2, 3)]}
    proposal = {'domain': 'au', 'field': 'raw', 'condition': {}, 'comparator': {'op': 'gt', 'value': 1}, 'direction': 'model_under'}
    assert dev_paired.candidate_distribution(race, proposal)[0] == [False, True, True]
    proposal['comparator']['value'] = 2
    assert dev_paired.candidate_distribution(race, proposal)[0] == [False, False, True]
    proposal['comparator']['value'] = 'unknown'
    state = lord.initial_state()
    assert dev_paired.evaluate([race], proposal, allowed_dates={'2024-01-01'}, power_at_dev=1, state=state)[3]['status'] == 'unsupported_comparator'
    assert dev_judge._judge_fixed([], proposal, allowed_dates={'2024-01-01'}, state=state)[0]['lord']['status'] == 'unsupported_comparator'


def test_paired_resolution_after_36_failures():
    import dev_paired
    import lord
    proposal = {'domain': 'au', 'field': 'raw', 'condition': {}, 'comparator': {'op': 'gt', 'value': 999}, 'direction': 'model_under'}
    state = lord.initial_state()
    for i in range(36):
        state, _ = lord.advance(state, proposal={**proposal, 'comparator': {'op': 'gt', 'value': i}}, p_value=1, power_at_dev=1)
    from datetime import date, timedelta
    races = [{'date': (date(2024, 1, 1) + timedelta(days=i % 20)).isoformat(), 'meeting': 'm', 'race': i, 'rows': [
        {'raw': 0, 'pos': 1, 'win_probability': .5}, {'raw': 1000, 'pos': 2, 'win_probability': .5}]} for i in range(100)]
    pairs, result, after, decision = dev_paired.evaluate(races, proposal, allowed_dates={r['date'] for r in races}, power_at_dev=1, state=state)
    assert pairs == [] and result is None and after == state and decision['status'] == 'compute_budget'


def test_fingerprint_numeric_equivalence_property():
    """規則（Opus 2026-12-15）：等值數字（2、2.0、2.00）同一指紋；不等值必須唔同。"""
    import random
    import lord
    base = {'domain': 'hkjc', 'field': 'jockey_score', 'condition': {'distance': 1200},
            'comparator': {'op': 'gt', 'value': 2}, 'direction': 'model_under'}
    rng = random.Random(0)
    for _ in range(200):
        n = rng.randint(-50, 50)
        a = dict(base, comparator={'op': 'gt', 'value': n}, condition={'distance': n})
        b = dict(base, comparator={'op': 'gt', 'value': float(n)}, condition={'distance': float(n)})
        assert lord.fingerprint(a) == lord.fingerprint(b)
        c = dict(base, comparator={'op': 'gt', 'value': n + 0.5}, condition={'distance': n})
        assert lord.fingerprint(a) != lord.fingerprint(c)
    # 數字同字串唔撞
    s = dict(base, comparator={'op': 'gt', 'value': '2'})
    assert lord.fingerprint(s) != lord.fingerprint(base)


def test_non_string_op_is_unsupported_not_crash():
    import dev_paired
    for op in ([], {}, None, 1):
        with pytest.raises(ValueError, match='unsupported_comparator'):
            dev_paired.validate_comparator({'comparator': {'op': op, 'value': 2}})


def test_minimum_sample_boundaries(monkeypatch):
    import lord
    import dev_paired
    from datetime import date, timedelta
    monkeypatch.setattr(dev_judge, 'walk_forward_probabilities', lambda records, **kw: records)
    proposal = {'domain': 'au', 'field': 'raw', 'condition': {}, 'comparator': {'op': 'gt', 'value': 0}, 'direction': 'model_under'}
    races = [{'date': (date(2024, 1, 1) + timedelta(days=i % 20)).isoformat(), 'meeting': 'm', 'race': i,
              'rows': [{'raw': 0, 'pos': 1, 'win_probability': .5}, {'raw': 1, 'pos': 2, 'win_probability': .5}]} for i in range(100)]
    state = lord.initial_state()
    for subset in (races[:3], races[:99], [r for r in races if r['date'] != '2024-01-20']):
        result, after = dev_judge._judge_fixed(subset, proposal, allowed_dates={r['date'] for r in subset}, state=state, simulations=2, bootstrap_iterations=100)
        assert result['power'] is None and result['lord'] == {'status': 'underpowered', 'reason': 'min_sample'} and after == state
        _, paired, after, decision = dev_paired.evaluate(subset, proposal, allowed_dates={r['date'] for r in subset}, power_at_dev=1, state=state)
        assert paired is None and decision == {'status': 'underpowered', 'reason': 'min_sample'} and after == state
    result, _ = dev_judge._judge_fixed(races, proposal, allowed_dates={r['date'] for r in races}, state=state, simulations=2, bootstrap_iterations=100)
    assert result['n_days'] == 20 and result['n_subgroup_runners'] == 100 and result['power'] is not None
    assert dev_paired.evaluate(races, proposal, allowed_dates={r['date'] for r in races}, power_at_dev=1, state=state, iterations=100)[1] is not None


def test_fingerprint_default_rule_equals_explicit():
    """規則（Opus 2026-12-15，Astra score r2）：省略 rule 同明寫 DEFAULT_RULE 同一指紋；唔同 RULE 唔同指紋。"""
    import lord
    base = {'domain': 'au', 'field': 'days_since_last_run', 'condition': {},
            'comparator': {'op': 'gt', 'value': '同場賽前中位數'}, 'direction': 'model_over'}
    assert lord.fingerprint(base) == lord.fingerprint(dict(base, rule=lord.DEFAULT_RULE))
    assert lord.fingerprint(base) == lord.fingerprint(dict(base, rule=None))
    assert lord.fingerprint(base) != lord.fingerprint(dict(base, rule='racing_dev_score_v1'))
