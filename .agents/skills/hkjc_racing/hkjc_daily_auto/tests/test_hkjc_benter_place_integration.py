import hashlib
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from test_hkjc_benter_stage2 import _integration_meeting, m
import hkjc_benter_place as place
import hkjc_benter_forward as forward


@pytest.mark.parametrize('arm,value', [('win', 999), ('win', float('nan')),
                                      ('place', 999), ('place', float('inf'))])
def test_invalid_one_arm_other_arm_seals_and_previews(tmp_path, monkeypatch, arm, value):
    from datetime import datetime
    import hkjc_benter_preview as preview

    meeting = _integration_meeting(tmp_path, monkeypatch)
    names = {'1': '甲', '2': '乙', '3': '丙', '4': '丁'}
    snap = meeting / 'Prediction_Snapshots/one'
    logic = snap / 'Race_1_Logic.json'
    logic.write_text(json.dumps({'horses': {n: {'horse_name': name, 'python_auto': {
        'ability_score_raw': int(n), 'scoring_contract_id': 'v1'}} for n, name in names.items()}}))
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((snap / entry['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    history_path = meeting / 'HKJC_Odds_History.json'
    history = json.loads(history_path.read_text())
    pool = history['snapshots'][0]['races']['1']
    pool['place_status'] = 'START_SELL'
    pool['runners'] = {n: {'win': 4, 'place': 2} for n in names}
    pool['runners']['1'][arm] = value
    history_path.write_text(json.dumps(history))
    monkeypatch.setattr(m, 'model_probabilities', lambda *a: {n: .25 for n in names})
    monkeypatch.setattr(place, 'model_probabilities', lambda *a: {n: .5 for n in names})
    report = m.run_for_meeting(meeting, data_root=tmp_path)
    rows = m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')
    expected_kind = 'place_seal' if arm == 'win' else 'seal'
    assert [r['kind'] for r in rows] == [expected_kind]
    assert {'race': 1, 'arm': 'hkjc_win_t10' if arm == 'win' else 'hkjc_pla_t10',
            'reason': f'missing_or_invalid_{"win" if arm == "win" else "pla"}_price'} in report['skipped']
    result = preview.build_preview(meeting, datetime.fromisoformat('2026-12-16T10:55:00+08:00'), data_root=tmp_path)
    assert [r['arm'] for r in result['races']] == ['hkjc_pla_t10' if arm == 'win' else 'hkjc_win_t10']


@pytest.mark.parametrize('scenario,expected', [('normal', 'place_result'), ('recovered', 'place_result'), ('tie', 'place_result'),
                                               ('scratch', 'place_void'), ('missing', 'place_settle_error')])
def test_full_day_and_win_isolation(tmp_path, monkeypatch, scenario, expected):
    meeting = _integration_meeting(tmp_path, monkeypatch, '甲')
    import model_probability as model
    names = {'1': '甲', '2': '乙', '3': '丙', '4': '丁'}
    snap = meeting / 'Prediction_Snapshots/one'
    logic = snap / 'Race_1_Logic.json'
    logic.write_text(json.dumps({'horses': {n: {'horse_name': name, 'python_auto': {
        'ability_score_raw': int(n), 'scoring_contract_id': 'v1'}} for n, name in names.items()}}, ensure_ascii=False))
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest['files']:
        entry['sha256'] = hashlib.sha256((snap / entry['name']).read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    history_path = meeting / 'HKJC_Odds_History.json'
    history = json.loads(history_path.read_text())
    pool = history['snapshots'][0]['races']['1']
    pool['place_status'] = 'START_SELL'
    pool['runners'] = {n: {'win': 4, 'place': 2} for n in names}
    history_path.write_text(json.dumps(history))
    monkeypatch.setattr(m, 'model_probabilities', lambda *a: {n: .25 for n in names})
    monkeypatch.setattr(forward.stage, 'model_probabilities', lambda *a: {n: .25 for n in names})
    monkeypatch.setattr(place, 'model_probabilities', lambda *a: {n: .5 for n in names})
    result_path = meeting / '全日賽果.json'
    positions = ['1', '2 平頭馬' if scenario == 'tie' else '2', '2 平頭馬' if scenario == 'tie' else '3', '4']
    if scenario == 'scratch':
        positions[3] = 'SCR'
    rows = [{'horse_no': n, 'horse_name': name, 'pos': pos} for (n, name), pos in zip(names.items(), positions)]
    if scenario == 'missing':
        rows.pop()
    result_path.write_text(json.dumps({'1': {'racedate': '2026-12-16', 'venue': 'HappyValley', 'race_no': 1, 'results': rows}}, ensure_ascii=False))
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    if scenario == 'recovered':
        base = {'date': '2026-12-16', 'venue': 'HappyValley', 'race': 1}
        m._append_event(ledger, {**base, 'kind': 'settle_error'})
        m._append_event(ledger, {**base, 'kind': 'place_settle_error', 'arm': 'hkjc_pla_t10'})
    m.run_for_meeting(meeting, data_root=tmp_path)
    records = m._read_records(ledger)
    seal = next(r for r in records if r['kind'] == 'place_seal')
    win_seal = next(r for r in records if r['kind'] == 'seal')
    assert (seal['k'], seal['alpha'], seal['beta'], seal['delta']) == (2, 0, 1, 0)
    assert seal['protocol'] == place.PROTOCOL and seal['code_version'] == place.CODE_VERSION
    assert seal['quote_sha256'] == win_seal['quote_sha256'] and seal['snapshot_sha256'] == win_seal['snapshot_sha256']
    assert [r['kind'] for r in records].count(expected) == 1
    if scenario == 'tie':
        assert len(next(r for r in records if r['kind'] == expected)['placed']) == 3
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert m._read_records(ledger) == records
    freshness_path = Path(__file__).resolve().parents[4] / 'scripts/job_freshness.py'
    spec = importlib.util.spec_from_file_location('benter_freshness_test', freshness_path)
    freshness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(freshness)
    if scenario in ('normal', 'recovered'):
        import hkjc_benter_place_forward as place_forward
        verdict = place_forward.evaluate(tmp_path, minimum=1)
        assert verdict['verdict'] == 'FAIL' and verdict['mean'] == 0
        altered = json.loads(json.dumps(records))
        result = next(r for r in altered if r['kind'] == 'place_result')
        result['placed'] = [{'no': '3', 'name': '丙'}, {'no': '4', 'name': '丁'}]
        ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in altered))
        invalid = place_forward.evaluate(tmp_path, minimum=1)
        assert invalid['error'] == 'settle_error' and invalid['count'] == 0 and 'verdict' not in invalid
        for field, value in [('protocol', None), ('code_version', None), ('fit_until', seal['date'])]:
            altered = [dict(r) for r in records]
            next(r for r in altered if r['kind'] == 'place_seal')[field] = value
            ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in altered))
            assert 'verdict' not in place_forward.evaluate(tmp_path, minimum=1)
        altered = json.loads(json.dumps(records))
        next(r for r in altered if r['kind'] == 'place_seal')['runners'][0]['p'] += .01
        ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in altered))
        assert place_forward.evaluate(tmp_path, minimum=1)['error'] == 'settle_error'
        altered = json.loads(json.dumps(records))
        extra = dict(next(r for r in altered if r['kind'] == 'place_seal'), race=2, code_version='other')
        altered.append(extra)
        ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in altered))
        assert place_forward.evaluate(tmp_path, minimum=1)['error'] == 'mixed_versions'
        ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records))
        without_place_result = [r for r in records if r['kind'] != 'place_result']
        ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in without_place_result))
        assert freshness._hkjc_benter_place_health(tmp_path, date(2026, 12, 16))[0] == 'bad'
        ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records))
    before_forward = forward.evaluate(tmp_path, minimum=1)
    before_health = freshness._hkjc_benter_win_health(tmp_path, date(2026, 12, 16))
    if scenario == 'recovered':
        assert before_forward['count'] == 1
        assert before_health[0] == 'ok'
        assert freshness._hkjc_benter_place_health(tmp_path, date(2026, 12, 16))[0] == 'ok'
    ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records if not r['kind'].startswith('place_')))
    assert forward.evaluate(tmp_path, minimum=1) == before_forward
    assert freshness._hkjc_benter_win_health(tmp_path, date(2026, 12, 16)) == before_health


@pytest.mark.parametrize('change,valid', [(None, True), ('sealed', False), ('pos', False), ('time', False),
                                          ('lbw', False), ('missing', False)])
def test_twelve_runner_unnumbered_withdrawal_official_recheck(tmp_path, change, valid):
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    names = {str(i): f'Horse {i}' for i in range(1, 13)}
    runners = [{'no': n, 'name': name} for n, name in names.items()]
    seal = {'date': '2026-12-20', 'venue': 'ShaTin', 'race': 10, 'runners': runners, 'k': 3}
    rows = [{'horse_no': n, 'horse_name': name, 'pos': n} for n, name in names.items()]
    extra = {'horse_no': '', 'pos': '', 'horse_name': '幸運有您(E356)', 'actual_wt': '135',
             'horse_wt': '---', 'draw': '---', 'lbw': '---', 'running_positions': '---', 'finish_time': '---', 'win_odds': '---'}
    if change == 'sealed':
        extra['horse_name'] = 'Horse 1'
    elif change == 'pos':
        extra['pos'] = '1'
    elif change == 'time':
        extra['finish_time'] = '1:10.00'
    elif change == 'lbw':
        extra['lbw'] = '1-1/2'
    elif change == 'missing':
        extra = {'horse_no': '', 'pos': '', 'horse_name': extra['horse_name']}
    rows.append(extra)
    (meeting / '全日賽果.json').write_text(json.dumps({'10': {'racedate': '2026-12-20', 'venue': 'ShaTin', 'race_no': 10, 'results': rows}}, ensure_ascii=False))
    result = {'winner_no': '1', 'winner_name': 'Horse 1'}
    if valid:
        assert m.verify_win_settlement(tmp_path, seal, result) == '1'
        assert set(place.official_placed(tmp_path, seal)) == {'1', '2', '3'}
    else:
        with pytest.raises(ValueError):
            m.verify_win_settlement(tmp_path, seal, result)
        with pytest.raises(ValueError):
            place.official_placed(tmp_path, seal)


@pytest.mark.parametrize('prefix', ['', 'place_'])
def test_settlement_supersession_order_and_void(prefix):
    def event(kind):
        return {'kind': prefix + kind}
    assert m.settlement_conflict([event('settle_error')], prefix)
    assert m.settlement_conflict([event('result'), event('settle_error')], prefix)
    assert not m.settlement_conflict([event('settle_error'), event('result')], prefix)
    assert m.settlement_conflict([event('settle_error'), event('result'), event('void')], prefix)


@pytest.mark.parametrize('prefix', ['', 'place_'])
def test_error_after_recovery_is_really_written(tmp_path, prefix):
    """經真 append：錯 → 結果 → 再錯要寫得入，連續同一種錯先去重。"""
    path = tmp_path / 'ledger.jsonl'

    def add(kind, race=1):
        return m._append_event(path, {'date': '2026-12-20', 'venue': 'ShaTin', 'race': race, 'kind': prefix + kind})
    assert add('settle_error') and not add('settle_error')
    assert add('result') and not add('result')
    assert not m.settlement_conflict(m._read_records(path), prefix)
    assert add('result', race=2)
    assert add('settle_error') and not add('settle_error')
    assert m.settlement_conflict([r for r in m._read_records(path) if r['race'] == 1], prefix)


@pytest.mark.parametrize('field,value', [('racedate', '2026-12-19'), ('venue', 'HappyValley'),
                                         ('race_no', 9), ('provisional', True)])
@pytest.mark.parametrize('arm', ['win', 'place'])
def test_rechecks_reject_unconfirmed_race(tmp_path, field, value, arm):
    meeting = tmp_path / '2026-12-20_ShaTin'
    meeting.mkdir()
    runners = [{'no': str(n), 'name': f'Horse {n}'} for n in range(1, 5)]
    seal = {'date': '2026-12-20', 'venue': 'ShaTin', 'race': 10, 'runners': runners, 'k': 2}
    race = {'racedate': seal['date'], 'venue': seal['venue'], 'race_no': 10,
            'results': [{'horse_no': r['no'], 'horse_name': r['name'], 'pos': r['no']} for r in runners]}
    race[field] = value
    (meeting / '全日賽果.json').write_text(json.dumps({'10': race}))
    with pytest.raises(ValueError):
        if arm == 'win':
            m.verify_win_settlement(tmp_path, seal, {'winner_no': '1', 'winner_name': 'Horse 1'})
        else:
            place.official_placed(tmp_path, seal)


def test_place_seals_snapshot_before_quote(tmp_path, monkeypatch):
    import shutil
    meeting = _integration_meeting(tmp_path, monkeypatch)
    snap = meeting / 'Prediction_Snapshots/one'
    logic_path = snap / 'Race_1_Logic.json'
    logic = json.loads(logic_path.read_text())
    for n, name in [('3', '丙'), ('4', '丁')]:
        logic['horses'][n] = {'horse_name': name, 'python_auto': {'ability_score_raw': int(n), 'scoring_contract_id': 'v1'}}
    logic_path.write_text(json.dumps(logic))
    original_manifest = json.loads((snap / 'manifest.json').read_text())
    next(x for x in original_manifest['files'] if x['name'] == logic_path.name)['sha256'] = hashlib.sha256(logic_path.read_bytes()).hexdigest()
    (snap / 'manifest.json').write_text(json.dumps(original_manifest))
    later = snap.parent / 'later'
    shutil.copytree(snap, later)
    manifest = json.loads((later / 'manifest.json').read_text())
    manifest['created_at'] = '2026-12-16T10:49:00+08:00'
    times_path = later / 'Race_Start_Times.sealed.json'
    times = json.loads(times_path.read_text())
    times['decision_at'] = manifest['created_at']
    times_path.write_text(json.dumps(times))
    next(x for x in manifest['files'] if x['name'] == times_path.name)['sha256'] = hashlib.sha256(times_path.read_bytes()).hexdigest()
    (later / 'manifest.json').write_text(json.dumps(manifest))
    history_path = meeting / 'HKJC_Odds_History.json'
    history = json.loads(history_path.read_text())
    history['snapshots'][0]['captured_at'] = '2026-12-16T10:48:00+08:00'
    pool = history['snapshots'][0]['races']['1']
    pool['place_status'] = 'START_SELL'
    pool['runners'].update({'3': {'win': 4}, '4': {'win': 4}})
    for runner in pool['runners'].values(): runner['place'] = 2
    history_path.write_text(json.dumps(history))
    monkeypatch.setattr(m, 'model_probabilities', lambda *a: {str(n): .25 for n in range(1, 5)})
    monkeypatch.setattr(place, 'model_probabilities', lambda *a: {str(n): .5 for n in range(1, 5)})
    m.run_for_meeting(meeting, data_root=tmp_path)
    rows = m._read_records(tmp_path / 'HKJC_Benter_Stage2.jsonl')
    assert next(r for r in rows if r['kind'] == 'place_seal')['snapshot_path'] == str(snap.resolve())


def test_unconfirmed_result_is_not_settled_by_either_arm(tmp_path, monkeypatch):
    meeting = _integration_meeting(tmp_path, monkeypatch)
    runners = [{'no': str(n), 'name': f'Horse {n}'} for n in range(1, 5)]
    base = {'date': '2026-12-16', 'venue': 'HappyValley', 'race': 1, 'runners': runners}
    output = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    m._append_event(output, {**base, 'kind': 'seal'})
    m._append_event(output, {**base, 'kind': 'place_seal', 'arm': 'hkjc_pla_t10', 'k': 2})
    race = {'racedate': base['date'], 'venue': base['venue'], 'race_no': 1, 'provisional': True,
            'results': [{'horse_no': r['no'], 'horse_name': r['name'], 'pos': r['no']} for r in runners]}
    (meeting / '全日賽果.json').write_text(json.dumps({'1': race}))
    m.run_for_meeting(meeting, data_root=tmp_path)
    assert {r['kind'] for r in m._read_records(output)} == {'seal', 'place_seal', 'settle_error', 'place_settle_error'}
