"""evidence_integrity：原位／offload／冇咗、sha 抽查、新 missing = bad、已知 = warn。"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import evidence_integrity as ei  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills"))
from shared_wong_choi.evidence import _hash_payload  # noqa: E402


def _seal(folder, artifacts, name="x", **extra):
    rec = {"record_id": f"wc:nba:prediction:{name}", "domain": "nba", "artifacts": artifacts, **extra}
    path = folder / f"wc%3Anba%3Aprediction%3A{name}.json"
    path.write_text(json.dumps(rec | {"content_hash": _hash_payload(rec)}))
    return path


class EvidenceIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.rec = t / "records"
        self.rec.mkdir()
        good = t / "a.txt"
        good.write_text("hello")
        moved = t / "moved.txt"
        moved.write_text("bytes")
        self.moved = moved
        arts = [{"path": str(good), "sha256": hashlib.sha256(b"hello").hexdigest()},
                {"path": str(t / "orig.txt"), "sha256": hashlib.sha256(b"bytes").hexdigest()},
                {"path": str(t / "gone.txt"), "sha256": "0" * 64}]
        _seal(self.rec, arts)
        self.resolve = lambda p: moved if p.name == "orig.txt" else None

    def tearDown(self):
        self.tmp.cleanup()

    def test_scan_and_compare(self):
        r = ei.scan(self.rec, sample=5, seed=0, offloaded=self.resolve)
        self.assertEqual(r["domains"]["nba"], {"records": 1, "refs": 3, "direct": 1, "relocated": 1, "missing": 1})
        self.assertEqual(r["sha_mismatch"], [])
        self.assertEqual(ei.compare(r, None)["level"], "bad")                 # 第一次見 = 新
        self.assertEqual(ei.compare(r, r)["level"], "warn")                   # 已知 = 只報數

    def test_sha_mismatch_is_bad(self):
        self.moved.write_text("tampered")
        r = ei.scan(self.rec, sample=5, seed=0, offloaded=self.resolve)
        self.assertEqual(len(r["sha_mismatch"]), 1)
        self.assertEqual(ei.compare(r, r)["level"], "bad")


if __name__ == "__main__":
    unittest.main()


def test_nba_results_archive_relocation(tmp_path, monkeypatch):
    import wongchoi_paths
    archive = tmp_path / 'archive'
    day = '2026-12-02 NBA Analysis'
    target = archive / day / '_results_brief_versions' / 'abc.json'
    target.parent.mkdir(parents=True)
    target.write_text('{}')
    monkeypatch.setattr(wongchoi_paths, 'NBA_ANALYSIS', archive)
    original = tmp_path / 'live' / day / '_results_brief_versions' / 'abc.json'
    assert ei._resolver()(original) == target
    rerun = archive / (day + ' rerun 123') / '_results_brief_versions' / 'abc.json'
    rerun.parent.mkdir(parents=True)
    target.rename(rerun)
    assert ei._resolver()(original) == rerun


def _store(tmp_path, monkeypatch):
    folder = tmp_path / "evidence" / "records" / "prediction"
    folder.mkdir(parents=True)
    good = tmp_path / "a.txt"
    good.write_text("hello")
    ref = {"path": str(good), "sha256": hashlib.sha256(b"hello").hexdigest()}
    monkeypatch.setattr(ei, "CONTROL", tmp_path)
    monkeypatch.setattr(ei, "STATE", tmp_path / "state.json")
    return folder, ref


@pytest.mark.parametrize("damage", ["truncated", "no_artifacts", "no_sha", "edited"])
def test_damaged_record_is_bad(tmp_path, monkeypatch, capsys, damage):
    folder, ref = _store(tmp_path, monkeypatch)
    path = _seal(folder, [ref])
    assert ei.main([]) == 0
    if damage == "truncated":
        path.write_text("{")
    elif damage == "edited":
        path.write_text(path.read_text().replace('"nba"', '"au"'))
    else:
        _seal(folder, [] if damage == "no_artifacts" else [{"path": ref["path"]}])
    assert ei.main([]) == 1
    assert ei.main([]) == 1                                               # 未處理就一直紅
    assert "壞記錄：" in capsys.readouterr().out


def test_lost_records_are_bad_but_first_run_is_not(tmp_path, monkeypatch, capsys):
    folder, ref = _store(tmp_path, monkeypatch)
    ei.STATE.write_text(json.dumps({"missing": []}))                      # 舊版狀態檔冇名單
    paths = [_seal(folder, [ref], name=str(i)) for i in range(3)]
    before = {p: p.read_bytes() for p in paths}
    assert ei.main([]) == 0
    assert "首次建立" in capsys.readouterr().out
    assert {p: p.read_bytes() for p in folder.iterdir()} == before       # 證據帳唯讀
    paths[0].unlink()
    _seal(folder, [ref], name="new")                                      # 紅燈期間入帳
    assert ei.main([]) == 1
    (folder / "wc%3Anba%3Aprediction%3Anew.json").unlink()
    capsys.readouterr()
    assert ei.main([]) == 1
    out = capsys.readouterr().out
    assert "prediction:0" in out and "prediction:new" in out
    shutil.rmtree(tmp_path / "evidence")                                  # 成個目錄消失
    assert ei.main([]) == 1
    assert "少咗 4" in capsys.readouterr().out


def _health_first_inventory_branch(output: str) -> str:
    """用健康.sh 原文嗰行判斷式（唔係抄一份）去分辨真輸出係「首次建立」定「冇少」。"""
    import re
    import subprocess
    script = (Path(__file__).resolve().parents[3] / "健康.sh").read_text(encoding="utf-8")
    cond = re.search(r'^\s*(if printf .%s\\n. "\$EVI" \| grep [^\n]*; then)$', script, re.M)
    assert cond, "健康.sh 搵唔到證據首次建立嘅判斷行"
    assert ei.FIRST_INVENTORY_MARKER in cond.group(1)
    shell = f'{cond.group(1)} echo FIRST; else echo PLAIN; fi'
    proc = subprocess.run(["bash", "-c", shell], env={"EVI": output, "PATH": "/usr/bin:/bin"},
                          capture_output=True, text=True, check=True)
    return proc.stdout.strip()


def test_health_script_recognises_first_inventory_marker(tmp_path, monkeypatch, capsys):
    """健康.sh 同 evidence_integrity 用同一個標記：首次唔准被報成「證據記錄冇少」，第二次先報冇少。"""
    folder, ref = _store(tmp_path, monkeypatch)
    _seal(folder, [ref])
    assert ei.main([]) == 0                                               # 首次 = warn，exit 0
    first = capsys.readouterr().out
    assert ei.FIRST_INVENTORY_MARKER in first.splitlines()
    assert _health_first_inventory_branch(first) == "FIRST"
    assert ei.main([]) == 0
    second = capsys.readouterr().out
    assert ei.FIRST_INVENTORY_MARKER not in second
    assert _health_first_inventory_branch(second) == "PLAIN"


def test_first_inventory_uses_old_counts_and_never_claims_ok(tmp_path, monkeypatch, capsys):
    """覆核情境：舊版狀態有 3 份、升級首次只剩 1 份，唔可以 level=ok／first_inventory 就算。"""
    folder, ref = _store(tmp_path, monkeypatch)
    old = {"missing": [], "record_errors": [], "domains": {"nba": {"records": 3, "refs": 3}, "unreadable": {"records": 0}}}
    ei.STATE.write_text(json.dumps(old))
    _seal(folder, [ref], name="0")
    assert ei.compare(ei.scan(sample=0), old)["shrunk_domains"] == ["nba：預測記錄 3 → 1"]
    assert ei.main([]) == 1
    assert "記錄數比舊版少" in capsys.readouterr().out
    assert json.loads(ei.STATE.read_text())["inventory_shrink_pending"]
    assert ei.main([]) == 1
    for i in (1, 2):
        _seal(folder, [ref], name=str(i))
    verdict = ei.compare(ei.scan(sample=0), old)
    assert verdict["level"] == "warn" and verdict["first_inventory"] is True   # 數夠都只係建立基準
    assert ei.main([]) == 1
    assert "未能逐 ID 比較歷史" in capsys.readouterr().out
    assert ei.main(["--accept-current"]) == 1  # 呢次仍報原有紅燈，下一次用已接受基準
    assert ei.compare(ei.scan(sample=0), json.loads(ei.STATE.read_text()))["level"] == "ok"


def test_corrupt_state_is_not_silently_rebuilt(tmp_path, monkeypatch):
    folder, ref = _store(tmp_path, monkeypatch)
    _seal(folder, [ref])
    ei.STATE.write_text("{")
    assert ei.main([]) == 1 and ei.STATE.read_text() == "{"
    assert ei.main(["--accept-current"]) == 0
    assert ei.main([]) == 0


def test_other_record_corruption_remains_bad_even_if_accepted(tmp_path, monkeypatch):
    folder, ref = _store(tmp_path, monkeypatch)
    _seal(folder, [ref])
    other = folder.parent / 'decision'
    other.mkdir()
    (other / 'broken.json').write_text('{')
    assert ei.main(['--accept-current']) == 1
    assert ei.main([]) == 1


def test_non_string_artifact_path_is_reported(tmp_path, monkeypatch):
    folder, ref = _store(tmp_path, monkeypatch)
    _seal(folder, [{'path': 123, 'sha256': ref['sha256']}])
    assert ei.main([]) == 1


def test_parallel_scans_do_not_overwrite_newer_inventory(tmp_path, monkeypatch):
    import threading
    monkeypatch.setattr(ei, 'STATE', tmp_path / 'state.json')
    first_entered, release, second_entered = threading.Event(), threading.Event(), threading.Event()
    calls = []
    def scan(**kwargs):
        index = len(calls)
        calls.append(index)
        if index == 0:
            first_entered.set()
            assert release.wait(5)
        else:
            second_entered.set()
        ids = ['A'] if index == 0 else ['A', 'B']
        return {'record_ids': ids, 'record_errors': [], 'missing': [], 'missing_total': 0,
                'sha_mismatch': [], 'sha_checked': 0, 'domains': {}}
    monkeypatch.setattr(ei, 'scan', scan)
    first = threading.Thread(target=lambda: ei.main(['--json']))
    second = threading.Thread(target=lambda: ei.main(['--json']))
    first.start()
    assert first_entered.wait(5)
    second.start()
    try:
        assert not second_entered.wait(0.3)
    finally:
        release.set()
        first.join(5)
        second.join(5)
    assert second_entered.is_set()
    assert json.loads(ei.STATE.read_text())['record_ids'] == ['A', 'B']


def test_record_check_does_not_grow_import_path(tmp_path):
    import sys
    import evidence_integrity as integrity
    before = len(sys.path)
    integrity._record_problem({}, tmp_path / 'x.json')
    integrity._record_problem({}, tmp_path / 'x.json')
    assert len(sys.path) == before


def test_lock_timeout_reports_failure(tmp_path, monkeypatch, capsys):
    import fcntl
    monkeypatch.setattr(ei, "STATE", tmp_path / "state.json")
    ticks = iter([0, 6])
    monkeypatch.setattr(ei.time, "monotonic", lambda: next(ticks))
    with (tmp_path / "state.json.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert ei.main([]) == 1
    assert "等鎖逾時" in capsys.readouterr().err


def test_offline_preserves_baseline_and_tracks_new_ids(tmp_path, monkeypatch):
    folder, ref = _store(tmp_path, monkeypatch)
    _seal(folder, [ref], name='old')
    assert ei.main([]) == 0
    old = json.loads(ei.STATE.read_text())
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    (meeting / '_prediction_snapshots.offloaded.json').write_text(json.dumps({'archive_relpath': 'au/meeting'}))
    _seal(folder, [{'path': str(meeting / '_prediction_snapshots' / 'x'), 'sha256': '0' * 64}], name='new')
    monkeypatch.setattr(ei, '_archive_mounted', lambda root: False, raising=False)
    assert ei.main(['--accept-current']) == 10
    state = json.loads(ei.STATE.read_text())
    assert state['missing'] == old['missing']
    assert len(state['record_ids']) == 2
    assert ei.main([]) == 10
    (folder / 'wc%3Anba%3Aprediction%3Anew.json').unlink()
    assert ei.main([]) == 1


def test_offline_marker_online_missing_and_bad_priority(tmp_path, monkeypatch):
    import wongchoi_paths
    folder, ref = _store(tmp_path, monkeypatch)
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    marker = meeting / '_prediction_snapshots.offloaded.json'
    marker.write_text(json.dumps({'archive_relpath': 'au/meeting'}))
    missing = {'path': str(meeting / '_prediction_snapshots' / 'x'), 'sha256': '0' * 64}
    _seal(folder, [ref, missing])
    monkeypatch.setattr(wongchoi_paths, 'SNAPSHOT_ARCHIVE_ROOT', tmp_path / 'archive')
    monkeypatch.setattr(ei, '_archive_mounted', lambda root: False)
    report = ei.scan(sample=10)
    assert report['offline_total'] == 1 and report['missing_total'] == 0
    assert report['sha_checked'] == 1 and not report['sha_mismatch']
    assert ei.compare(report, {'record_ids': report['record_ids']})['level'] == 'offline'
    report['sha_mismatch'].append('bad')
    assert ei.compare(report, {'record_ids': report['record_ids']})['level'] == 'bad'
    monkeypatch.setattr(ei, '_archive_mounted', lambda root: True)
    assert ei.scan(sample=0)['missing_total'] == 1
    monkeypatch.setattr(ei, '_archive_mounted', lambda root: False)
    marker.write_text(json.dumps({'archive_relpath': '../escape'}))
    assert ei.scan(sample=0)['missing_total'] == 1
