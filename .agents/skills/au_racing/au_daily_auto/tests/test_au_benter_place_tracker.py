"""Independent place forward scoring and leakage counterexamples."""
import datetime
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import au_forward_tracker as tracker


def test_forward_reads_ledger_not_preview(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    for name in ('AU_Benter_Stage2.jsonl', 'AU_Benter_Stage2_Results.jsonl'):
        (tmp_path / name).write_text('', encoding='utf-8')
    (tmp_path / 'AU_Benter_Preview.json').write_text('invalid preview', encoding='utf-8')
    opened = []
    original = Path.open

    def record_open(path, *args, **kwargs):
        opened.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'open', record_open)
    tracker._benter_progress(tmp_path, 60)
    tracker._benter_place_progress(tmp_path, 60, 'sb_place_early')
    assert {p.name for p in opened} >= {'AU_Benter_Stage2.jsonl', 'AU_Benter_Stage2_Results.jsonl'}
    assert all('preview' not in p.name.lower() for p in opened)


def fixture_rows(tmp_path, monkeypatch, count=60):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    evidence = tmp_path / 'evidence'
    evidence.write_bytes(b'evidence')
    digest = hashlib.sha256(b'evidence').hexdigest()
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    (snap / 'manifest.json').write_bytes(b'evidence')
    csv = b'race_number,horse_number,horse_name,ability_score\n' + b''.join(f'1,{i},{name},1\n'.encode() for i, name in enumerate('abcde', 1))
    (snap / 'Race_1_Auto_Scoring.csv').write_bytes(csv)
    csv_hash = hashlib.sha256(csv).hexdigest()
    predictions, results = [], []
    for i in range(count):
        day = datetime.date(2026, 12, 18) + datetime.timedelta(days=i)
        day_snap = tmp_path / f'snapshot-{day}'
        day_snap.mkdir()
        manifest = json.dumps({'created_at': f'{day}T09:00:00+11:00'}).encode()
        (day_snap / 'manifest.json').write_bytes(manifest)
        (day_snap / 'Race_1_Auto_Scoring.csv').write_bytes(csv)
        cat = json.dumps({'type': 'WIN', 'venue': 'Venue', 'name': 'R1 test',
                          'start': f'{day}T14:00:00+11:00'}).encode() + b'\n'
        cat_path = tmp_path / f'catalogue-{day}.jsonl'
        cat_path.write_bytes(cat)
        key = {'day': day.isoformat(), 'meeting': str(day), 'race': 1, 'arm': 'sb_place_early'}
        odds = tmp_path / f'odds-{day}.json'
        snapshot = {'captured_at': f'{day}T10:00:00+11:00', 'races': {'1': {str(i): {'Sportsbet-FixedPlace': 2.5} for i in range(1, 6)}}}
        raw = json.dumps({'date': str(day), 'venue': 'Venue', 'snapshots': [snapshot]}).encode()
        odds.write_bytes(raw)
        odds_hash = hashlib.sha256(raw).hexdigest()
        snapshot_hash = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
        pi = {'a': .4, 'b': .4, 'c': .4, 'd': .4, 'e': .4}
        predictions.append({**key, 'k': 2, 'f': dict(pi), 'pi': pi, 'p': dict(pi), 'protocol': 'benter-place-v1', 'code_version': 'place-code-v2',
            'coefficients': {'alpha': 0, 'beta': 1, 'version': 'warmup', 'fit_until': (day - datetime.timedelta(days=1)).isoformat()},
            'params': {'fit_until': (day - datetime.timedelta(days=1)).isoformat()},
            'snapshot': str(day_snap), 'snapshot_sha256': {'manifest.json': hashlib.sha256(manifest).hexdigest(), 'Race_1_Auto_Scoring.csv': csv_hash},
            'snapshot_created_at': f'{day}T09:00:00+11:00',
            'odds_file_sha256': odds_hash, 'sb_snapshot_sha256': snapshot_hash,
            'source': {'odds_path': str(odds), 'odds_sha256': odds_hash, 'odds_file_sha256': odds_hash, 'odds_file_bytes': len(raw), 'sb_snapshot_sha256': snapshot_hash, 'prices': {n: 2.5 for n in 'abcde'}, 'race_start': f'{day}T14:00:00+11:00', 'captured_at': f'{day}T10:00:00+11:00', 'catalogue_path': str(cat_path), 'catalogue_sha256': hashlib.sha256(cat).hexdigest(), 'catalogue_bytes': len(cat)}})
        results.append({**key, 'k': 2, 'status': 'matched', 'placed': ['a', 'b']})
    return predictions, results


def write(tmp_path, predictions, results):
    for name, rows in [('AU_Benter_Stage2.jsonl', predictions), ('AU_Benter_Stage2_Results.jsonl', results)]:
        (tmp_path / name).write_text(''.join(json.dumps(row) + '\n' for row in rows))


@pytest.mark.parametrize('fault', ['manifest', 'start'])
def test_sb_rejects_forged_chronology_and_start(tmp_path, monkeypatch, fault):
    pred, res = fixture_rows(tmp_path, monkeypatch, 1)
    row = pred[0]
    if fault == 'manifest':
        raw = json.dumps({'created_at': row['day'] + 'T11:00:00+11:00'}).encode()
        (Path(row['snapshot']) / 'manifest.json').write_bytes(raw)
        row['snapshot_sha256']['manifest.json'] = hashlib.sha256(raw).hexdigest()
    else:
        row['source']['race_start'] = row['day'] + 'T15:00:00+11:00'
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 1, 'sb_place_early')
    assert got['rejected_evidence'] == 1 and got['verdict'] is None


def test_warmup_no_pass_and_idempotent_alert(tmp_path, monkeypatch, capsys):
    pred, res = fixture_rows(tmp_path, monkeypatch)
    write(tmp_path, pred, res)
    monkeypatch.setattr(tracker, '_forward_board', lambda: type('B', (), {
        'row': staticmethod(lambda *a, **kw: kw), 'publish': staticmethod(lambda *a, **kw: None)})())
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'benter_place_sb_early_v2')
    pushed = []
    push = lambda text: (pushed.append(text), True)[1]
    got = tracker.check(work_dir=tmp_path, push=push, tests=(test,))[test.key]
    verdict = tmp_path / 'au-benter-place-sb_place_early-v2-verdict.json'
    before = verdict.read_bytes()
    again = tracker.check(work_dir=tmp_path, push=push, tests=(test,))[test.key]
    assert got['count'] == 60 and got['verdict'] == 'FAIL'
    assert again['verdict'] == 'FAIL' and len(pushed) == 1 and verdict.read_bytes() == before
    assert "forward 總板寫唔到" not in capsys.readouterr().err


@pytest.mark.parametrize('fault', ['k', 'params_same_day', 'fit_same_day'])
def test_reject_mismatched_k_and_same_day_training(tmp_path, monkeypatch, fault):
    pred, res = fixture_rows(tmp_path, monkeypatch, 1)
    if fault == 'k':
        res[0]['k'] = 3
    elif fault == 'params_same_day':
        pred[0]['params']['fit_until'] = pred[0]['day']
    else:
        pred[0]['coefficients']['fit_until'] = pred[0]['day']
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 1, 'sb_place_early')
    assert got['count'] == 0 and not got['ready'] and got['verdict'] is None


@pytest.mark.parametrize('arm', ['bf_place_t10', 'sb_place_early'])
def test_both_arms_can_pass_independently(tmp_path, monkeypatch, arm):
    import au_benter_stage2 as stage2
    pred, res = fixture_rows(tmp_path, monkeypatch)
    for row, result in zip(pred, res):
        row['arm'] = result['arm'] = arm
        row['f'] = {'a': .7, 'b': .7, 'c': .2, 'd': .2, 'e': .2}
        row['coefficients'] = {'alpha': 1, 'beta': 1, 'version': 'mle',
                               'fit_until': row['params']['fit_until']}
        row['p'] = stage2.place_combine(row['f'], row['pi'], 1, 1, 2)
        if arm == 'bf_place_t10':
            odds = str(tmp_path / 'evidence')
            digest = hashlib.sha256(b'evidence').hexdigest()
            start = datetime.datetime.fromisoformat(row['day'] + 'T14:00:00+11:00')
            row['source'] = {'snapshots_path': odds, 'snapshots_bytes': 8, 'snapshots_sha256': digest,
                             'catalogue_path': odds, 'catalogue_bytes': 8, 'catalogue_sha256': digest,
                             'start': start.isoformat(), 'ts': (start - datetime.timedelta(minutes=10)).timestamp() * 1000,
                             'k': 2}
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 60, arm)
    assert got['count'] == 60 and got['verdict'] == 'PASS'


def test_warmup_deviation_and_missing_fit_are_not_pass(tmp_path, monkeypatch):
    pred, res = fixture_rows(tmp_path, monkeypatch, 1)
    pred[0]['p']['a'] += 9e-10
    pred[0]['p']['c'] -= 9e-10
    write(tmp_path, pred, res)
    assert tracker._benter_place_progress(tmp_path, 1, 'sb_place_early')['verdict'] != 'PASS'
    pred[0]['coefficients']['fit_until'] = None
    write(tmp_path, pred, res)
    assert tracker._benter_place_progress(tmp_path, 1, 'sb_place_early')['count'] == 0


def test_mixed_versions_do_not_decide(tmp_path, monkeypatch):
    pred, res = fixture_rows(tmp_path, monkeypatch, 2)
    pred[1]['protocol'] = 'benter-place-v2'
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')
    assert got['error'] == 'mixed_versions' and not got['done'] and not got['ready']


def test_warmup_mle_and_refits_are_one_protocol(tmp_path, monkeypatch):
    import au_benter_stage2 as stage2
    pred, res = fixture_rows(tmp_path, monkeypatch)
    for i, row in enumerate(pred[20:], 20):
        alpha = 1 + (i // 7) * .1
        row['coefficients'].update(alpha=alpha, beta=1, version=f'mle-{i // 7}')
        row['p'] = stage2.place_combine(row['f'], row['pi'], alpha, 1, 2)
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 60, 'sb_place_early')
    assert got['count'] == 60 and got['done'] and got['verdict'] == 'FAIL' and not got['error']


@pytest.mark.parametrize('offset', [9e-10, -9e-10])
def test_score_recomputed_not_sealed_probabilities(tmp_path, monkeypatch, offset):
    import au_benter_stage2 as stage2
    pred, res = fixture_rows(tmp_path, monkeypatch)
    for row in pred:
        row['coefficients'].update(alpha=1, beta=1, version='mle')
        row['p'] = stage2.place_combine(row['f'], row['pi'], 1, 1, 2)
        row['p']['a'] += offset
        row['p']['c'] -= offset
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 60, 'sb_place_early')
    assert got['count'] == 60 and got['verdict'] == 'FAIL'


def test_probability_mismatch_is_settle_error(tmp_path, monkeypatch):
    pred, res = fixture_rows(tmp_path, monkeypatch, 1)
    pred[0]['p']['a'] += 2e-9
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 1, 'sb_place_early')
    assert got['error'] == 'settle_error' and not got['done'] and got['count'] == 0


@pytest.mark.parametrize('remaining', [0, 1])
def test_frozen_verdict_evidence_removed_alerts(tmp_path, monkeypatch, remaining, capsys):
    import au_benter_stage2 as stage2
    pred, res = fixture_rows(tmp_path, monkeypatch, 2)
    for row in pred:
        row['f'] = {'a': .7, 'b': .7, 'c': .2, 'd': .2, 'e': .2}
        row['coefficients'] = {'alpha': 1, 'beta': 1, 'version': 'mle',
                               'fit_until': row['params']['fit_until']}
        row['p'] = stage2.place_combine(row['f'], row['pi'], 1, 1, 2)
    write(tmp_path, pred, res)
    assert tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')['verdict'] == 'PASS'
    write(tmp_path, pred[:remaining], res[:remaining])
    monkeypatch.setattr(tracker, '_forward_board', lambda: type('B', (), {
        'row': staticmethod(lambda *a, **kw: kw), 'publish': staticmethod(lambda *a, **kw: None)})())
    import dataclasses   # 凍結嗰陣係 2 日，登記嘅 minimum 都要一致先核對到證據
    test = dataclasses.replace(next(t for t in tracker.FORWARD_TESTS if t.key == 'benter_place_sb_early_v2'), minimum=2)
    pushed = []
    push = lambda msg: (pushed.append(msg), True)[1]
    got = tracker.check(work_dir=tmp_path, push=push, tests=(test,))[test.key]
    tracker.check(work_dir=tmp_path, push=push, tests=(test,))
    assert got['error'] == 'evidence_missing' and got['verdict'] is None and len(pushed) == 1
    assert "forward 總板寫唔到" not in capsys.readouterr().err



def test_missing_or_mixed_code_version(tmp_path, monkeypatch):
    pred, res = fixture_rows(tmp_path, monkeypatch, 2)
    del pred[0]['code_version']
    write(tmp_path, pred, res)
    assert tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')['count'] == 1
    other = tmp_path / 'mixed'
    other.mkdir()
    pred, res = fixture_rows(other, monkeypatch, 2)
    pred[1]['code_version'] = 'place-code-v1'
    write(other, pred, res)
    assert tracker._benter_place_progress(other, 2, 'sb_place_early')['count'] == 1

@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    '審計 2026-12-26 第 1 項（docs/plans/2026-12-26-audit-haubenter.md）：入位 arm 驗證失敗嘅行靜靜唔計，'
    '剩低嘅行照凍結判決。改動會郁 forward 判決規則，要 Kelvin 批先改；改咗之後呢條會轉綠，strict 會提你拆 xfail。'))
def test_audit1_place_invalid_row_does_not_silently_freeze(tmp_path, monkeypatch):
    pred, res = fixture_rows(tmp_path, monkeypatch, 2)
    pred[0]['params']['fit_until'] = pred[0]['day']   # 同日訓練：壞行
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 1, 'sb_place_early')
    # 現狀：count=1、done=True、error=""、rejected_evidence=0 —— 壞行冇留低任何痕跡
    assert got['error'] and not got['done']


def _win_fixture(tmp_path, monkeypatch, count):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    evidence = tmp_path / 'evidence'
    evidence.write_bytes(b'evidence')
    digest = hashlib.sha256(b'evidence').hexdigest()
    pred, res = [], []
    for i in range(count):
        day = datetime.date(2026, 12, 18) + datetime.timedelta(days=i)
        snap = tmp_path / f'win-snapshot-{day}'
        snap.mkdir()
        (snap / 'manifest.json').write_bytes(b'evidence')
        start = datetime.datetime.fromisoformat(f'{day}T14:00:00+11:00')
        key = {'day': day.isoformat(), 'meeting': str(day), 'race': 1}
        pi = {'a': .5, 'b': .5}
        pred.append({**key, 'arm': 'bf_t10', 'f': dict(pi), 'pi': pi, 'p': dict(pi),
                     'coefficients': {'alpha': 0, 'beta': 1, 'version': 'warmup'},
                     'snapshot': str(snap), 'snapshot_sha256': {'manifest.json': digest},
                     'snapshot_created_at': f'{day}T09:00:00+11:00',
                     'source': {'snapshots_path': str(evidence), 'snapshots_bytes': 8, 'snapshots_sha256': digest,
                                'catalogue_path': str(evidence), 'catalogue_bytes': 8, 'catalogue_sha256': digest,
                                'start': start.isoformat(),
                                'ts': (start - datetime.timedelta(minutes=10)).timestamp() * 1000}})
        res.append({**key, 'status': 'matched', 'winner': 'a'})
    return pred, res


def test_audit4_win_fixture_freezes(tmp_path, monkeypatch):
    """前提：WIN fixture 本身有效（唔係 xfail，確保下面嗰條紅係因為缺證據核對，唔係 fixture 壞）。"""
    pred, res = _win_fixture(tmp_path, monkeypatch, 2)
    write(tmp_path, pred, res)
    got = tracker._benter_progress(tmp_path, 2, 'bf_t10')
    assert got['count'] == 2 and got['done'] and not got['error'] and got['rejected_evidence'] == 0


@pytest.mark.parametrize('change', ['removed', 'winner'])
def test_audit4_win_frozen_verdict_detects_removed_evidence(tmp_path, monkeypatch, change):
    pred, res = _win_fixture(tmp_path, monkeypatch, 2)
    write(tmp_path, pred, res)
    assert tracker._benter_progress(tmp_path, 2, 'bf_t10')['done']
    assert tracker._benter_progress(tmp_path, 2, 'bf_t10')['done']
    if change == 'removed':
        write(tmp_path, pred[:1], res[:1])
    else:
        res[0]['winner'] = 'b'
        write(tmp_path, pred, res)
    got = tracker._benter_progress(tmp_path, 2, 'bf_t10')
    assert got['error'] == 'evidence_missing' and got['verdict'] is None


def test_win_missing_evidence_does_not_send_ready_after_failed_notification(tmp_path, monkeypatch):
    from dataclasses import replace
    test = replace(next(t for t in tracker.FORWARD_TESTS if t.kind == 'benter_stage2'), minimum=2)
    pred, res = _win_fixture(tmp_path, monkeypatch, 2)
    write(tmp_path, pred, res)
    assert tracker.check(work_dir=tmp_path, push=lambda text: False, tests=(test,))[test.key]['ready']
    res[0]['winner'] = 'b'
    write(tmp_path, pred, res)
    pushed = []
    got = tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text) or True), tests=(test,))[test.key]
    assert got['error'] == 'evidence_missing' and not got['ready'] and not got['done']
    assert len(pushed) == 1 and '證據缺失' in pushed[0]
    res[0]['winner'] = 'a'
    write(tmp_path, pred, res)
    got = tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text) or True), tests=(test,))[test.key]
    assert got['ready'] and got['done'] and len(pushed) == 2 and '測試夠數' in pushed[-1]


@pytest.mark.parametrize('fault', ['file', 'captured_at', 'price', 'snapshot_hash'])
def test_sb_v2_rechecks_original_quote(tmp_path, monkeypatch, fault):
    pred, res = fixture_rows(tmp_path, monkeypatch, 1)
    if fault == 'file':
        Path(pred[0]['source']['odds_path']).write_text('{}')
    elif fault == 'captured_at':
        pred[0]['source']['captured_at'] = pred[0]['day'] + 'T10:01:00+11:00'
    elif fault == 'price':
        pred[0]['source']['prices']['a'] = 3
    else:
        pred[0]['sb_snapshot_sha256'] = '0' * 64
    write(tmp_path, pred, res)
    got = tracker._benter_place_progress(tmp_path, 1, 'sb_place_early')
    assert got['error'] == 'settle_error' and got['count'] == 0 and not got['done']

@pytest.mark.parametrize('kind', ['win', 'place'])
def test_concurrent_verdict_creation_is_not_missing_evidence(tmp_path, monkeypatch, kind):
    if kind == 'win':
        pred, res = _win_fixture(tmp_path, monkeypatch, 2)
        run = lambda: tracker._benter_progress(tmp_path, 2, 'bf_t10')
    else:
        pred, res = fixture_rows(tmp_path, monkeypatch, 2)
        run = lambda: tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')
    write(tmp_path, pred, res)
    expected = run()
    assert expected['done'] and not expected['error']
    verdict = next(tmp_path.glob('*-verdict.json'))
    saved = verdict.read_bytes()
    verdict.unlink()
    import os
    original = os.link   # 共用核心用 os.link 寫檔：啱啱寫之前畀另一個 run 搶先

    def concurrent(src, dst, *args, **kwargs):
        if Path(dst) == verdict:
            verdict.write_bytes(saved)
        return original(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, 'link', concurrent)
    got = run()
    assert got['error'] == 'verdict_conflict' and not got['done']
    monkeypatch.setattr(os, 'link', original)
    again = run()
    assert again['done'] and not again['error'] and again['verdict'] == expected['verdict']


def test_win_frozen_evidence_allows_late_race_but_detects_loss(tmp_path, monkeypatch):
    pred, res = _win_fixture(tmp_path, monkeypatch, 1)
    write(tmp_path, pred, res)
    first = tracker._benter_progress(tmp_path, 1, 'bf_t10')
    verdict = tmp_path / 'au-benter-stage2-bf_t10-verdict.json'
    frozen = verdict.read_bytes()
    pred.append({**pred[0], 'race': 2})
    res.append({**res[0], 'race': 2})
    write(tmp_path, pred, res)
    for _ in range(2):
        got = tracker._benter_progress(tmp_path, 1, 'bf_t10')
        assert got['done'] and got['verdict'] == first['verdict'] and not got['error']
        assert verdict.read_bytes() == frozen
    write(tmp_path, pred[1:], res[1:])
    assert tracker._benter_progress(tmp_path, 1, 'bf_t10')['error'] == 'evidence_missing'


@pytest.mark.parametrize('late', ['valid_same_day', 'rejected_new_row'])
def test_place_frozen_evidence_allows_late_rows_but_detects_loss(tmp_path, monkeypatch, late):
    """同獨贏一樣：只核對原本入選證據仲喺度；凍結後遲到嘅資料唔推翻判決，另外註明。"""
    pred, res = fixture_rows(tmp_path, monkeypatch, 2)
    write(tmp_path, pred, res)
    first = tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')
    assert first['done'] and first['verdict'] and not first['error']
    verdict = tmp_path / 'au-benter-place-sb_place_early-v2-verdict.json'
    frozen = verdict.read_bytes()
    extra = {**pred[0], 'meeting': pred[0]['meeting'] + ' Late'}   # 同一入選日另一個馬場
    if late == 'rejected_new_row':
        extra['source'] = {**extra['source'], 'odds_sha256': '0' * 64}
    pred.append(extra)
    res.append({**res[0], 'meeting': extra['meeting']})
    write(tmp_path, pred, res)
    for _ in range(2):
        got = tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')
        assert got['done'] and got['verdict'] == first['verdict'] and not got['error']
        assert got['ready'] and verdict.read_bytes() == frozen
        if late == 'valid_same_day':
            assert got['late_evidence'] == 1 and got['rejected_evidence'] == 0
        else:
            assert got['late_issues'] == 1 and got['late_evidence'] == 0
    write(tmp_path, pred[1:], res[1:])
    got = tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')
    assert got['error'] == 'evidence_missing' and not got['done'] and got['verdict'] is None


def test_win_frozen_late_same_day_row_is_noted(tmp_path, monkeypatch):
    pred, res = _win_fixture(tmp_path, monkeypatch, 1)
    write(tmp_path, pred, res)
    assert tracker._benter_progress(tmp_path, 1, 'bf_t10')['late_evidence'] == 0
    pred.append({**pred[0], 'race': 2})
    res.append({**res[0], 'race': 2})
    write(tmp_path, pred, res)
    got = tracker._benter_progress(tmp_path, 1, 'bf_t10')
    assert got['done'] and not got['error'] and got['late_evidence'] == 1


def test_win_frozen_evidence_rejects_empty_hash_list(tmp_path, monkeypatch):
    pred, res = _win_fixture(tmp_path, monkeypatch, 1)
    write(tmp_path, pred, res)
    assert tracker._benter_progress(tmp_path, 1, 'bf_t10')['done']
    verdict = tmp_path / 'au-benter-stage2-bf_t10-verdict.json'
    data = json.loads(verdict.read_text())
    data['evidence'][pred[0]['day']] = []
    verdict.write_text(json.dumps(data))
    write(tmp_path, [], [])
    got = tracker._benter_progress(tmp_path, 1, 'bf_t10')
    assert got['error'] == 'frozen_invalid' and not got['done'] and got['verdict'] is None   # 空摘要 = 凍結檔殘缺
