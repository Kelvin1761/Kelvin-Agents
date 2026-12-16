"""Independent place forward scoring and leakage counterexamples."""
import datetime
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import au_forward_tracker as tracker


def fixture_rows(tmp_path, monkeypatch, count=60):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    evidence = tmp_path / 'evidence'
    evidence.write_bytes(b'evidence')
    digest = hashlib.sha256(b'evidence').hexdigest()
    snap = tmp_path / 'snapshot'
    snap.mkdir()
    (snap / 'manifest.json').write_bytes(b'evidence')
    predictions, results = [], []
    for i in range(count):
        day = datetime.date(2026, 1, 2) + datetime.timedelta(days=i)
        key = {'day': day.isoformat(), 'meeting': str(day), 'race': 1, 'arm': 'sb_place_early'}
        pi = {'a': .4, 'b': .4, 'c': .4, 'd': .4, 'e': .4}
        predictions.append({**key, 'k': 2, 'f': dict(pi), 'pi': pi, 'p': dict(pi), 'protocol': 'benter-place-v1', 'code_version': 'place-code-v1',
            'coefficients': {'alpha': 0, 'beta': 1, 'version': 'warmup', 'fit_until': (day - datetime.timedelta(days=1)).isoformat()},
            'params': {'fit_until': (day - datetime.timedelta(days=1)).isoformat()},
            'snapshot': str(snap), 'snapshot_sha256': {'manifest.json': digest},
            'snapshot_created_at': f'{day}T09:00:00+11:00',
            'source': {'odds_path': str(evidence), 'odds_sha256': digest, 'captured_at': f'{day}T10:00:00+11:00'}})
        results.append({**key, 'k': 2, 'status': 'matched', 'placed': ['a', 'b']})
    return predictions, results


def write(tmp_path, predictions, results):
    for name, rows in [('AU_Benter_Stage2.jsonl', predictions), ('AU_Benter_Stage2_Results.jsonl', results)]:
        (tmp_path / name).write_text(''.join(json.dumps(row) + '\n' for row in rows))


def test_warmup_no_pass_and_idempotent_alert(tmp_path, monkeypatch):
    pred, res = fixture_rows(tmp_path, monkeypatch)
    write(tmp_path, pred, res)
    monkeypatch.setattr(tracker, '_forward_board', lambda: type('B', (), {
        'row': staticmethod(lambda *a, **kw: kw), 'publish': staticmethod(lambda *a: None)})())
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'benter_place_sb_early')
    pushed = []
    push = lambda text: (pushed.append(text), True)[1]
    got = tracker.check(work_dir=tmp_path, push=push, tests=(test,))[test.key]
    verdict = tmp_path / 'au-benter-place-sb_place_early-verdict.json'
    before = verdict.read_bytes()
    again = tracker.check(work_dir=tmp_path, push=push, tests=(test,))[test.key]
    assert got['count'] == 60 and got['verdict'] == 'FAIL'
    assert again['verdict'] == 'FAIL' and len(pushed) == 1 and verdict.read_bytes() == before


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
            odds = row['source']['odds_path']
            digest = row['source']['odds_sha256']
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
def test_frozen_verdict_evidence_removed_alerts(tmp_path, monkeypatch, remaining):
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
        'row': staticmethod(lambda *a, **kw: kw), 'publish': staticmethod(lambda *a: None)})())
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'benter_place_sb_early')
    pushed = []
    push = lambda msg: (pushed.append(msg), True)[1]
    got = tracker.check(work_dir=tmp_path, push=push, tests=(test,))[test.key]
    tracker.check(work_dir=tmp_path, push=push, tests=(test,))
    assert got['error'] == 'evidence_missing' and got['verdict'] is None and len(pushed) == 1



def test_missing_or_mixed_code_version(tmp_path, monkeypatch):
    pred, res = fixture_rows(tmp_path, monkeypatch, 2)
    del pred[0]['code_version']
    write(tmp_path, pred, res)
    assert tracker._benter_place_progress(tmp_path, 2, 'sb_place_early')['count'] == 1
    other = tmp_path / 'mixed'
    other.mkdir()
    pred, res = fixture_rows(other, monkeypatch, 2)
    pred[1]['code_version'] = 'place-code-v2'
    write(other, pred, res)
    assert tracker._benter_place_progress(other, 2, 'sb_place_early')['error'] == 'mixed_versions'
