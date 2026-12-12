"""compress_data_root: old files shrink in place, everything else is left alone."""
from __future__ import annotations

import os
import platform
import shutil
import sys
import time
import unittest
from unittest.mock import patch
import subprocess
from pathlib import Path
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import compress_data_root as cdr  # noqa: E402

PAYLOAD = ('{"horse": "Example", "score": 61.5, "notes": "steady"}\n' * 2000).encode()
OLD = time.time() - 10 * 86400


@unittest.skipUnless(platform.system() == "Darwin" and shutil.which("aa"), "APFS aa only")
class CompressDataRootTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "data"
        self.root.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _file(self, rel: str, *, old: bool = True, payload: bytes = PAYLOAD) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        if old:
            os.utime(path, (OLD, OLD))
        return path

    def _os_can_compress(self) -> bool:
        staging = Path(self.tmp.name) / "probe"
        staging.mkdir(exist_ok=True)
        return cdr.aa_compresses(staging)

    def test_old_file_is_compressed_with_same_bytes_and_mtime(self) -> None:
        if not self._os_can_compress():
            # 2026-11-21：macOS 27.2.1 嘅 ditto 唔再壓縮。下面
            # test_os_without_compression_reports_skipped_and_copies_nothing 鎖住「咁樣要報 skipped」。
            self.skipTest("ditto --hfsCompression does not compress on this macOS")
        path = self._file("AU/2026-10-01 X/_prediction_snapshots/s1/Race_1_Logic.json")
        os.chmod(path, 0o640)
        subprocess.run(["/usr/bin/xattr", "-w", "test.attribute", "retained", str(path)], check=True)
        mtime = path.stat().st_mtime_ns
        summary = cdr.run(self.root, min_age_days=3, time_budget=60, dry_run=False)
        self.assertEqual(summary["compressed"], 1)
        self.assertTrue(path.lstat().st_flags & cdr.UF_COMPRESSED)
        self.assertEqual(path.read_bytes(), PAYLOAD)
        self.assertEqual(path.stat().st_mtime_ns, mtime)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(cdr._xattrs(path)["test.attribute"], b"retained")
        self.assertFalse((self.root / cdr.STAGING_NAME).exists())

    def test_fresh_db_log_and_hardlinked_files_are_untouched(self) -> None:
        cache = self._file(".sportsbet_cache/old.json")
        temp = self._file("old.tmp123")
        fresh = self._file("AU/fresh.json", old=False)
        db = self._file("tennis.db")
        log = self._file("Field_Health.jsonl")
        wal = self._file("tennis.db-wal")
        linked = self._file("a/linked.json")
        os.link(linked, self.root / "a" / "linked-twin.json")
        summary = cdr.run(self.root, min_age_days=3, time_budget=60, dry_run=False)
        self.assertEqual(summary["compressed"], 0)
        for path in (fresh, db, log, wal, linked, cache, temp):
            self.assertFalse(path.lstat().st_flags & cdr.UF_COMPRESSED, path.name)

    def test_locked_nba_ledger_jsonl_is_compressed_under_writer_lock(self) -> None:
        if not self._os_can_compress():
            self.skipTest("aa does not compress on this macOS")
        ledger = self._file("NBA_Market_Eval/ledger/2026-11-01.jsonl")
        (ledger.with_suffix(".lock")).touch()
        other = self._file("WongChoiControl/learning/hypotheses.jsonl")   # 冇鎖約定 → 唔郁
        summary = cdr.run(self.root, min_age_days=3, time_budget=60, dry_run=False, locked_append_logs=True)
        self.assertEqual(summary["compressed"], 1)
        self.assertTrue(ledger.lstat().st_flags & cdr.UF_COMPRESSED)
        self.assertEqual(ledger.read_bytes(), PAYLOAD)
        self.assertFalse(other.lstat().st_flags & cdr.UF_COMPRESSED)

    def test_locked_jsonl_busy_writer_is_skipped(self) -> None:
        import fcntl
        if not self._os_can_compress():
            self.skipTest("aa does not compress on this macOS")
        ledger = self._file("NBA_Market_Eval/ledger/2026-11-02.jsonl")
        with ledger.with_suffix(".lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)   # 寫入端揸住鎖
            summary = cdr.run(self.root, min_age_days=3, time_budget=60, dry_run=False, locked_append_logs=True)
        self.assertEqual(summary["compressed"], 0)
        self.assertEqual(summary["busy"], 1)
        self.assertEqual(summary["changed"], 0)
        self.assertFalse(ledger.lstat().st_flags & cdr.UF_COMPRESSED)

    def test_ledger_jsonl_without_lock_file_still_uses_lock(self) -> None:
        if not self._os_can_compress():
            self.skipTest("aa does not compress on this macOS")
        ledger = self._file("NBA_Market_Eval/ledger/2026-11-03.jsonl")
        summary = cdr.run(self.root, min_age_days=3, time_budget=60, dry_run=False, locked_append_logs=True)
        self.assertEqual(summary["compressed"], 1)
        self.assertTrue(ledger.with_suffix(".lock").is_file())   # 同寫入端同一把鎖，冇就建
        self.assertEqual(ledger.read_bytes(), PAYLOAD)

    def test_custom_sportsbet_cache_is_excluded(self) -> None:
        cache = self._file("custom/cache.json")
        normal = self._file("normal.json")
        with patch.dict(os.environ, {"WC_SB_CACHE": str(cache.parent)}):
            paths = [p for p, _ in cdr.candidates(self.root, time.time())]
        self.assertNotIn(cache, paths)
        self.assertIn(normal, paths)

    def test_dry_run_counts_without_writing(self) -> None:
        path = self._file("HK/Race_1_Logic.json")
        summary = cdr.run(self.root, min_age_days=3, time_budget=60, dry_run=True)
        self.assertEqual(summary["compressed"], 1)
        self.assertFalse(path.lstat().st_flags & cdr.UF_COMPRESSED)

    def test_os_without_compression_reports_skipped_and_copies_nothing(self) -> None:
        from unittest.mock import patch
        path = self._file("AU/2026-10-01 X/Race_1_Logic.json")
        with patch.object(cdr, "aa_compresses", return_value=False), \
                patch.object(cdr, "compress_file") as copy:
            summary = cdr.run(self.root, min_age_days=3, time_budget=60, dry_run=False)
        copy.assert_not_called()
        self.assertIn("aa compression probe failed", summary["skipped"])
        self.assertEqual(summary["incompressible"], 0)
        self.assertEqual(path.read_bytes(), PAYLOAD)
        self.assertFalse((self.root / cdr.STAGING_NAME).exists())

    def test_file_rewritten_during_copy_is_not_replaced(self) -> None:
        path = self._file("HK/Race_2_Logic.json")
        before = path.lstat()
        path.write_bytes(PAYLOAD + b"late write\n")
        staging = self.root / cdr.STAGING_NAME
        staging.mkdir()
        outcome, _ = cdr.compress_file(path, before, staging)
        self.assertNotEqual(outcome, "compressed")
        self.assertEqual(path.read_bytes(), PAYLOAD + b"late write\n")


if __name__ == "__main__":
    unittest.main()


def test_system_provenance_xattr_added_by_aa_is_ignored(monkeypatch, tmp_path):
    import compress_data_root as c
    src, out = tmp_path / "a", tmp_path / "b"
    attrs = {src: {"user.x": b"1"}, out: {"user.x": b"1", "com.apple.provenance": b"\x01"}}
    monkeypatch.setattr(c, "_xattrs", lambda p: dict(attrs[p]))
    assert c._xattrs_match(out, src)
    attrs[out]["user.x"] = b"2"
    assert not c._xattrs_match(out, src)
    attrs[src]["com.apple.provenance"] = b"\x02"
    attrs[out]["user.x"] = b"1"
    assert c._xattrs_match(out, src)  # 原檔已有 provenance、值唔同（寫檔程式唔同）都照收
    del attrs[out]["com.apple.provenance"]
    assert c._xattrs_match(out, src)
    attrs[src]["user.y"] = b"3"
    assert not c._xattrs_match(out, src)  # 其他屬性照要一樣


def test_ledger_opt_in_and_seven_day_floor(tmp_path):
    ledger = tmp_path / "NBA_Market_Eval" / "ledger" / "2026-01-01.jsonl"
    ledger.parent.mkdir(parents=True)
    ledger.write_bytes(PAYLOAD)
    os.utime(ledger, (OLD, OLD))
    assert ledger not in [p for p, _ in cdr.candidates(tmp_path, time.time())]
    assert ledger in [p for p, _ in cdr.candidates(tmp_path, time.time(), locked_append_logs=True)]
    os.utime(ledger, (time.time() - 86400, time.time() - 86400))
    assert ledger not in [p for p, _ in cdr.candidates(tmp_path, time.time(), locked_append_logs=True)]


def test_line_count(tmp_path):
    path = tmp_path / "log"
    path.write_bytes(b"first\nsecond\npartial")
    assert cdr._line_count(path) == 2


def test_todays_ledger_is_excluded_even_if_mtime_is_old(tmp_path):
    ledger = tmp_path / "NBA_Market_Eval" / "ledger" / (cdr.date.today().isoformat() + ".jsonl")
    ledger.parent.mkdir(parents=True)
    ledger.write_bytes(PAYLOAD)
    os.utime(ledger, (OLD, OLD))
    assert ledger not in [p for p, _ in cdr.candidates(tmp_path, time.time(), locked_append_logs=True)]


def test_locked_compression_requests_line_check(tmp_path, monkeypatch):
    path = tmp_path / "2026-01-01.jsonl"
    path.write_bytes(PAYLOAD)
    calls = []
    monkeypatch.setattr(cdr, "compress_file", lambda *args, **kwargs: (calls.append(kwargs) or ("failed", 0)))
    cdr._compress_locked(path, path.stat(), tmp_path)
    assert calls == [{"check_lines": True}]
