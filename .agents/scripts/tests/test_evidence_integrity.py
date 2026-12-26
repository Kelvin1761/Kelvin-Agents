"""evidence_integrity：原位／offload／冇咗、sha 抽查、新 missing = bad、已知 = warn。"""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import evidence_integrity as ei  # noqa: E402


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
        (self.rec / "wc%3Anba%3Aprediction%3Ax.json").write_text(json.dumps({"domain": "nba", "artifacts": arts}))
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


def _offloaded_meeting(tmp_path):
    meeting = tmp_path / 'AU' / '2026-01-01 Dubbo'
    meeting.mkdir(parents=True)
    (meeting / '_prediction_snapshots.offloaded.json').write_text(
        json.dumps({'archive_relpath': 'AU/2026-01-01 Dubbo'}))
    return meeting


def test_archive_offline_is_unverified_not_missing_or_pass(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, 'SNAPSHOT_ARCHIVE_ROOT', tmp_path / 'unplugged')
    meeting = _offloaded_meeting(tmp_path)
    rec = tmp_path / 'records'
    rec.mkdir()
    arts = [{'path': str(meeting / '_prediction_snapshots' / 'R1.json'), 'sha256': '0' * 64},
            {'path': str(tmp_path / 'AU' / 'no-marker' / '_prediction_snapshots' / 'R1.json'), 'sha256': '0' * 64}]
    (rec / 'wc%3Aau%3Aprediction%3Ax.json').write_text(json.dumps({'domain': 'au', 'artifacts': arts}))
    r = ei.scan(rec, sample=5, seed=0)
    assert r['offline_total'] == 1 and r['missing_total'] == 1     # 冇 marker 嘅照算真 missing
    assert ei.compare(r, None)['level'] == 'bad'                    # offline 唔會遮住新 missing
    assert ei.compare(r, r)['level'] == 'offline'                   # 已知 missing + 離線 = 未核對，唔係 warn/ok


def test_archive_online_but_file_absent_stays_missing(tmp_path, monkeypatch):
    import wongchoi_paths
    root = tmp_path / 'mounted'
    (root / 'AU' / '2026-01-01 Dubbo').mkdir(parents=True)
    monkeypatch.setattr(wongchoi_paths, 'SNAPSHOT_ARCHIVE_ROOT', root)
    meeting = _offloaded_meeting(tmp_path)
    rec = tmp_path / 'records'
    rec.mkdir()
    arts = [{'path': str(meeting / '_prediction_snapshots' / 'R1.json'), 'sha256': '0' * 64}]
    (rec / 'wc%3Aau%3Aprediction%3Ax.json').write_text(json.dumps({'domain': 'au', 'artifacts': arts}))
    r = ei.scan(rec, sample=5, seed=0)
    assert r['offline_total'] == 0 and r['missing_total'] == 1


def test_main_offline_exit_code_and_no_state_write(tmp_path, monkeypatch):
    report = {'domains': {}, 'missing_total': 0, 'missing': [], 'offline_total': 2,
              'offline': ['au:a', 'au:b'], 'sha_checked': 0, 'sha_mismatch': []}
    monkeypatch.setattr(ei, 'scan', lambda **_kw: report)
    monkeypatch.setattr(ei, 'STATE', tmp_path / 'state.json')
    assert ei.main([]) == 10
    assert not (tmp_path / 'state.json').exists()
