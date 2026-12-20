import hashlib
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from test_hkjc_benter_stage2 import _integration_meeting, _preview_card, m
import hkjc_benter_place as place
import hkjc_benter_forward as forward


@pytest.mark.parametrize('arm,value', [('win', 999), ('win', float('nan')),
                                      ('place', 999), ('place', float('inf'))])
def test_invalid_one_arm_other_arm_seals_and_previews(tmp_path, monkeypatch, arm, value):
    from datetime import datetime
    import hkjc_benter_preview as preview

    meeting = _integration_meeting(tmp_path, monkeypatch)
    names = {'1': '甲', '2': '乙', '3': '丙', '4': '丁'}
    _preview_card(meeting, names)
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


@pytest.mark.parametrize('scenario,expected', [('normal', 'place_result'), ('tie', 'place_result'),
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
    result_path.write_text(json.dumps({'1': {'results': rows}}, ensure_ascii=False))
    m.run_for_meeting(meeting, data_root=tmp_path)
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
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
    if scenario == 'normal':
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
    ledger.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in records if not r['kind'].startswith('place_')))
    assert forward.evaluate(tmp_path, minimum=1) == before_forward
    assert freshness._hkjc_benter_win_health(tmp_path, date(2026, 12, 16)) == before_health
