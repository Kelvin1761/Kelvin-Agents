"""AU forward 追蹤表：每個測試第一次夠數推一次 Telegram，之後唔重覆；讀唔到唔當夠數。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import au_forward_tracker as tracker  # noqa: E402

FILE_TEST = tracker.ForwardTest("t_file", "檔案測試", "EXP-X", "status_file", 10, "場", "做嘢",
                                status_file="x.json")
S2_TEST = tracker.ForwardTest("t_s2", "S2", "EXP-Y", "s2_status", 41, "賽日", "evaluate")


def test_refund_frozen_verdicts_are_shown_on_board(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'refund_fav_v1')
    path = tmp_path / test.status_file
    for verdict in ('PASS', 'STOP', '未分到'):
        path.write_text(json.dumps({'races_collected': 1100, 'eligible_days': 32,
                                   'min_days': 30, 'ready': True,
                                   'evaluation': {'verdict': verdict, 'bets': 1000,
                                                  'days': list(range(30))}}))
        item = tracker.progress(test, work_dir=tmp_path)
        assert item['ready'] and item['done'] and item['count'] == 1000
        assert f'判決：{verdict}' in tracker._board_note(test, item)
    path.write_text(json.dumps({'ready': False, 'errors': ['bad settlement'],
                                'evaluation': {'verdict': 'PASS'}}))
    item = tracker.progress(test, work_dir=tmp_path)
    assert item['error'] and not item['ready'] and not item['done']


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


def test_benter_settled_days_and_one_notification(tmp_path, monkeypatch, capsys):
    import datetime
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    monkeypatch.setattr(tracker, '_forward_board', lambda: type('Board', (), {
        'row': staticmethod(lambda *a, **kw: {}), 'publish': staticmethod(lambda *a, **kw: None)})())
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
    assert "forward 總板寫唔到" not in capsys.readouterr().err


def test_benter_arms_require_evidence_and_are_independent(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    snapshot, evidence, digest = _evidence(tmp_path)
    key = {'day': '2026-12-18', 'meeting': 'm', 'race': 1}
    base = {**key, 'f': {'a': .7, 'b': .3}, 'pi': {'a': .5, 'b': .5},
            'p': {'a': .7, 'b': .3}, 'coefficients': {'alpha': 1, 'beta': 1},
            'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest}, 'snapshot_created_at': '2026-12-18T09:00:00+11:00'}
    import hashlib
    snap = Path(snapshot)
    manifest = json.dumps({'created_at': base['snapshot_created_at']}).encode()
    (snap / 'manifest.json').write_bytes(manifest)
    base['snapshot_sha256']['manifest.json'] = hashlib.sha256(manifest).hexdigest()
    base['params'] = {'fit_until': '2026-12-17'}
    base['coefficients']['version'] = 'mle'
    base['coefficients']['fit_until'] = '2026-12-17'
    csv = b'race_number,horse_number,horse_name,ability_score\n1,1,a,1\n1,2,b,1\n'
    (snap / 'Race_1_Auto_Scoring.csv').write_bytes(csv)
    base['snapshot_sha256']['Race_1_Auto_Scoring.csv'] = hashlib.sha256(csv).hexdigest()
    quote = {'captured_at': '2026-12-18T10:00:00+11:00', 'races': {'1': {'1': {'Sportsbet-FixedWin': 2}, '2': {'Sportsbet-FixedWin': 2}}}}
    raw = json.dumps({'date': key['day'], 'venue': 'Venue', 'snapshots': [quote]}).encode()
    odds = tmp_path / 'odds.json'
    odds.write_bytes(raw)
    oh = hashlib.sha256(raw).hexdigest()
    qh = hashlib.sha256(json.dumps(quote, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()
    cat = json.dumps({'type': 'WIN', 'venue': 'Venue', 'name': 'R1 test', 'start': '2026-12-18T14:00:00+11:00'}).encode() + b'\n'
    cat_path = tmp_path / 'catalogue.jsonl'
    cat_path.write_bytes(cat)
    source = {'odds_path': str(odds), 'odds_sha256': oh, 'odds_file_sha256': oh, 'odds_file_bytes': len(raw),
              'sb_snapshot_sha256': qh, 'prices': {'a': 2., 'b': 2.}, 'race_start': '2026-12-18T14:00:00+11:00',
              'captured_at': quote['captured_at'], 'catalogue_path': str(cat_path),
              'catalogue_bytes': len(cat), 'catalogue_sha256': hashlib.sha256(cat).hexdigest()}
    rows = [{**base, 'arm': 'bf_t10', 'source': {'ts': 100}},
            {**base, 'arm': 'sb_early', 'code_version': 'au-sb-win-code-v2', 'source': source,
             'odds_file_sha256': oh, 'sb_snapshot_sha256': qh}]
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    (tmp_path / 'AU_Benter_Stage2_Results.jsonl').write_text(json.dumps({**key, 'winner': 'a', 'status': 'matched'}) + '\n')
    assert tracker._benter_progress(tmp_path, 1, 'bf_t10')['count'] == 0
    assert tracker._benter_progress(tmp_path, 1, 'sb_early')['verdict'] == 'PASS'
    assert not (tmp_path / 'au-benter-stage2-bf_t10-verdict.json').exists()
    rows[1]['coefficients'].update(alpha=0, beta=1, version='warmup')
    rows[1]['p'] = {'a': .99, 'b': .01}
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    bad = tracker._benter_progress(tmp_path, 1, 'sb_early')
    assert bad['error'] == 'settle_error' and bad['verdict'] is None
    manifest = json.dumps({'created_at': '2026-12-18T11:00:00+11:00'}).encode()
    (snap / 'manifest.json').write_bytes(manifest)
    rows[1]['snapshot_sha256']['manifest.json'] = hashlib.sha256(manifest).hexdigest()
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    bad = tracker._benter_progress(tmp_path, 1, 'sb_early')
    assert bad['rejected_evidence'] == 1 and bad['verdict'] is None
    rows[1]['source']['prices']['a'] = 3
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    changed = tracker._benter_progress(tmp_path, 1, 'sb_early')
    assert changed['error'] == 'settle_error' and changed['verdict'] is None


def test_benter_rejects_invalid_source_times(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    snapshot, evidence, digest = _evidence(tmp_path)
    key = {'day': '2026-12-18', 'meeting': 'm', 'race': 1}
    base = {**key, 'f': {'a': .7, 'b': .3}, 'pi': {'a': .5, 'b': .5},
            'p': {'a': .7, 'b': .3}, 'coefficients': {'alpha': 1, 'beta': 1},
            'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest},
            'snapshot_created_at': '2026-12-18T09:00:00+11:00'}
    rows = [{**base, 'arm': 'bf_t10', 'source': {'snapshots_path': evidence, 'snapshots_bytes': 8, 'snapshots_sha256': digest, 'catalogue_path': evidence, 'catalogue_bytes': 8, 'catalogue_sha256': digest,
             'start': '2026-12-18T14:00:00+11:00', 'ts': 1000}},
            {**base, 'arm': 'sb_early', 'code_version': 'au-sb-win-code-v2', 'source': {'odds_path': evidence, 'odds_sha256': digest,
             'captured_at': '2026-12-18T23:00:00+11:00'}}]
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
        day = (datetime.date(2026, 12, 18) + datetime.timedelta(days=i)).isoformat()
        key = {'day': day, 'meeting': day + ' Venue', 'race': 1}
        base = {**key, 'f': {'a': .7, 'b': .3}, 'pi': {'a': .5, 'b': .5},
                'p': {'a': .7, 'b': .3}, 'coefficients': {'alpha': 1, 'beta': 1},
                'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest},
                'snapshot_created_at': day + 'T09:00:00+11:00'}
        predictions.append({**base, 'arm': 'sb_early', 'code_version': 'au-sb-win-code-v2', 'source': {'odds_path': evidence,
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
    key = {'day': '2026-12-18', 'meeting': 'm', 'race': 1}
    row = {**key, 'arm': 'sb_early', 'code_version': 'au-sb-win-code-v2', 'snapshot': snapshot,
           'snapshot_sha256': {'manifest.json': digest},
           'snapshot_created_at': '2026-12-18T09:00:00+11:00',
           'source': {'odds_path': '/Volumes/unmounted-test/odds.json', 'odds_sha256': digest,
                      'captured_at': '2026-12-18T10:00:00+11:00'}}
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(json.dumps(row) + '\n')
    (tmp_path / 'AU_Benter_Stage2_Results.jsonl').write_text(json.dumps({**key, 'winner': 'a', 'status': 'matched'}) + '\n')
    got = tracker._benter_progress(tmp_path, 1, 'sb_early')
    assert got['unverifiable'] == ['2026-12-18'] and got['rejected_evidence'] == 0
    assert got['count'] == 0 and not got['ready'] and got['verdict'] is None


def _benter_sb_days(tmp_path, monkeypatch, count, warmup=False):
    import datetime
    import wongchoi_paths
    import au_benter_stage2 as stage2
    monkeypatch.setattr(wongchoi_paths, 'AU_RACING', tmp_path)
    monkeypatch.setattr(tracker, '_verify_sb_v2', lambda *args: None)
    snapshot, evidence, digest = _evidence(tmp_path)
    predictions, results = [], []
    for i in range(count):
        date = datetime.date(2026, 12, 18) + datetime.timedelta(days=i)
        day = date.isoformat()
        key = {'day': day, 'meeting': day + ' Venue', 'race': 1}
        pi = {'a': (1 / 1.1) / (1 / 1.1 + 1 / 2.0), 'b': (1 / 2.0) / (1 / 1.1 + 1 / 2.0)}
        f = {'a': .8, 'b': .2}
        coef = {'alpha': 0 if warmup else 1, 'beta': 1,
                'version': 'warmup' if warmup else 'mle',
                'fit_until': (date - datetime.timedelta(days=1)).isoformat()}
        predictions.append({**key, 'arm': 'sb_early', 'code_version': 'au-sb-win-code-v2',
                            'f': f, 'pi': pi, 'p': dict(pi) if warmup else stage2.combine(f, pi, 1, 1),
                            'coefficients': coef, 'params': {'fit_until': coef['fit_until']},
                            'snapshot': snapshot, 'snapshot_sha256': {'manifest.json': digest},
                            'snapshot_created_at': day + 'T09:00:00+11:00',
                            'source': {'odds_path': evidence, 'odds_sha256': digest,
                                       'captured_at': day + 'T10:00:00+11:00'}})
        results.append({**key, 'winner': 'a', 'status': 'matched'})
    def write():
        for name, rows in [('AU_Benter_Stage2.jsonl', predictions), ('AU_Benter_Stage2_Results.jsonl', results)]:
            (tmp_path / name).write_text(''.join(json.dumps(row) + '\n' for row in rows))
    return predictions, write


def test_benter_sb_missing_coefficient_fit_until_sixty_days(tmp_path, monkeypatch):
    rows, write = _benter_sb_days(tmp_path, monkeypatch, 60)
    for row in rows:
        del row['coefficients']['fit_until']
    write()
    got = tracker._benter_progress(tmp_path, 60, 'sb_early')
    assert got['error'] == 'settle_error' and not got['ready'] and got['verdict'] is None


def test_benter_sb_one_invalid_fit_in_sixty_one_days(tmp_path, monkeypatch):
    rows, write = _benter_sb_days(tmp_path, monkeypatch, 61)
    for invalid in ('not-a-date', rows[0]['day']):
        rows[0]['coefficients']['fit_until'] = invalid
        write()
        got = tracker._benter_progress(tmp_path, 60, 'sb_early')
        assert got['count'] == 60 and got['error'] == 'settle_error' and got['verdict'] is None
    rows[0]['coefficients']['fit_until'] = '2026-12-17'
    rows[0]['coefficients']['alpha'] = float('nan')
    write()
    got = tracker._benter_progress(tmp_path, 60, 'sb_early')
    assert got['count'] == 60 and got['error'] == 'settle_error' and got['verdict'] is None


def test_benter_sb_sixty_warmup_days_zero_delta(tmp_path, monkeypatch):
    rows, write = _benter_sb_days(tmp_path, monkeypatch, 60, warmup=True)
    write()
    got = tracker._benter_progress(tmp_path, 60, 'sb_early')
    assert got['count'] == 60 and got['ready'] and got['verdict'] == 'FAIL' and not got['error']
    verdict = json.loads((tmp_path / 'au-benter-stage2-sb_early-v2-verdict.json').read_text())
    assert verdict['mean'] == verdict['lower_95'] == 0


@pytest.mark.parametrize("arm", ["bf_t10", "sb_early"])
def test_benter_frozen_verdict_keeps_its_own_evidence(tmp_path, monkeypatch, arm):
    """第九輪 3-forward 第 7 項：入選證據唔見要報警；判決後嘅壞資料唔推翻判決。"""
    import datetime
    rows, write = _benter_sb_days(tmp_path, monkeypatch, 4)
    if arm == "bf_t10":
        for r in rows:
            odds = r["source"]
            r.update(arm=arm, source={
                "snapshots_path": odds["odds_path"], "snapshots_bytes": 8, "snapshots_sha256": odds["odds_sha256"],
                "catalogue_path": odds["odds_path"], "catalogue_bytes": 8, "catalogue_sha256": odds["odds_sha256"],
                "start": r["day"] + "T14:00:00+11:00",
                "ts": datetime.datetime.fromisoformat(r["day"] + "T13:50:00+11:00").timestamp() * 1000})
    write()
    import dataclasses
    test = dataclasses.replace(_static("benter_stage2" if arm == "bf_t10" else "benter_stage2_sb_early_v2"), minimum=3)
    pushed = []
    def check():
        item = tracker.check(work_dir=tmp_path, push=lambda m: (pushed.append(m), True)[1], tests=(test,))[test.key]
        return item, json.loads((tmp_path / "forward_tests" / "au.json").read_text())["tests"][0]
    first, _ = check()
    assert first["done"] and first["verdict"] == "PASS" and len(pushed) == 1
    frozen = next(tmp_path.glob("au-benter-stage2-*-verdict.json"))
    content = frozen.read_bytes()

    rows[3]["snapshot_sha256"] = {"manifest.json": "a" * 64}  # 第四日唔喺凍結樣本入面
    write()
    late, board = check()
    assert late["done"] and late["verdict"] == "PASS" and board["status"] == "decided" and "判決後新資料異常 1 行" in board["note"]

    (tmp_path / "AU_Benter_Stage2.jsonl").write_text("")
    for _ in range(2):
        gone, board = check()
    assert gone["error"] == "evidence_missing" and not gone["done"] and gone["frozen_verdict"] == "PASS"
    assert board["status"] == "error" and "原判決 PASS" in board["note"]
    assert len(pushed) == 2 and "證據缺失" in pushed[1] and frozen.read_bytes() == content

    old = {k: v for k, v in json.loads(content).items() if k not in ("evidence", "frozen_spec")}  # 舊凍結檔冇摘要
    frozen.write_text(json.dumps(old))
    legacy = frozen.read_bytes()
    rows[3]["snapshot_sha256"] = rows[0]["snapshot_sha256"]
    write()
    for _ in range(2):   # 證據齊返都唔准當 PASS、唔准重判、唔准改檔
        item, board = check()
        assert item["error"] == "frozen_invalid" and not item["done"] and item["verdict"] is None
        assert board["status"] == "error" and "舊格式，未能重驗" in board["note"] and frozen.read_bytes() == legacy


def _static(key):
    return next(t for t in tracker.FORWARD_TESTS if t.key == key)


def test_betfair_log_shows_stopped_on_board(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    t = _static("betfair_market_log")
    (tmp_path / t.status_file).write_text(json.dumps({"races_collected": 2219, "outcomes_visible": False}))
    tracker.check(work_dir=tmp_path, push=lambda _m: True, tests=(t,))
    row = json.loads((tmp_path / "forward_tests" / "au.json").read_text())["tests"][0]
    assert row["status"] == "stop" and "EXP-20261221-04" in row["note"] and "夠數就跑" not in row["note"]


def test_enough_races_but_not_days_explains_wait(tmp_path):
    t = _static("h1_trial_prep")
    path = tmp_path / t.status_file
    path.write_text(json.dumps({"races_collected": 1150, "race_days": 27, "target_days": 30, "ready": False}))
    item = tracker.progress(t, work_dir=tmp_path)
    assert not item["ready"] and tracker._board_note(t, item) == "仲要等賽日：27/30"
    path.write_text(json.dumps({"races_collected": 1150, "race_days": 30, "target_days": 30, "ready": True}))
    item = tracker.progress(t, work_dir=tmp_path)
    assert item["ready"] and tracker._board_note(t, item) == t.action


@pytest.mark.parametrize("arm, name", [("bf_t10", "au-benter-stage2-bf_t10-verdict.json"),
                                       ("sb_early", "au-benter-stage2-sb_early-v2-verdict.json")])
def test_benter_hollow_or_legacy_frozen_file_is_never_pass(tmp_path, monkeypatch, arm, name):
    """覆核甲組第 2 項：舊檔得 verdict、或者 60 個日期但摘要得一日空 list，帳又冇資料 → 唔可以 PASS。"""
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    days = [f"2027-{1 + i // 28:02d}-{1 + i % 28:02d}" for i in range(60)]
    hollow = {"verdict": "PASS", "lower_95": 0.01, "mean": 0.02, "days": days, "bootstrap": 2000,
              "seed": 20261216, "evidence": {days[0]: []}}
    for payload in ({"verdict": "PASS"}, hollow):
        (tmp_path / name).write_text(json.dumps(payload))
        before = (tmp_path / name).read_bytes()
        got = tracker._benter_progress(tmp_path, 60, arm)
        assert got["error"] == "frozen_invalid" and not got["done"] and not got["ready"] and got["verdict"] is None
        assert (tmp_path / name).read_bytes() == before


def test_benter_frozen_day_offline_alerts_and_late_truncated_line_keeps_verdict(tmp_path, monkeypatch):
    """覆核甲組第 8 項：凍結日離線要報警；截點後截斷嘅 JSON 行唔可以令判決消失。"""
    import dataclasses
    rows, write = _benter_sb_days(tmp_path, monkeypatch, 4)
    write()
    test = dataclasses.replace(_static("benter_stage2_sb_early_v2"), minimum=3)
    pushed = []
    run = lambda: tracker.check(work_dir=tmp_path, push=lambda m: (pushed.append(m), True)[1], tests=(test,))[test.key]
    assert run()["verdict"] == "PASS"
    with (tmp_path / "AU_Benter_Stage2.jsonl").open("a") as f:
        f.write('{"day": "2027-')
    late = run()
    assert late["done"] and late["verdict"] == "PASS" and late["late_issues"] == 1
    rows[3]["note"] = float("nan")   # 截點後一行含 NaN：同樣只當新資料異常，唔可以拋錯拖冧成行
    write()
    late = run()
    assert late["done"] and late["verdict"] == "PASS" and late["late_issues"] == 1
    del rows[3]["note"]
    write()
    rows[0]["source"]["odds_path"] = "/Volumes/unmounted-test/odds.json"
    write()
    off = run()
    assert off["error"] == "evidence_offline" and not off["done"] and off["frozen_verdict"] == "PASS"
    assert "外置碟" in pushed[-1] and len(pushed) == 2


def test_window_warning_retries_after_enough_notification(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'trainer_residual_autorollback')
    path = tmp_path / test.status_file
    path.write_text(json.dumps({'races_collected': 7}))
    tracker.check(work_dir=tmp_path, tests=(test,), push=lambda _: True)
    warning = "連續三個窗口點估計變差；未分到，維持現狀"
    path.write_text(json.dumps({'races_collected': 0, 'window_warnings': {'v2/3': warning}}))
    sent = []
    for accepted in [False, True, True]:
        tracker.check(work_dir=tmp_path, tests=(test,), push=lambda m: sent.append(m) or accepted)
    assert sent == [warning, warning]
    assert warning in (tmp_path / 'forward_tests/au.json').read_text()


def test_history_request_in_board_and_notification(tmp_path):
    test = next(t for t in tracker.FORWARD_TESTS if t.key == 'speed_live_2000')
    note = "未分到（未有歷史重跑），維持現狀；請用同版本歷史資料重跑"
    result = {"state": "未分到，維持現狀", "note": note}
    (tmp_path / test.status_file).write_text(json.dumps({
        "races_collected": 2000, "evaluation": {"SPEED": {"rollback_decision": result}}}))
    # 舊收據可能只報夠數；新判決內容仍要通知一次。
    (tmp_path / tracker.STATE_FILE).write_text(json.dumps({"notified": {test.key: {"count": 2000, "minimum": 2000}}}))
    sent = []
    for _ in range(2):
        tracker.check(work_dir=tmp_path, tests=(test,), push=lambda m: sent.append(m) or True)
    assert len(sent) == 1 and note in sent[0]
    assert note in (tmp_path / "forward_tests/au.json").read_text()


@pytest.mark.parametrize('verdict,roi,lower,expected', [('FAIL', -.406, -.551, 0), ('PASS', .12, .02, 1)])
def test_exotic_notification_uses_frozen_result(tmp_path, verdict, roi, lower, expected):
    t = next(t for t in tracker.FORWARD_TESTS if t.key == 'exotic_shadow')
    (tmp_path / t.status_file).write_text(json.dumps({
        'ready': True, 'races_collected': 995, 'report': {'total': {'all': {'bets': 995, 'roi': roi}}},
        'evaluation': {'bets': 995, 'verdict': verdict, 'lower_95': lower}}))
    (tmp_path / tracker.STATE_FILE).write_text(json.dumps({'notified': {t.key: {'count': 995, 'minimum': t.minimum}}}))
    calls = []
    for _ in range(2):
        tracker.check(work_dir=tmp_path, push=lambda text: calls.append(text) or True, tests=(t,))
    row, = json.loads((tmp_path / 'forward_tests/au.json').read_text())['tests']
    assert (row['status'], row.get('verdict')) == ('decided', verdict)
    assert all(word in row['note'] for word in ('995', f'{roi:+.1%}', f'{lower:+.1%}', verdict))
    assert len(calls) == expected and all(verdict in m and len(m.splitlines()) <= 5 for m in calls)


def test_exotic_roi_from_frozen_days_after_total_grows(tmp_path):
    # 覆核甲1：凍結後 total 再加注、舊 state 冇 last，ROI 都要由 frozen_report 顯示。
    t = next(t for t in tracker.FORWARD_TESTS if t.key == 'exotic_shadow')
    (tmp_path / t.status_file).write_text(json.dumps({
        'ready': True, 'races_collected': 1100, 'report': {'total': {'all': {'bets': 1100, 'roi': -.3}}},
        'frozen_report': {'bets': 995, 'roi': -.406},
        'evaluation': {'bets': 995, 'verdict': 'FAIL', 'lower_95': -.551, 'days': ['2026-12-18']}}))
    calls = []
    tracker.check(work_dir=tmp_path, push=lambda m: calls.append(m) or True, tests=(t,))
    row, = json.loads((tmp_path / 'forward_tests/au.json').read_text())['tests']
    assert row['status'] == 'decided' and 'ROI -40.6%' in row['note'] and '-55.1%' in row['note']
    assert calls == []
    # 反例：frozen_report 注數唔對 → 唔准亂報 ROI
    (tmp_path / t.status_file).write_text(json.dumps({
        'ready': True, 'races_collected': 1100, 'report': {'total': {'all': {'bets': 1100, 'roi': -.3}}},
        'frozen_report': {'bets': 990, 'roi': -.5},
        'evaluation': {'bets': 995, 'verdict': 'FAIL', 'lower_95': -.551, 'days': ['2026-12-18']}}))
    (tmp_path / tracker.STATE_FILE).unlink()
    tracker.check(work_dir=tmp_path, push=lambda m: calls.append(m) or True, tests=(t,))
    row, = json.loads((tmp_path / 'forward_tests/au.json').read_text())['tests']
    assert 'ROI 未封存' in row['note'] and calls == []


@pytest.mark.parametrize('error_day,broken', [('2026-12-27', False), ('2026-12-18', True)])
def test_exotic_late_settlement_error_does_not_mask_frozen_fail(tmp_path, error_day, broken):
    # 覆核甲3：凍結後新賽日結算失敗唔遮凍結 FAIL；錯誤落喺凍結日子先當證據壞。
    t = next(t for t in tracker.FORWARD_TESTS if t.key == 'exotic_shadow')
    (tmp_path / t.status_file).write_text(json.dumps({
        'ready': False, 'races_collected': 995, 'errors': [f'{error_day} Randwick: OSError: x'],
        'frozen_report': {'bets': 995, 'roi': -.406},
        'evaluation': {'bets': 995, 'verdict': 'FAIL', 'lower_95': -.551, 'days': ['2026-12-18']}}))
    calls = []
    item = tracker.check(work_dir=tmp_path, push=lambda m: calls.append(m) or True, tests=(t,))[t.key]
    row, = json.loads((tmp_path / 'forward_tests/au.json').read_text())['tests']
    if broken:
        assert item['error'] and row['status'] == 'error' and len(calls) == 1
    else:
        assert not item['error'] and row['status'] == 'decided' and row['verdict'] == 'FAIL' and calls == []


def test_exotic_contradictory_or_missing_evidence_alerts_once(tmp_path):
    t = next(t for t in tracker.FORWARD_TESTS if t.key == 'exotic_shadow')
    sent = []
    status = {'ready': True, 'races_collected': 995, 'errors': ['missing settlement']}
    for evaluation in [None, {'verdict': 'PASS', 'bets': 995, 'lower_95': -.551}]:
        status['evaluation'] = evaluation
        if evaluation:
            status['errors'] = []
        (tmp_path / t.status_file).write_text(json.dumps(status))
        for _ in range(2):
            item = tracker.check(work_dir=tmp_path, tests=(t,), push=lambda m: sent.append(m) or True)[t.key]
            assert item['error'] and not item['done']
    assert sent and all('證據' in m and len(m.splitlines()) <= 5 for m in sent)
