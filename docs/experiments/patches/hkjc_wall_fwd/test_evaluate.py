import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('wall_evaluate', Path(__file__).with_name('evaluate.py'))
evaluator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluator)


def test_evaluate_refuses_before_60_days(monkeypatch):
    monkeypatch.setattr(evaluator, 'status', lambda root: {'count': 59})
    with pytest.raises(ValueError, match='59/60'):
        evaluator.evaluate('unused')


def test_evaluate_remains_disabled_without_provenance(monkeypatch):
    monkeypatch.setattr(evaluator, 'status', lambda root: {'count': 60})
    with pytest.raises(NotImplementedError, match='provenance'):
        evaluator.evaluate('unused')


def test_after_start_quote_is_never_used():
    utc = timezone.utc
    start = datetime(2026, 10, 19, 4, 30, tzinfo=utc)
    card_at = datetime(2026, 10, 19, 4, 0, tzinfo=utc)
    cards = [(card_at, start, {'1': '甲', '2': '乙'})]
    pool = {'pre_race': True, 'runners': {'1': {'win': 3.0}, '2': {'win': 2.0}}}
    history = {'snapshots': [{'captured_at': '2026-10-19T04:31:00+00:00', 'races': {'1': pool}}]}
    result = {'results': [{'horse_no': '1', 'horse_name': '甲', 'pos': '1'},
                          {'horse_no': '2', 'horse_name': '乙', 'pos': '2'}]}
    assert evaluator._race_eligible(1, cards, history, result) is False
    history['snapshots'].append({'captured_at': '2026-10-19T04:29:00+00:00', 'races': {'1': pool}})
    assert evaluator._race_eligible(1, cards, history, result) is True


def test_status_verifies_sealed_card_and_settlement(tmp_path, monkeypatch):
    import hashlib
    import json

    meeting = tmp_path / '2026-10-19_ShaTin'
    snap = meeting / 'Prediction_Snapshots' / 'one'
    snap.mkdir(parents=True)
    card = ('日期: 2026-10-19\n場次: 第1場\n地點: 沙田\n時間: 12:30\n'
            '馬號: 1\n馬名: 甲\n馬號: 2\n馬名: 乙\n').encode()
    name = '10-19 Race 1 排位表.md'
    (snap / name).write_bytes(card)
    (snap / 'manifest.json').write_text(json.dumps({
        'immutable_prediction_snapshot': True, 'created_at': '2026-10-19T04:00:00+00:00',
        'files': [{'name': name, 'sha256': hashlib.sha256(card).hexdigest()}]}))
    pool = {'pre_race': True, 'runners': {'1': {'win': 3.0}, '2': {'win': 2.0}}}
    (meeting / 'HKJC_Odds_History.json').write_text(json.dumps({
        'platform': 'hkjc', 'source': 'bet.hkjc.com GraphQL sp4e_racing_pmPool (WIN, PLA)',
        'date': '2026-10-19', 'venue': 'ShaTin', 'snapshots': [
            {'captured_at': '2026-10-19T04:29:00+00:00', 'races': {'1': pool}}]}))
    (meeting / 'example全日賽果.json').write_text(json.dumps({'1': {'results': [
        {'horse_no': '1', 'horse_name': '甲', 'pos': '1'},
        {'horse_no': '2', 'horse_name': '乙', 'pos': '2'}]}}))
    monkeypatch.setattr(evaluator, 'prediction_snapshot_dir', lambda m, name: m / name)
    assert evaluator.status(tmp_path)['count'] == 1
    (snap / name).write_bytes(card + b'tamper')
    assert evaluator.status(tmp_path)['count'] == 0
