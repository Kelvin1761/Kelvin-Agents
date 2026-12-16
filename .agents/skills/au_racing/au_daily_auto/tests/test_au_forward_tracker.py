"""AU forward 追蹤表：每個測試第一次夠數推一次 Telegram，之後唔重覆；讀唔到唔當夠數。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import au_forward_tracker as tracker  # noqa: E402

FILE_TEST = tracker.ForwardTest("t_file", "檔案測試", "EXP-X", "status_file", 10, "場", "做嘢",
                                status_file="x.json")
S2_TEST = tracker.ForwardTest("t_s2", "S2", "EXP-Y", "s2_status", 41, "賽日", "evaluate")


def _write(work: Path, races: int, **extra) -> None:
    work.mkdir(parents=True, exist_ok=True)
    (work / "x.json").write_text(json.dumps({"races_collected": races, "config": {"target_races": 10}, **extra}))


def test_pushes_once_when_ready(tmp_path: Path) -> None:
    pushed = []
    _write(tmp_path, 9)
    tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text), True)[1], tests=(FILE_TEST,))
    assert pushed == []
    _write(tmp_path, 10)
    tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text), True)[1], tests=(FILE_TEST,))
    tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text), True)[1], tests=(FILE_TEST,))
    assert len(pushed) == 1 and "10/10 場" in pushed[0] and "EXP-X" in pushed[0]


def test_missing_status_is_an_error_not_ready(tmp_path: Path) -> None:
    pushed = []
    report = tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text), True)[1], tests=(FILE_TEST,))
    assert pushed == [] and report["t_file"]["error"]


def test_s2_status_output_is_parsed(tmp_path: Path) -> None:
    pushed = []
    def run(_cmd):
        return 0, "forward days with snapshot + results: 41 / 41 needed\nalready evaluated: False\n"
    report = tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text), True)[1], run=run, tests=(S2_TEST,))
    assert report["t_s2"]["ready"] and len(pushed) == 1 and "41/41 賽日" in pushed[0]


def test_s2_not_ready_below_minimum(tmp_path: Path) -> None:
    pushed = []
    def run(_cmd):
        return 0, "forward days with snapshot + results: 15 / 41 needed\nalready evaluated: False\n"
    tracker.check(work_dir=tmp_path, push=lambda text: (pushed.append(text), True)[1], run=run, tests=(S2_TEST,))
    assert pushed == []


def test_registry_covers_known_forward_tests() -> None:
    experiments = " ".join(t.experiment for t in tracker.FORWARD_TESTS)
    for exp in ("EXP-20260927-02", "EXP-20261009-05", "EXP-20261016-03", "EXP-20261101-30", "EXP-20261102-08",
                "EXP-20261102-12", "EXP-20261116-20"):
        assert exp in experiments


def test_failed_delivery_retries_then_marks_notified(tmp_path):
    _write(tmp_path, 10)
    attempts = []
    def push(text):
        attempts.append(text)
        return len(attempts) > 1
    for _ in range(3):
        tracker.check(work_dir=tmp_path, push=push, tests=(FILE_TEST,))
    assert len(attempts) == 2
    state = json.loads((tmp_path / tracker.STATE_FILE).read_text())
    assert 't_file' in state['notified']


def test_fit_calibration_timeout_is_isolated(tmp_path):
    import subprocess
    def boom(cmd):
        if "au_fit_calibration_forward.py" in " ".join(map(str, cmd)):
            raise subprocess.TimeoutExpired(cmd, 1)
        return 0, ""
    fit = [t for t in tracker.FORWARD_TESTS if t.kind == "fit_calibration"][0]
    got = tracker.progress(fit, work_dir=tmp_path, run=boom)
    assert got["error"].startswith("fit calibration TimeoutExpired") and not got["ready"]


def _evidence(tmp_path):
    import hashlib
    snap = tmp_path / 'snapshot'
    snap.mkdir(exist_ok=True)
    (snap / 'manifest.json').write_bytes(b'evidence')
    digest = hashlib.sha256(b'evidence').hexdigest()
    odds = tmp_path / 'odds.json'
    odds.write_bytes(b'evidence')
    return str(snap), str(odds), digest


def test_benter_settled_days_and_one_notification(tmp_path, monkeypatch):
    import datetime
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    monkeypatch.setattr(tracker, '_forward_board', lambda: type('Board', (), {
        'row': staticmethod(lambda *a, **kw: {}), 'publish': staticmethod(lambda *a: None)})())
    snapshot, evidence, digest = _evidence(tmp_path)
    pred, res = [], []
    for i in range(60):
        day = (datetime.date(2026, 1, 1) + datetime.timedelta(days=i)).isoformat()
        key = {'day': day, 'meeting': day + ' Venue', 'race': 1}
        pred.append({**key, 'arm': 'bf_t10', 'f': {'a': .7, 'b': .3}, 'pi': {'a': .5, 'b': .5},
                     'p': {'a': .7, 'b': .3}, 'coefficients': {'alpha': 1, 'beta': 1},
                     'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest}, 'snapshot_created_at': day + 'T09:00:00+11:00',
                     'source': {'snapshots_path': evidence, 'snapshots_bytes': 8, 'snapshots_sha256': digest, 'catalogue_path': evidence, 'catalogue_bytes': 8, 'catalogue_sha256': digest, 'start': day + 'T14:00:00+11:00',
                                'ts': datetime.datetime.fromisoformat(day + 'T13:50:00+11:00').timestamp() * 1000}})
        res.append({**key, 'winner': 'a', 'status': 'matched'})
    def write(name, rows):
        (tmp_path / name).write_text(''.join(json.dumps(r) + '\n' for r in rows))
    write('AU_Benter_Stage2.jsonl', pred)
    write('AU_Benter_Stage2_Results.jsonl', res[:59] + [{**res[0], 'arm': 'sb_place_early'}])
    item = next(t for t in tracker.FORWARD_TESTS if t.key == 'benter_stage2')
    pushed = []
    push = lambda text: (pushed.append(text), True)[1]
    assert tracker.check(work_dir=tmp_path, push=push, tests=(item,))[item.key]['count'] == 59
    assert not pushed
    write('AU_Benter_Stage2_Results.jsonl', res)
    result = tracker.check(work_dir=tmp_path, push=push, tests=(item,))[item.key]
    tracker.check(work_dir=tmp_path, push=push, tests=(item,))
    assert result['count'] == 60 and result['verdict'] == 'PASS' and len(pushed) == 1


def test_benter_arms_require_evidence_and_are_independent(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    snapshot, evidence, digest = _evidence(tmp_path)
    key = {'day': '2026-12-16', 'meeting': 'm', 'race': 1}
    base = {**key, 'f': {'a': .7, 'b': .3}, 'pi': {'a': .5, 'b': .5},
            'p': {'a': .7, 'b': .3}, 'coefficients': {'alpha': 1, 'beta': 1},
            'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest}, 'snapshot_created_at': '2026-12-16T09:00:00+11:00'}
    rows = [{**base, 'arm': 'bf_t10', 'source': {'ts': 100}},
            {**base, 'arm': 'sb_early', 'source': {'odds_path': evidence, 'odds_sha256': digest, 'captured_at': '2026-12-16T10:00:00+11:00'}}]
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    (tmp_path / 'AU_Benter_Stage2_Results.jsonl').write_text(json.dumps({**key, 'winner': 'a', 'status': 'matched'}) + '\n')
    assert tracker._benter_progress(tmp_path, 1, 'bf_t10')['count'] == 0
    assert tracker._benter_progress(tmp_path, 1, 'sb_early')['verdict'] == 'PASS'
    assert not (tmp_path / 'au-benter-stage2-bf_t10-verdict.json').exists()


def test_benter_rejects_invalid_source_times(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    snapshot, evidence, digest = _evidence(tmp_path)
    key = {'day': '2026-12-16', 'meeting': 'm', 'race': 1}
    base = {**key, 'f': {'a': .7, 'b': .3}, 'pi': {'a': .5, 'b': .5},
            'p': {'a': .7, 'b': .3}, 'coefficients': {'alpha': 1, 'beta': 1},
            'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest},
            'snapshot_created_at': '2026-12-16T09:00:00+11:00'}
    rows = [{**base, 'arm': 'bf_t10', 'source': {'snapshots_path': evidence, 'snapshots_bytes': 8, 'snapshots_sha256': digest, 'catalogue_path': evidence, 'catalogue_bytes': 8, 'catalogue_sha256': digest,
             'start': '2026-12-16T14:00:00+11:00', 'ts': 1000}},
            {**base, 'arm': 'sb_early', 'source': {'odds_path': evidence, 'odds_sha256': digest,
             'captured_at': '2026-12-16T23:00:00+11:00'}}]
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    (tmp_path / 'AU_Benter_Stage2_Results.jsonl').write_text(json.dumps({**key, 'winner': 'a', 'status': 'matched'}) + '\n')
    for arm in ('bf_t10', 'sb_early'):
        got = tracker._benter_progress(tmp_path, 1, arm)
        assert got['count'] == 0 and got['rejected_evidence'] == 1 and got['verdict'] != 'PASS'
        assert not (tmp_path / f'au-benter-stage2-{arm}-verdict.json').exists()


def test_benter_rejects_sixty_days_fake_hash_and_cutoff(tmp_path, monkeypatch):
    import datetime
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    snapshot, evidence, digest = _evidence(tmp_path)
    predictions, results = [], []
    for i in range(60):
        day = (datetime.date(2026, 1, 1) + datetime.timedelta(days=i)).isoformat()
        key = {'day': day, 'meeting': day + ' Venue', 'race': 1}
        base = {**key, 'f': {'a': .7, 'b': .3}, 'pi': {'a': .5, 'b': .5},
                'p': {'a': .7, 'b': .3}, 'coefficients': {'alpha': 1, 'beta': 1},
                'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest},
                'snapshot_created_at': day + 'T09:00:00+11:00'}
        predictions.append({**base, 'arm': 'sb_early', 'source': {'odds_path': evidence,
                            'odds_sha256': digest, 'captured_at': day + 'T10:30:00+11:00'}})
        predictions.append({**base, 'arm': 'bf_t10', 'source': {'snapshots_path': evidence,
                            'snapshots_bytes': 8, 'snapshots_sha256': 'a' * 64,
                            'catalogue_path': evidence, 'catalogue_bytes': 8, 'catalogue_sha256': digest,
                            'start': day + 'T14:00:00+11:00',
                            'ts': datetime.datetime.fromisoformat(day + 'T13:50:00+11:00').timestamp() * 1000}})
        results.append({**key, 'winner': 'a', 'status': 'matched'})
    for name, rows in [('AU_Benter_Stage2.jsonl', predictions), ('AU_Benter_Stage2_Results.jsonl', results)]:
        (tmp_path / name).write_text(''.join(json.dumps(r) + '\n' for r in rows))
    for arm in ('bf_t10', 'sb_early'):
        got = tracker._benter_progress(tmp_path, 60, arm)
        assert got['count'] == 0 and got['rejected_evidence'] == 60 and not got['ready'] and got['verdict'] != 'PASS'


def test_benter_offline_archive_marks_day_unverifiable(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    snapshot, evidence, digest = _evidence(tmp_path)
    key = {'day': '2026-12-16', 'meeting': 'm', 'race': 1}
    row = {**key, 'arm': 'sb_early', 'snapshot': snapshot,
           'snapshot_sha256': {'manifest.json': digest},
           'snapshot_created_at': '2026-12-16T09:00:00+11:00',
           'source': {'odds_path': '/Volumes/unmounted-test/odds.json', 'odds_sha256': digest,
                      'captured_at': '2026-12-16T10:00:00+11:00'}}
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(json.dumps(row) + '\n')
    (tmp_path / 'AU_Benter_Stage2_Results.jsonl').write_text(json.dumps({**key, 'winner': 'a', 'status': 'matched'}) + '\n')
    got = tracker._benter_progress(tmp_path, 1, 'sb_early')
    assert got['unverifiable'] == ['2026-12-16'] and got['rejected_evidence'] == 0
    assert got['count'] == 0 and not got['ready'] and got['verdict'] is None
