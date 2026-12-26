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


def test_corrupt_state_is_not_silently_rebuilt(tmp_path, monkeypatch):
    folder, ref = _store(tmp_path, monkeypatch)
    _seal(folder, [ref])
    ei.STATE.write_text("{")
    assert ei.main([]) == 1 and ei.STATE.read_text() == "{"
    assert ei.main(["--accept-current"]) == 0
    assert ei.main([]) == 0
