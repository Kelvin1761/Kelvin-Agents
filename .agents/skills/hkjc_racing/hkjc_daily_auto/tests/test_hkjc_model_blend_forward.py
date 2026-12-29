import hashlib
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import hkjc_model_blend_forward as model
import hkjc_forward_tracker as tracker


def _snapshot(meeting, applied=True, scores=None, created='2026-12-23T10:00:00+08:00', version=None):
    snap = meeting / 'Prediction_Snapshots' / created.replace(':', '')
    snap.mkdir(parents=True)
    scores = scores or {'1': (11, 1), '2': (10, 0), '3': (9, 0), '4': (100, 0)}
    docs = {'Race_Start_Times.sealed.json': {'decision_at': created, 'missing': [], 'races': {'1': '2026-12-23T11:00:00+08:00'}},
            'Race_1_Logic.json': {'python_auto_model_blend': {'applied': applied, 'reason': 'test'}, 'horses': {n: {'horse_name': f'Horse{n}', 'python_auto': {'ability_score_raw': raw, 'model_blend_delta': delta}} for n, (raw, delta) in scores.items()}}}
    if version:
        docs['Race_1_Logic.json']['python_auto_model_blend'].update(version)
    (meeting / '12-23 Race 1 排位表.md').write_text('時間: 11:00\n')
    (snap / 'Race_1_Auto_Scoring.csv').write_text('x')
    entries = [{'name': 'Race_1_Auto_Scoring.csv', 'sha256': hashlib.sha256(b'x').hexdigest()}]
    for name, value in docs.items():
        raw = json.dumps(value).encode()
        (snap / name).write_bytes(raw)
        entries.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
    (snap / 'manifest.json').write_text(json.dumps({'immutable_prediction_snapshot': True, 'created_at': created, 'files': entries}))
    return snap


def _result(meeting, positions=('1', '2', '3', '退出')):
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': [{'horse_no': n, 'horse_name': f'Horse{n}', 'pos': pos} for n, pos in enumerate(positions, 1)]}}))


def test_collect_direction_withdrawal_and_latest(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    _snapshot(meeting, applied=False)
    _snapshot(meeting, created='2026-12-23T10:30:00+08:00')
    _result(meeting)
    days, usage, rejected = model.collect(tmp_path)
    assert not rejected and usage['2026-12-23'] == [True]
    race = days['2026-12-23'][0]
    assert race['delta'] > 0
    assert race['metrics']['new']['champion']
    assert race['metrics']['new']['top2_any_hit']
    _result(meeting, ('2', '1', '3', '退出'))
    assert model.collect(tmp_path)[0]['2026-12-23'][0]['delta'] < 0


def test_false_and_missing_results(tmp_path):
    meeting = tmp_path / '2026-12-23_ShaTin'
    _snapshot(meeting, applied=False)
    _result(meeting)
    days, usage, _ = model.collect(tmp_path)
    assert not days and usage['2026-12-23'] == [False]
    _snapshot(meeting, created='2026-12-23T10:30:00+08:00')
    _result(meeting, ('1', '', '3', '退出'))
    days, _, rejected = model.collect(tmp_path)
    assert not days and rejected


def test_dead_heat_uses_mean_nll():
    logic = {'horses': {str(n): {'horse_name': f'Horse{n}', 'python_auto': {'ability_score_raw': score, 'model_blend_delta': delta}} for n, score, delta in [(1, 10, 2), (2, 9, 0), (3, 8, 0)]}}
    result = {'results': [{'horse_no': n, 'horse_name': f'Horse{n}', 'pos': p} for n, p in [(1, '1 平頭馬'), (2, '1 平頭馬'), (3, '3')]]}
    dead = model._race(logic, result)['delta']
    result['results'][0]['pos'], result['results'][1]['pos'] = '1', '2'
    first = model._race(logic, result)['delta']
    result['results'][0]['pos'], result['results'][1]['pos'] = '2', '1'
    second = model._race(logic, result)['delta']
    assert abs(dead - (first + second) / 2) < 1e-12


def _field_logic():
    return {'horses': {str(n): {'horse_name': f'Horse{n}', 'python_auto': {'ability_score_raw': 10 - n, 'model_blend_delta': 0}} for n in range(1, 5)}}


def _rows(*extra):
    rows = [{'horse_no': str(n), 'horse_name': f'Horse{n}', 'pos': p} for n, p in enumerate(('1', '2', '3'), 1)]
    return {'results': rows + list(extra)}


def test_unnumbered_withdrawal_is_proven_by_name_or_still_rejected():
    blank = {'draw': '', 'lbw': '', 'running_positions': '', 'finish_time': '', 'win_odds': ''}
    numbered = {'horse_no': '4', 'horse_name': 'Horse4(G192)', 'pos': '', **blank}
    assert model._race(_field_logic(), _rows(numbered)) == model._race(
        _field_logic(), _rows({**numbered, 'pos': '退出'}))
    # 封盤後先退出：官方列冇馬號，退出碼＋馬名對到封盤馬 4 → 當退出
    assert 'delta' in model._race(_field_logic(), _rows({'horse_no': '', 'horse_name': 'Horse4', 'pos': 'WV'}))
    # 封盤外嘅退出馬（冇馬號、名次空白、五欄齊空白）→ 唔影響場；封盤馬 4 照舊要有賽果列
    unsealed = {'horse_no': '', 'horse_name': 'Other', 'pos': '', **blank}
    assert 'delta' in model._race(_field_logic(), _rows({'horse_no': '4', 'horse_name': 'Horse4', 'pos': '退出'}, unsealed))
    # 證實唔到（名次空白、欠退出證據）→ 照舊拒場
    for extra in ({'horse_no': '', 'horse_name': 'Horse4', 'pos': ''},      # 證實唔到
                  {'horse_no': '', 'horse_name': 'Other', 'pos': 'WV'}):    # 封盤馬 4 冇交代
        try:
            model._race(_field_logic(), _rows(extra))
        except ValueError:
            continue
        raise AssertionError('field must still be rejected')


def _days(value, n):
    metrics = {arm: {k: False for k in ('gold', 'good_positional', 'top2_any_hit', 'champion')} for arm in ('old', 'new')}
    return {f'2027-01-{i+1:02}': [{'delta': value, 'metrics': metrics} for _ in range(n // 2)] for i in range(2)}


def test_milestones():
    assert 'verdict' not in model.evaluate(_days(1, 298), 300)
    assert model.evaluate(_days(-1, 300), 300)['verdict'] == '安全警報：建議先停，等 Kelvin 決定'
    assert model.evaluate(_days(0, 300), 300)['verdict'] == '續跑'
    assert model.evaluate(_days(1, 700), 700)['verdict'] == '留低'
    assert model.evaluate(_days(0, 700), 700)['verdict'] == '未分到，維持現狀'


def test_freeze_and_notification_once(monkeypatch, tmp_path):
    data = [_days(1, 300)]
    monkeypatch.setattr(model, 'collect', lambda *args: (data[0], {'a': [False], 'b': [False]}, []))
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'model_blend_live')
    state, messages = {}, []
    notify = lambda message: messages.append(message) or True
    tracker._judge_model_blend(test, state, tmp_path, lambda: 'now', notify, None)
    frozen = state['model_blend_judgments']['300'].copy()
    assert state['model_blend_progress']['unavailable']
    data[0] = _days(-1, 700)
    tracker._judge_model_blend(test, state, tmp_path, lambda: 'later', notify, None)
    tracker._judge_model_blend(test, state, tmp_path, lambda: 'later', notify, None)
    assert state['model_blend_judgments']['300'] == frozen
    assert state['model_blend_judgments']['700']['verdict'] == '未分到，維持現狀'
    assert '未有歷史重跑' in messages[-1]
    assert len(messages) == 3


def test_restored_run_counts_as_not_applied_and_matches_formal_review(tmp_path):
    from unified_reflector_core import select_prerace_snapshot
    meeting = tmp_path / '2026-12-23_ShaTin'
    snap = _snapshot(meeting)
    logic = json.loads((snap / 'Race_1_Logic.json').read_text()); del logic['python_auto_model_blend']
    raw = json.dumps(logic).encode(); (snap / 'Race_1_Logic.json').write_bytes(raw)
    manifest = json.loads((snap / 'manifest.json').read_text())
    next(f for f in manifest['files'] if f['name'] == 'Race_1_Logic.json')['sha256'] = hashlib.sha256(raw).hexdigest()
    (snap / 'manifest.json').write_text(json.dumps(manifest)); _result(meeting)
    days, usage, rejected = model.collect(tmp_path)
    assert not days and not rejected and usage['2026-12-23'] == [False]
    assert select_prerace_snapshot(meeting)[0] == snap


def test_decimal_tie_current_ranking_agrees_with_feed():
    import hkjc_trial_model_feed as feed
    scores = [('1', 64.32, 0.77, '1'), ('2', 64.54, 0.99, '2'),
              ('3', 62, 0, '3'), ('4', 61, 0, '4')]
    logic = {'python_auto_model_blend': {'applied': True}, 'horses': {
        n: {'horse_name': f'Horse{n}', 'python_auto': {'ability_score_raw': raw,
            'model_blend_delta': delta, 'model_blend_p': 0.25}}
        for n, raw, delta, _ in scores}}
    result = {'results': [{'horse_no': n, 'horse_name': f'Horse{n}', 'pos': pos}
                          for n, _, _, pos in scores]}
    assert feed.rankings(logic)['top4']['current'][0] == '1'
    assert model._race(logic, result)['metrics']['old']['champion']


def test_bool_score_is_rejected_not_crash(tmp_path):
    import pytest
    with pytest.raises(ValueError):
        model.current_score({'ability_score_raw': True, 'model_blend_delta': 0})
    meeting = tmp_path / '2026-12-23_ShaTin'
    _snapshot(meeting, scores={'1': (True, 0), '2': (10, 0), '3': (9, 0), '4': (8, 0)})
    _result(meeting)
    days, _, rejected = model.collect(tmp_path)     # 以前 Decimal('True') 拋 InvalidOperation 中斷
    assert not days and rejected


def test_safety_alarm_retries_frozen_text_and_final_can_confirm(monkeypatch, tmp_path):
    data = _days(-1, 300)
    monkeypatch.setattr(model, 'collect', lambda *args: (data, {}, []))
    t = next(t for t in tracker.FORWARD_TESTS if t.key == 'model_blend_live')
    state, messages = {}, []
    for delivered in (False, True, True):
        tracker._judge_model_blend(t, state, tmp_path, lambda: 'now', lambda msg: messages.append(msg) or delivered, None)
    assert len(messages) == 2 and messages[0] == messages[1]
    assert '安全警報：建議先停' in messages[0] and '未有歷史重跑' in messages[0]
    row = dict(key=t.key, experiment=t.experiment, metric="win_ll_gain", harm="below",
               commit=model.rollback.MODEL_COMMIT, version=model.rollback.MODEL_COMMIT,
               estimate=-.1, ci95=[-.2, -.01], corpus="dev", date_range=["2026-01-01", "2026-12-22"])
    monkeypatch.setattr(model.rollback, "load_history", lambda _: [row])
    assert model.evaluate(_days(-1, 700), 700)["verdict"] == "建議撤回"
    data.clear()
    tracker._judge_model_blend(t, state, tmp_path, lambda: 'later', lambda msg: messages.append(msg), None)
    assert len(messages) == 2 and '未有歷史重跑' in state["model_blend_judgments"]["300"]["line"]


def test_new_context_does_not_enter_original_forward(tmp_path):
    meeting = tmp_path / '2026-12-23_HappyValley'
    _snapshot(meeting, version={'feature_version': 'EXP-20261229-08', 'context_sha256': 'new'})
    _result(meeting)
    days, usage, errors = model.collect(tmp_path)
    assert not days and not errors
    assert usage == {'2026-12-23': [None]}
