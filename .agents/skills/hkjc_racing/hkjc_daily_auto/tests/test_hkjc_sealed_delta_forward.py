import json
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hkjc_forward_tracker as tracker
import hkjc_sealed_delta_forward as sealed


def setup_race(tmp_path, monkeypatch, *, info=True, invalid=False):
    meeting = tmp_path / '2026-12-24_ShaTin'
    meeting.mkdir()
    horses = {str(n): {'horse_name': f'Horse{n}', 'python_auto': {'ability_score_raw': raw, 'trial_score_delta': delta}}
              for n, raw, delta in [(1, 60, 0), (2, 63, 2), (3, 55, 0), (4, 100, 0)]}
    if info:
        horses['2']['python_auto']['trial_score'] = 1
    logic = {'race_analysis': {'race_class': '第五班'}, 'horses': horses}
    result = {'results': [{'horse_no': n, 'horse_name': f'Horse{n}', 'pos': p} for n, p in [(1, '2'), (2, '1'), (3, '3'), (4, '退出')]]}
    monkeypatch.setattr(tracker, '_meetings', lambda *a: [meeting])
    monkeypatch.setattr(tracker, '_results_races', lambda *a: {'1': result})
    monkeypatch.setattr(sealed, 'is_excluded', lambda *a: False)
    monkeypatch.setattr(sealed, '_candidates', lambda *a: {'1': [(1, 2, None if invalid else json.dumps(logic).encode())]})
    return meeting


def test_ranking_withdrawn_and_class(tmp_path, monkeypatch):
    setup_race(tmp_path, monkeypatch)
    rows, inactive, rejected = sealed.collect(tmp_path, '2026-12-24', 'trial_score_delta', 'trial_score')
    assert not inactive and not rejected
    assert rows[0][0]['picks'] == [2, 1, 3]
    assert rows[0][1]['picks'] == [2, 1, 3]
    # Both versions pick the winner in their top two.
    assert rows[0][1]['top2_any_hit'] == rows[0][0]['top2_any_hit']
    report, _ = sealed.compare(rows, tmp_path / 'out')
    assert report['class_5'] == {'races': 1, 'top2_any_hit_delta': 0}


def test_missing_invalid_inactive(tmp_path, monkeypatch):
    setup_race(tmp_path, monkeypatch, info=False)
    assert sealed.collect(tmp_path, '', 'trial_score_delta', 'trial_score')[1] == 1
    monkeypatch.setattr(sealed, '_candidates', lambda *a: {})
    assert len(sealed.collect(tmp_path, '', 'trial_score_delta', 'trial_score')[2]) == 1
    monkeypatch.setattr(sealed, '_candidates', lambda *a: {'1': [(1, 2, None)]})
    assert len(sealed.collect(tmp_path, '', 'trial_score_delta', 'trial_score')[2]) == 1


def test_judge_once(tmp_path, monkeypatch):
    setup_race(tmp_path, monkeypatch)
    test = replace(next(t for t in tracker.FORWARD_TESTS if t.key == 'trial_score_post_live'), minimum=2)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    state = {}
    kwargs = dict(root=tmp_path, run_cmd=None, harness=tmp_path, python='python', out_dir=tmp_path / 'out', stamp=lambda: 'now')
    assert tracker.judge_ready(state, **kwargs) == []
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (replace(test, minimum=1),))
    assert tracker.judge_ready(state, **kwargs)
    frozen = dict(state[tracker.STATE_KEY]['judged'])
    assert tracker.judge_ready(state, **kwargs) == []
    assert state[tracker.STATE_KEY]['judged'] == frozen


def test_real_sealed_snapshot_and_tampering(tmp_path):
    import hashlib
    from test_hkjc_model_blend_forward import _snapshot, _result
    meeting = tmp_path / '2026-12-23_ShaTin'
    snap = _snapshot(meeting)
    _result(meeting)
    path = snap / 'Race_1_Logic.json'
    logic = json.loads(path.read_text())
    logic['horses']['2']['python_auto'].update(trial_score=1, trial_score_delta=2)
    path.write_text(json.dumps(logic))
    manifest_path = snap / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    for entry in manifest['files']:
        if entry['name'] == path.name:
            entry['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest))
    assert len(sealed.collect(tmp_path, '2026-12-23', 'trial_score_delta', 'trial_score')[0]) == 1
    path.write_text('{}')
    rows, _, rejected = sealed.collect(tmp_path, '2026-12-23', 'trial_score_delta', 'trial_score')
    assert not rows and rejected


def test_removed_delta_restores_engine_precision_and_evidence_is_complete(tmp_path, monkeypatch):
    setup_race(tmp_path, monkeypatch)
    _, _, blob = sealed._candidates(None)['1'][0]
    logic = json.loads(blob)
    logic['race_analysis']['race_class'] = 'C5'
    for n, raw, delta in (('1', 61.5569, 0), ('2', 64.0002, 2.4433), ('3', 70, 0)):   # 64.0002 − 2.4433 浮點會大過 61.5569
        logic['horses'][n]['python_auto'].update(ability_score_raw=raw, trial_score_delta=delta)
    monkeypatch.setattr(sealed, '_candidates', lambda *a: {'1': [(1, 2, json.dumps(logic).encode())]})
    rows, _, _ = sealed.collect(tmp_path, '', 'trial_score_delta', 'trial_score')
    assert rows[0][0]['picks'] == [3, 2, 1] and rows[0][1]['picks'] == [3, 1, 2]
    test = replace(next(t for t in tracker.FORWARD_TESTS if t.key == 'trial_score_post_live'), minimum=1)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    out, state = tmp_path / 'out', {}
    tracker.judge_ready(state, root=tmp_path, run_cmd=None, harness=tmp_path, python='python', out_dir=out, stamp=lambda: 'now')
    judged = state[tracker.STATE_KEY]['judged'][test.key]
    assert judged['class_5']['races'] == 1
    assert {str(p) for p in tracker.evidence_paths(out, test)} == set(judged['evidence'])


def test_verdict_is_not_frozen_when_evidence_cannot_be_sealed(tmp_path, monkeypatch):
    setup_race(tmp_path, monkeypatch)
    test = replace(next(t for t in tracker.FORWARD_TESTS if t.key == 'trial_score_post_live'), minimum=1)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    state, real = {}, Path.write_text
    kwargs = dict(root=tmp_path, run_cmd=None, harness=tmp_path, python='python', out_dir=tmp_path / 'out', stamp=lambda: 'now')

    def broken(self, *a, **k):
        if self.name == '.complete':
            raise OSError('disk')
        return real(self, *a, **k)
    monkeypatch.setattr(Path, 'write_text', broken)
    assert '唔判' in tracker.judge_ready(state, **kwargs)[0]
    monkeypatch.setattr(Path, 'write_text', real)
    assert tracker.judge_ready(state, **kwargs) and test.key in state[tracker.STATE_KEY]['judged']
