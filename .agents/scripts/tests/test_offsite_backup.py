"""offsite_backup：本地後端完整走一次 —— 加密、重用、只重傳變咗嘅組、還原演練、竄改會捉到、保留代數。"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import offsite_backup as ob  # noqa: E402


class OffsiteBackupTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.src = t / "src"
        (self.src / "A").mkdir(parents=True)
        (self.src / "B" / "2026-10-01 X").mkdir(parents=True)
        (self.src / "A" / "one.json").write_text('{"a": 1}')
        (self.src / "B" / "2026-10-01 X" / "f.csv").write_text("x,y\n1,2\n" * 100)
        (self.src / "top.txt").write_text("hello")
        (self.src / "A" / ".DS_Store").write_text("junk")
        self.remote = t / "remote"
        key = t / "k.key"
        key.write_text("secret-key\n")
        self.cfg = {"backend": f"local:{self.remote}", "key_file": str(key)}
        self.sources = [("data", self.src)]
        self._state, self._scratch = ob.STATE, ob.SCRATCH
        ob.STATE = t / "state.json"
        os.environ["TMPDIR"] = str(t)
        self._workroot = ob._workroot
        ob._workroot = lambda *args: t

    def tearDown(self) -> None:
        ob.STATE = self._state
        ob._workroot = self._workroot
        self.tmp.cleanup()

    def run_backup(self):
        return ob.cmd_run(cfg=self.cfg, sources=self.sources)

    def test_roundtrip_reuse_and_drill(self) -> None:
        s1 = self.run_backup()
        self.assertEqual((s1["groups"], s1["uploaded_groups"]), (3, 3))
        blobs = [p for p in self.remote.rglob("*") if p.is_file()]
        self.assertTrue(all(b"hello" not in p.read_bytes() for p in blobs))          # 已加密
        s2 = self.run_backup()
        self.assertEqual((s2["uploaded_groups"], s2["reused_groups"]), (0, 3))
        (self.src / "A" / "one.json").write_text('{"a": 2, "b": 3}')
        s3 = self.run_backup()
        self.assertEqual((s3["uploaded_groups"], s3["reused_groups"]), (1, 2))
        rep = ob.cmd_drill(3, cfg=self.cfg, seed=0, sources=self.sources)
        self.assertTrue(rep["ok"], rep)
        self.assertTrue(any(g["content_checked"] for g in rep["groups"]))
        names = {g["name"] for g in ob.read_state()["last_manifest_groups"]}
        self.assertNotIn("data/A/.DS_Store", names)

    def test_drill_sizes_selected_group_before_choosing_storage(self):
        from unittest import mock
        self.run_backup()
        estimates = []
        def choose(size=0):
            estimates.append(size)
            return Path(self.tmp.name)
        with mock.patch.object(ob, "_workroot", side_effect=choose):
            self.assertTrue(ob.cmd_drill(3, cfg=self.cfg, seed=0, sources=self.sources)["ok"])
        _, manifest = ob._remote_manifest(ob.backend_for(self.cfg["backend"]), self.cfg, Path(self.tmp.name))
        expected = max(sum(o["bytes"] for o in g["objects"]) + sum(f[1] for f in g["files"])
                       for g in manifest["groups"])
        self.assertIn(expected, estimates)

    def test_drill_result_survives_later_backup_and_status_reads_profile(self):
        self.run_backup()
        self.assertTrue(ob.cmd_drill(1, cfg=self.cfg, sources=self.sources)["ok"])
        (self.src / "A" / "one.json").write_text('{"a": 9}')
        self.run_backup()                       # 成功備份由 profile 重建頂層
        st = ob.read_state()
        self.assertTrue(st["profiles"][st["profile_id"]]["last_drill"]["ok"])
        self.assertTrue(st["last_drill"]["ok"])
        orig = ob.load_config
        ob.load_config = lambda: self.cfg
        try:
            self.assertTrue(ob.status()["last_drill_ok"])
        finally:
            ob.load_config = orig

    def test_drill_after_incomplete_backup_is_marked(self):
        """I477：備份未完全成功都照做演練，報告同 status 標明；正常演練唔標。"""
        self.run_backup()
        orig = ob.load_config
        ob.load_config = lambda: self.cfg
        try:
            rep = ob.cmd_drill(1, cfg=self.cfg, sources=self.sources, backup_incomplete=True)
            self.assertTrue(rep["ok"], rep)
            self.assertTrue(rep["backup_incomplete"])
            self.assertTrue(ob.status()["last_drill_backup_incomplete"])
            rep = ob.cmd_drill(1, cfg=self.cfg, sources=self.sources)
            self.assertNotIn("backup_incomplete", rep)
            self.assertFalse(ob.status()["last_drill_backup_incomplete"])
        finally:
            ob.load_config = orig

    def test_drill_cli_labels_incomplete_backup(self):
        """I477：CLI `--backup-incomplete` 傳落 cmd_drill；失敗通知要寫明當日備份未完全成功，正常就唔寫。"""
        from unittest import mock
        notices, calls = [], []

        def fake_drill(n, backup_incomplete=False):
            calls.append(backup_incomplete)
            return {"generation": "G", "ok": False, "groups": []}
        with mock.patch.object(ob, "cmd_drill", fake_drill), mock.patch.object(ob, "_notify", notices.append):
            self.assertEqual(ob.main(["drill", "--notify", "--backup-incomplete"]), 1)
            self.assertEqual(ob.main(["drill", "--notify"]), 1)
        self.assertEqual(calls, [True, False])
        self.assertIn("當日備份未完全成功", notices[0])
        self.assertNotIn("當日備份未完全成功", notices[1])

    def test_drill_exception_labels_incomplete_backup(self):
        from unittest import mock
        notices = []
        with mock.patch.object(ob, "cmd_drill", side_effect=ob.BackupError("下載逾時")), mock.patch.object(ob, "_notify", notices.append):
            self.assertEqual(ob.main(["drill", "--notify", "--backup-incomplete"]), 2)
            self.assertEqual(ob.main(["drill", "--notify"]), 2)
        self.assertIn("當日備份未完全成功", notices[0])
        self.assertNotIn("當日備份未完全成功", notices[1])

    def test_destination_and_key_are_isolated(self):
        self.run_backup()
        original = dict(self.cfg)
        self.cfg["backend"] = f"local:{Path(self.tmp.name) / 'other'}"
        self.assertEqual(self.run_backup()["uploaded_groups"], 3)
        self.cfg = original
        self.assertEqual(self.run_backup()["reused_groups"], 3)
        key = Path(self.tmp.name) / "new.key"
        key.write_text("other-key\n")
        self.cfg["key_file"] = str(key)
        self.assertEqual(self.run_backup()["uploaded_groups"], 3)
        self.assertTrue(ob.cmd_drill(1, cfg=self.cfg, sources=self.sources)["ok"])

    def test_legacy_state_is_retained_without_unverified_reuse(self):
        self.run_backup()
        state = ob.read_state()
        state.pop("profiles")
        state.pop("profile_id")
        ob.write_state(state)
        self.assertEqual(self.run_backup()["uploaded_groups"], 3)
        self.assertIn("legacy_unverified", ob.read_state()["profiles"])

    def test_tampered_object_fails_drill(self) -> None:
        self.run_backup()
        obj = next(p for p in (self.remote / "objects").rglob("*") if p.is_file())
        data = obj.read_bytes()
        obj.write_bytes(data[:-1] + bytes([data[-1] ^ 0xFF]))   # 反轉最後一 byte：一定改到（原本寫 \x00 有 1/256 等於冇改，flaky）
        with self.assertRaises(ob.BackupError):
            ob.cmd_drill(3, cfg=self.cfg, seed=0, sources=self.sources)

    def test_wrong_key_cannot_read_manifest(self) -> None:
        self.run_backup()
        bad = Path(self.tmp.name) / "bad.key"
        bad.write_text("nope\n")
        with self.assertRaises(ob.BackupError):
            ob.cmd_drill(1, cfg=self.cfg | {"key_file": str(bad)}, sources=self.sources)

    def test_garbage_decrypt_is_backup_error(self) -> None:
        """錯鑰匙碰啱過到 padding（~1/256）：openssl rc=0 但出亂碼 → 一定係 BackupError（確定性重現 flaky）。"""
        import subprocess
        from unittest import mock
        for junk in (b"\xec\x01\x99garbage", b"[1, 2]", b"not json"):
            fake = subprocess.CompletedProcess([], 0, stdout=junk, stderr=b"")
            with mock.patch.object(ob.subprocess, "run", return_value=fake):
                with self.assertRaises(ob.BackupError):
                    ob._decrypt_json(Path("x"), "k")

    def test_retention_deletes_unreferenced(self) -> None:
        old = ob.KEEP_GENERATIONS
        ob.KEEP_GENERATIONS = 2
        try:
            for i in range(4):
                (self.src / "top.txt").write_text(f"v{i}")
                self.run_backup()
            st = ob.read_state()
            self.assertEqual(len(st["generations"]), 2)
            self.assertEqual(len(list((self.remote / "manifests").glob("*.enc"))), 2)
            top_objs = list((self.remote / "objects" / "data" / "top.txt").glob("*"))
            self.assertEqual(len(top_objs), 2)          # 兩代各一份；更舊嘅已刪
        finally:
            ob.KEEP_GENERATIONS = old

    def test_unreadable_folder_never_rotates_out_the_complete_copy(self) -> None:
        """I320：連續幾晚有資料夾讀唔到，殘缺清單唔可以輪走最後一份完整副本，亦唔算成功。"""
        import os
        from unittest import mock
        locked = self.src / "locked"
        locked.mkdir()
        (locked / "keep.txt").write_text("重要")
        real = os.walk

        def walk(root, onerror=None, **kw):
            for d, dirs, files in real(root, **kw):
                if Path(d).name == "locked":
                    onerror(PermissionError(13, "denied", d))
                    continue
                yield d, dirs, files
        with mock.patch.object(ob, "KEEP_GENERATIONS", 2):
            self.run_backup()
            first = ob.read_state()
            orphan = "objects/data/locked/old.000"               # 上次中斷前已上傳、只喺 journal 有記錄
            (self.remote / orphan).parent.mkdir(parents=True, exist_ok=True)
            (self.remote / orphan).write_bytes(b"x")
            st = ob.read_state()
            top = next(g["name"] for g in st["last_manifest_groups"] if "top.txt" in g["name"])
            replaced = f"objects/{top}/old.000"                  # 同名組今次會重傳，journal 舊記錄會被覆蓋
            (self.remote / replaced).write_bytes(b"x")
            for box in (st, *st["profiles"].values()):
                box["pending"] = {"data/locked": {"fingerprint": "f", "objects": [{"key": orphan}]},
                                  top: {"fingerprint": "f", "objects": [{"key": replaced}]}}
            ob.write_state(st)
            with mock.patch.object(ob.os, "walk", walk):
                for i in range(4):
                    (self.src / "top.txt").write_text(f"v{i}")
                    self.run_backup()
            st = ob.read_state()
            self.assertTrue(st["last_summary"]["unreadable_directories"])
            self.assertEqual(st["last_success"], first["last_success"])
            self.assertIn(first["generations"][0], st["generations"])
            self.assertTrue(set(first["all_objects"]) <= set(st["all_objects"]))
            self.assertTrue((self.remote / orphan).exists())
            self.assertIn("data/locked", st["pending"])
            self.run_backup()                                     # 讀得返：照舊收返落兩代，孤兒亦收走
            self.assertFalse((self.remote / orphan).exists() or (self.remote / replaced).exists())
            self.assertEqual(len(ob.read_state()["generations"]), 2)

    def test_big_dir_split_by_prefix(self) -> None:
        old = ob.GROUP_SPLIT_BYTES
        ob.GROUP_SPLIT_BYTES = 10
        try:
            names = {g["name"] for g in ob.plan_groups(self.sources)}
            self.assertIn("data/B/2026-10", names)
        finally:
            ob.GROUP_SPLIT_BYTES = old

    def test_status_ignores_other_profiles(self):
        """Sol round 3 #1：切去未有紀錄嘅目的地／鑰匙，status 唔准用舊 profile 報新鮮或演練通過。"""
        self.run_backup()
        self.assertTrue(ob.cmd_drill(1, cfg=self.cfg, sources=self.sources)["ok"])
        other = dict(self.cfg, backend=f"local:{Path(self.tmp.name) / 'brand-new'}")
        orig = ob.load_config
        ob.load_config = lambda: other
        try:
            st = ob.status()
        finally:
            ob.load_config = orig
        self.assertFalse(st["fresh"])
        self.assertIsNone(st["last_success"])
        self.assertIsNone(st["last_drill_ok"])
        self.assertEqual(st["generations"], 0)
        other_key = Path(self.tmp.name) / "other.key"
        other_key.write_text("another key\n")
        ob.load_config = lambda: dict(self.cfg, key_file=str(other_key))
        try:
            st = ob.status()
        finally:
            ob.load_config = orig
        self.assertFalse(st["fresh"])
        self.assertIsNone(st["last_drill_ok"])

    def test_drill_finish_merges_concurrent_backup_generation(self):
        """Sol round 3 #1：演練期間備份成功提交新世代，演練收尾唔准用舊狀態蓋走佢。"""
        self.run_backup()
        orig = ob._remote_manifest
        fired = []

        def hooked(*a, **k):
            out = orig(*a, **k)
            if not fired:
                fired.append(1)
                (self.src / "A" / "one.json").write_text('{"a": 77}')
                self.run_backup()                 # 演練讀完 manifest 後、收尾前，備份提交咗新世代
            return out

        ob._remote_manifest = hooked
        try:
            rep = ob.cmd_drill(1, cfg=self.cfg, sources=self.sources)
        finally:
            ob._remote_manifest = orig
        self.assertTrue(fired)
        st = ob.read_state()
        prof = st["profiles"][st["profile_id"]]
        self.assertEqual(len(prof["generations"]), 2)
        self.assertEqual(len(st["generations"]), 2)
        self.assertEqual(prof["last_drill"]["generation"], rep["generation"])

    def test_status_freshness(self) -> None:
        orig = ob.load_config
        ob.load_config = lambda: self.cfg
        try:
            self.assertFalse(ob.status()["fresh"])
            self.run_backup()
            self.assertTrue(ob.status()["fresh"])
        finally:
            ob.load_config = orig


class FlakyBackend(ob.LocalBackend):
    """假後端：指定 key 前綴 put 時一定失敗（模擬 rclone timeout），記錄所有 put。"""

    def __init__(self, root, fail_prefix=None):
        super().__init__(root)
        self.fail_prefix = fail_prefix
        self.puts: list[str] = []

    def put(self, key, path):
        if self.fail_prefix and key.startswith(self.fail_prefix):
            raise ob.BackupError("rclone copyto 失敗：模擬 timeout")
        self.puts.append(key)
        super().put(key, path)


class UploadRobustnessTests(unittest.TestCase):
    setUp = OffsiteBackupTests.setUp
    tearDown = OffsiteBackupTests.tearDown

    def run_with(self, be, **kw):
        orig = ob.backend_for
        ob.backend_for = lambda spec: be
        try:
            return ob.cmd_run(cfg=self.cfg, sources=self.sources, **kw)
        finally:
            ob.backend_for = orig

    def manifest_keys(self):
        st = ob.read_state()
        return {o["key"] for g in st["last_manifest_groups"] for o in g["objects"]}

    def test_part_size_and_timeout_scaling(self) -> None:
        self.assertLessEqual(ob.PART_BYTES, 128 * 1024 * 1024)
        t_part = ob.upload_timeout(ob.PART_BYTES)
        self.assertLess(t_part, 3600)
        self.assertGreater(t_part, ob.PART_BYTES / (1024 * 1024))           # 至少容許 1MB/s
        self.assertLess(ob.upload_timeout(1000), ob.upload_timeout(100 * 1024 * 1024))
        self.assertEqual(ob.upload_timeout(10 ** 12), ob.TIMEOUT_CAP_S)

    def test_split_into_parts(self) -> None:
        old = ob.PART_BYTES
        ob.PART_BYTES = 1024
        try:
            import os as _os
            (self.src / "A" / "rand.bin").write_bytes(_os.urandom(5000))
            be = FlakyBackend(self.remote)
            self.run_with(be)
        finally:
            ob.PART_BYTES = old
        a_parts = [k for k in be.puts if k.startswith("objects/data/A/")]
        self.assertGreaterEqual(len(a_parts), 5)

    def test_rclone_timeout_becomes_backup_error_and_retries(self) -> None:
        calls = []
        orig_run, orig_sleep = ob.subprocess.run, ob.time.sleep
        ob.time.sleep = lambda s: None

        def boom(cmd, **kw):
            calls.append(kw.get("timeout"))
            raise ob.subprocess.TimeoutExpired(cmd, kw.get("timeout"))
        ob.subprocess.run = boom
        try:
            rb = ob.RcloneBackend.__new__(ob.RcloneBackend)
            rb.remote, rb.bin = "gdrive:X", "/bin/rclone"
            f = Path(self.tmp.name) / "p"
            f.write_bytes(b"x" * 10)
            with self.assertRaises(ob.BackupError) as cm:
                rb.put("k", f)
        finally:
            ob.subprocess.run, ob.time.sleep = orig_run, orig_sleep
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[0], ob.upload_timeout(10))
        self.assertIn("冇完成", str(cm.exception))

    def test_failed_group_keeps_manifest_consistent_and_run_continues(self) -> None:
        self.run_with(FlakyBackend(self.remote))                             # 第一代全成功
        (self.src / "A" / "one.json").write_text('{"a": 2}')                 # A 變咗
        (self.src / "B" / "2026-10-01 X" / "g.csv").write_text("n\n")        # B 都變咗
        be = FlakyBackend(self.remote, fail_prefix="objects/data/A/")
        res = self.run_with(be)
        self.assertEqual([f["name"] for f in res["failed_groups"]], ["data/A"])
        self.assertGreaterEqual(res["uploaded_groups"], 1)                   # 其餘照做
        for key in self.manifest_keys():                                     # manifest 冇指住唔存在嘅 object
            self.assertTrue((self.remote / key).exists(), key)
        st = ob.read_state()
        a = next(g for g in st["last_manifest_groups"] if g["name"] == "data/A")
        self.assertTrue(a["objects"])                                       # 帶舊版
        # 失敗唔更新 last_success（健康檢查要嗌）
        self.assertNotEqual(st["last_success"], None)
        # 下次 run（網絡好返）A 會重試成功
        res2 = self.run_with(FlakyBackend(self.remote))
        self.assertFalse(res2["failed_groups"])
        self.assertEqual(res2["uploaded_groups"], 1)

    def test_stale_group_keeps_its_own_file_list(self) -> None:
        """改名之後打包失敗：舊包要配舊清單，還原演練先唔會搵一個從來冇打包過嘅檔。"""
        self.run_with(FlakyBackend(self.remote))
        (self.src / "A" / "one.json").rename(self.src / "A" / "renamed.json")
        be = FlakyBackend(self.remote, fail_prefix="objects/data/A/")
        seen = []
        original = ob._encrypt_json
        ob._encrypt_json = lambda obj, *a, **k: (seen.append(obj), original(obj, *a, **k))[1]
        try:
            self.run_with(be)
        finally:
            ob._encrypt_json = original
        group = next(g for g in seen[-1]["groups"] if g["name"] == "data/A")
        names = [f[0] for f in group["files"]]
        self.assertTrue(group["stale"])
        self.assertTrue(any(n.endswith("one.json") for n in names), names)
        self.assertFalse(any(n.endswith("renamed.json") for n in names), names)

    def test_failed_new_group_not_in_manifest(self) -> None:
        be = FlakyBackend(self.remote, fail_prefix="objects/data/A/")
        res = self.run_with(be)
        self.assertEqual(len(res["failed_groups"]), 1)
        self.assertNotIn("data/A", {g["name"] for g in ob.read_state()["last_manifest_groups"]})
        for key in self.manifest_keys():
            self.assertTrue((self.remote / key).exists(), key)

    def test_resume_after_crash_skips_uploaded_groups(self) -> None:
        class Crash(FlakyBackend):
            def put(self, key, path):
                if key.startswith("objects/data/B/") and not key.endswith(".enc"):
                    raise KeyboardInterrupt()            # 非 BackupError = 整個 run 死（斷電／被殺）
                super().put(key, path)
        be1 = Crash(self.remote)
        with self.assertRaises(KeyboardInterrupt):
            self.run_with(be1)
        self.assertTrue(ob.read_state().get("pending"))     # journal 已寫
        uploaded_before = [k for k in be1.puts if k.startswith("objects/")]
        be2 = FlakyBackend(self.remote)
        res = self.run_with(be2)
        self.assertEqual(res["resumed_groups"], len(uploaded_before))
        reup = [k for k in be2.puts if k.startswith("objects/")]
        self.assertFalse(set(reup) & set(uploaded_before))   # 唔重傳
        self.assertFalse(ob.read_state()["pending"])
        for key in self.manifest_keys():
            self.assertTrue((self.remote / key).exists(), key)

    def _crash_midway(self):
        class Crash(FlakyBackend):
            def put(self, key, path):
                if key.startswith("objects/data/B/") and not key.endswith(".enc"):
                    raise KeyboardInterrupt()
                super().put(key, path)
        be = Crash(self.remote)
        with self.assertRaises(KeyboardInterrupt):
            self.run_with(be)
        return [k for k in be.puts if k.startswith("objects/")]

    def test_pending_journal_from_other_profile_not_reused(self) -> None:
        self._crash_midway()
        st = ob.read_state()
        self.assertTrue(st["profiles"][st["profile_id"]]["pending"])   # journal 喺目前 profile
        other = Path(self.tmp.name) / "other-remote"
        cfg2 = dict(self.cfg, backend=f"local:{other}")                 # 另一個目的地
        res = ob.cmd_run(cfg=cfg2, sources=self.sources)
        self.assertEqual(res["resumed_groups"], 0)
        self.assertEqual(res["uploaded_groups"], 3)
        # 原本 profile 嘅 journal 唔受影響，返去原目的地照樣可以續傳
        res = self.run_with(FlakyBackend(self.remote))
        self.assertGreaterEqual(res["resumed_groups"], 1)

    def test_origin_main_state_with_toplevel_pending_is_migrated(self) -> None:
        """origin/main 舊碼寫嘅 state：頂層 pending、冇 profiles／profile_id。新碼第一次跑唔可以沿用（鑰匙未能確認）、
        唔可以爆，要保留落 legacy_unverified，之後成功並清走 pending。"""
        self.run_with(FlakyBackend(self.remote))                        # 先有一代成功
        (self.src / "A" / "one.json").write_text('{"a": 5}')
        (self.src / "B" / "2026-10-01 X" / "g.csv").write_text("n\n")
        self._crash_midway()
        st = ob.read_state()
        legacy = {k: v for k, v in st["profiles"][st["profile_id"]].items()}
        self.assertTrue(legacy["pending"])
        ob.write_state(legacy)                                          # 模擬舊碼嘅 state 形狀
        self.assertNotIn("profiles", ob.read_state())
        res = self.run_with(FlakyBackend(self.remote))
        self.assertEqual(res["resumed_groups"], 0)                      # 未驗證 → 唔沿用
        self.assertEqual(res["uploaded_groups"], 3)                     # 冇驗證 → 全部重傳
        new = ob.read_state()
        self.assertIn("legacy_unverified", new["profiles"])
        self.assertTrue(new["profiles"]["legacy_unverified"]["pending"])  # 舊 journal 保留俾人查
        self.assertEqual(new["pending"], {})
        self.assertEqual(new["profiles"][new["profile_id"]]["pending"], {})
        for key in self.manifest_keys():
            self.assertTrue((self.remote / key).exists(), key)


if __name__ == "__main__":
    unittest.main()


class OffsiteSafetyTests(OffsiteBackupTests):
    """Sol 覆核：缺來源唔可以令舊副本被刪；新機用遠端 LATEST 還原；零組演練唔算過。"""

    def test_missing_source_is_carried_not_dropped(self):
        extra = Path(self.tmp.name) / "disk"
        (extra / "log").mkdir(parents=True)
        (extra / "log" / "a.jsonl").write_text("{}\n")
        self.sources = [("data", self.src), ("disk", extra)]
        old = ob.KEEP_GENERATIONS
        ob.KEEP_GENERATIONS = 2
        try:
            self.run_backup()
            import shutil
            shutil.move(str(extra), str(extra) + ".unplugged")          # 外置碟冇插
            for _ in range(3):
                s = self.run_backup()
            self.assertEqual(s["carried_groups"], 1)
            self.assertEqual(s["absent_sources"], ["disk"])
            disk_objs = list((self.remote / "objects" / "disk").rglob("*"))
            self.assertTrue([p for p in disk_objs if p.is_file()])        # 舊副本仲喺度
        finally:
            ob.KEEP_GENERATIONS = old

    def test_restore_on_fresh_machine_uses_remote_latest(self):
        self.run_backup()
        ob.STATE.unlink()                                                  # 本機 state 冇咗
        dest = Path(self.tmp.name) / "restored"
        res = ob.cmd_restore(dest, cfg=self.cfg)
        self.assertEqual(res["groups"], 3)
        self.assertEqual((dest / "data" / "A" / "one.json").read_text(), '{"a": 1}')
        with self.assertRaises(ob.BackupError):                            # 唔覆蓋非空資料夾
            ob.cmd_restore(dest, cfg=self.cfg)

    def test_key_file_created_private(self):
        key = Path(self.tmp.name) / "new.key"
        old = ob.CONFIG
        ob.CONFIG = Path(self.tmp.name) / "cfg.json"
        try:
            ob.cmd_init(f"local:{self.remote}", key)
        finally:
            ob.CONFIG = old
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)


class RcloneBackendTests(OffsiteBackupTests):
    """用假 rclone（喺本機資料夾模擬 copyto／deletefile）行一次完整備份同還原。"""

    def setUp(self):
        super().setUp()
        t = Path(self.tmp.name)
        fake_root = t / "gdrive"
        fake_root.mkdir()
        bindir = t / "bin"
        bindir.mkdir()
        script = bindir / "rclone"
        script.write_text(f"""#!/usr/bin/env python3
import shutil, sys, os
from pathlib import Path
root = Path({str(fake_root)!r})
args = [a for a in sys.argv[1:] if not a.startswith("--") and not a.isdigit()]
def real(x):
    return root / x.split(":", 2)[-1] if x.startswith("gdrive:") else Path(x)
if args[0] == "copyto":
    dst = real(args[2]); dst.parent.mkdir(parents=True, exist_ok=True)
    src = real(args[1])
    if not src.exists():
        print("object not found", file=sys.stderr); sys.exit(3)
    shutil.copyfile(src, dst)
elif args[0] == "deletefile":
    p = real(args[1])
    if not p.exists():
        print("object not found", file=sys.stderr); sys.exit(4)
    p.unlink()
""")
        script.chmod(0o755)
        self._path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{bindir}:{self._path}"
        self.cfg = self.cfg | {"backend": "rclone:gdrive:WongChoiBackup"}
        self.remote = fake_root / "WongChoiBackup"
        self._sleep = ob.time.sleep
        ob.time.sleep = lambda s: None

    def tearDown(self):
        os.environ["PATH"] = self._path
        ob.time.sleep = self._sleep
        super().tearDown()


class SystemStateTests(unittest.TestCase):
    """系統狀態：抄（保留 mtime、唔包鑰匙）→ place 放返原位；新機用戶名唔同會換 home；預設唔覆蓋。"""

    def test_stage_and_place_with_home_remap(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            old_home = t / "Users" / "imac"
            (old_home / "state").mkdir(parents=True)
            (old_home / ".wongchoi_notify.env").write_text("TOKEN=x")
            (old_home / "state" / "a.json").write_text("{}")
            (old_home / "state" / "merge-01.json").write_text("big")
            items = [("home", old_home, [".wongchoi_notify.env", ".wongchoi_offsite.key"]),
                     ("st", old_home / "state", ["*.json"])]
            (old_home / ".wongchoi_offsite.key").write_text("SECRET")
            saved_home = ob.HOME
            ob.HOME = old_home
            try:
                root = ob.stage_system(t / "work", items)
            finally:
                ob.HOME = saved_home
            self.assertTrue((root / "home" / ".wongchoi_offsite.key").exists())   # 呢個 test 嘅 items 叫佢包
            self.assertFalse((root / "st" / "merge-01.json").exists())            # 發佈暫存唔包
            self.assertNotIn(".wongchoi_offsite.key", [n for _, _, g in ob.SYSTEM_ITEMS for n in g])  # 正式清單冇鑰匙
            new_home = t / "Users" / "kelvin"
            new_home.mkdir(parents=True)
            ob.HOME = new_home
            try:
                res = ob.place_system(t / "work")
                again = ob.place_system(t / "work")
            finally:
                ob.HOME = saved_home
            self.assertEqual((new_home / ".wongchoi_notify.env").read_text(), "TOKEN=x")
            self.assertEqual((new_home / "state" / "a.json").read_text(), "{}")
            self.assertEqual(oct((new_home / ".wongchoi_notify.env").stat().st_mode & 0o777), "0o600")
            self.assertGreaterEqual(res["placed"], 3)
            self.assertEqual(again["placed"], 0)                                   # 預設唔覆蓋


def test_missing_source_after_key_switch_uses_matching_generation(tmp_path, monkeypatch):
    src = tmp_path / 'source'
    src.mkdir()
    (src / 'a').write_text('original')
    key1, key2 = tmp_path / 'key1', tmp_path / 'key2'
    key1.write_text('key-one')
    key2.write_text('key-two')
    cfg = {'backend': f'local:{tmp_path / "remote"}', 'key_file': str(key1)}
    monkeypatch.setattr(ob, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(ob, '_workroot', lambda *args: tmp_path)
    sources = [('disk', src)]
    ob.cmd_run(cfg=cfg, sources=sources)
    src.rename(tmp_path / 'unplugged')
    import pytest
    with pytest.raises(ob.BackupError, match='新備份組合缺少來源'):
        ob.cmd_run(cfg=cfg | {'key_file': str(key2)}, sources=sources)
    (tmp_path / 'unplugged').rename(src)
    ob.cmd_run(cfg=cfg | {'key_file': str(key2)}, sources=sources)
    src.rename(tmp_path / 'unplugged')
    assert ob.cmd_run(dry_run=True, cfg=cfg, sources=sources)['carried_groups'] == 1
    assert ob.cmd_run(cfg=cfg, sources=sources)['carried_groups'] == 1
    out = tmp_path / 'restore'
    ob.cmd_restore(out, cfg=cfg)
    assert (out / 'disk' / 'a').read_text() == 'original'


def test_restore_and_drill_with_key_a_after_key_b_backup_without_rerun(tmp_path, monkeypatch):
    """Sol #1：A 備份後換 B 備份，未再用 A 跑備份、甚至冇本機 state，揸 A 還原／演練仍讀到 A 嗰代。"""
    src = tmp_path / "src"
    src.mkdir()
    (src / "note.txt").write_text("from-A")
    key_a, key_b = tmp_path / "a.key", tmp_path / "b.key"
    key_a.write_text("key-a\n")
    key_b.write_text("key-b\n")
    remote = tmp_path / "remote"
    cfg_a = {"backend": f"local:{remote}", "key_file": str(key_a)}
    cfg_b = {"backend": f"local:{remote}", "key_file": str(key_b)}
    monkeypatch.setattr(ob, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(ob, "_workroot", lambda *args: tmp_path)
    sources = [("data", src)]

    gen_a = ob.cmd_run(cfg=cfg_a, sources=sources)["generation"]
    (src / "note.txt").write_text("from-B")
    gen_b = ob.cmd_run(cfg=cfg_b, sources=sources)["generation"]
    assert gen_a != gen_b
    assert (remote / "manifests" / "LATEST").read_text().strip() == gen_b
    (tmp_path / "state.json").unlink()

    # 新機無本機 state、未再用 A 跑備份：揸 A 演練同預設還原都讀到 A
    (src / "note.txt").write_text("from-A")   # drill 會同來源比對
    rep_a = ob.cmd_drill(1, cfg=cfg_a, sources=sources)
    assert rep_a["ok"] and rep_a["generation"] == gen_a
    out_a = tmp_path / "restore_a"
    res_a = ob.cmd_restore(out_a, cfg=cfg_a)
    assert res_a["generation"] == gen_a
    assert (out_a / "data" / "note.txt").read_text() == "from-A"

    # 兼容舊版：刪走按鑰匙嘅 LATEST，會跌返共用 LATEST 並驗證解密（共用指住 B → A 解唔到報錯）
    (remote / ob._latest_key(key_a)).unlink()
    import pytest
    with pytest.raises(ob.BackupError):
        ob.cmd_restore(tmp_path / "restore_fail", cfg=cfg_a)
    # 共用 LATEST 指住 A 時，冇按鑰匙檔仍可透過 fallback 還原
    (remote / "manifests" / "LATEST").write_text(gen_a + "\n")
    out_legacy = tmp_path / "restore_legacy"
    assert ob.cmd_restore(out_legacy, cfg=cfg_a)["generation"] == gen_a
    assert (out_legacy / "data" / "note.txt").read_text() == "from-A"


import subprocess  # noqa: E402
from unittest import mock  # noqa: E402


class EncryptManifestTests(unittest.TestCase):
    """2026-12-01：manifest 加密失敗要保留原因、重試一次、唔依賴目標目錄喺加密嗰刻可寫。"""

    def test_failure_message_keeps_openssl_stderr_and_retries(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 1, b"", b"bad decrypt-ish error")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ob.subprocess, "run", side_effect=fake_run):
            key = Path(d) / "k"
            key.write_text("x")
            with self.assertRaises(ob.BackupError) as cm:
                ob._encrypt_json({"a": 1}, str(key), Path(d) / "m.enc")
        self.assertEqual(len(calls), 2)
        self.assertIn("bad decrypt-ish error", str(cm.exception))
        self.assertIn("rc=1", str(cm.exception))

    def test_success_writes_target_even_if_created_late(self):
        with tempfile.TemporaryDirectory() as d:
            key = Path(d) / "k"
            key.write_text("secret")
            target = Path(d) / "later" / "m.enc"          # 父目錄未存在
            ob._encrypt_json({"a": 1}, str(key), target)
            self.assertTrue(target.exists() and target.stat().st_size > 0)
            self.assertEqual(ob._decrypt_json(target, str(key)), {"a": 1})


def test_skips_rebuildable_and_staging_directories(tmp_path):
    for dirname in ("Dashboard_Snapshot", ".compress-staging", "keep"):
        folder = tmp_path / dirname
        folder.mkdir()
        (folder / "a").write_text("data")
    groups = ob.plan_groups([("data", tmp_path)])
    assert all("Dashboard_Snapshot" not in g["name"] and ".compress-staging" not in g["name"] for g in groups)
    assert any("keep" in g["name"] for g in groups)


def test_pack_preserves_tar_error_if_listing_disappears(tmp_path, monkeypatch):
    import subprocess
    import pytest
    monkeypatch.setattr(ob, "_zstd", lambda: "zstd")
    (tmp_path / "x").write_text("x")
    def fail(*args, **kwargs):
        (tmp_path / "files.txt").unlink(missing_ok=True)
        return subprocess.CompletedProcess([], 2, "", "tar: Cannot stat")
    monkeypatch.setattr(ob.subprocess, "run", fail)
    with pytest.raises(ob.BackupError, match="Cannot stat"):
        ob.pack({"base": str(tmp_path), "name": "test"}, [["x"]], "key", tmp_path)


def test_pack_retry_rejects_deleted_file(tmp_path, monkeypatch):
    import subprocess
    import pytest
    root = tmp_path / "source"
    root.mkdir()
    for name in ("a", "b", "c"):
        (root / name).write_text(name)
    group = {"name": "data", "base": str(root), "members": ["a", "b", "c"]}
    files = ob.file_list(group)
    monkeypatch.setattr(ob, "_zstd", lambda: "zstd")
    def run(*args, **kwargs):
        (root / "a").unlink()
        return subprocess.CompletedProcess([], 1, "", "tar: Cannot stat")
    monkeypatch.setattr(ob.subprocess, "run", run)
    with pytest.raises(ob.SourceChanged):
        ob.pack(group, files, "key", tmp_path)
    assert len(files) == 3


def test_workroot_uses_local_until_reserve(monkeypatch, tmp_path):
    from collections import namedtuple
    monkeypatch.setattr(ob.tempfile, 'gettempdir', lambda: str(tmp_path))
    usage = namedtuple('usage', 'total used free')
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda path: usage(0, 0, 12 * 1024**3))
    assert ob._workroot(1024**3) == tmp_path
    monkeypatch.setattr(ob.os.path, 'ismount', lambda path: False)
    import pytest
    with pytest.raises(ob.BackupError):
        ob._workroot(3 * 1024**3)


def test_workroot_external_capacity_and_reserve_boundary(monkeypatch, tmp_path):
    from collections import namedtuple
    import pytest
    usage = namedtuple("usage", "total used free")
    local, external = tmp_path / "local", tmp_path / "external"
    local.mkdir()
    monkeypatch.setattr(ob.tempfile, "gettempdir", lambda: str(local))
    monkeypatch.setattr(ob, "SCRATCH", external)
    monkeypatch.setattr(ob.os.path, "ismount", lambda path: True)
    free = {local: 10 * 1024**3 + 100, external: 200}
    monkeypatch.setattr(ob.shutil, "disk_usage", lambda path: usage(0, 0, free[Path(path)]))
    assert ob._workroot(100) == local
    assert ob._workroot(200) == external
    free[external] = 199
    with pytest.raises(ob.BackupError, match="外置碟空間亦不足"):
        ob._workroot(200)
    free[external] = 200
    assert ob._workroot(200) == external


def test_oserror_records_failed_state(monkeypatch, tmp_path):
    import pytest
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(ob, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(ob, 'backend_for', lambda name: object())
    monkeypatch.setattr(ob, '_lock', lambda: open(tmp_path / 'lock', 'w'))
    monkeypatch.setattr(ob, '_run_locked', lambda *args: (_ for _ in ()).throw(OSError('disk error')))
    with pytest.raises(OSError):
        ob.cmd_run(cfg={'backend': 'test'})
    manifests = list(tmp_path.glob('runs/central/*/offsite-backup/attempt-*.json'))
    assert len(manifests) == 1
    assert 'disk error' in manifests[0].read_text()


def test_pack_rejects_missing_or_empty_source(tmp_path):
    import pytest
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'data').write_text('x')
    group = ob.plan_groups([('test', root)])[0]
    files = ob.file_list(group)
    (root / 'data').unlink()
    with pytest.raises(ob.BackupError):
        ob.pack(group, files, 'unused', tmp_path)
    with pytest.raises(ob.BackupError):
        ob.pack(group, [], 'unused', tmp_path)


def test_empty_source_opt_in_and_snapshot_loss(tmp_path, monkeypatch):
    import pytest
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'empty').mkdir()
    key = tmp_path / 'key'
    key.write_text('test')
    cfg = {'backend': 'local:' + str(tmp_path / 'remote'), 'key_file': str(key)}
    monkeypatch.setattr(ob, 'STATE', tmp_path / 'state')
    monkeypatch.setattr(ob, '_workroot', lambda *args: tmp_path)
    be = ob.backend_for(cfg['backend'])
    assert ob._run_locked(True, cfg, be, [('data', root, True)])['files'] == 0
    with pytest.raises(ob.BackupError, match='來源為空'):
        ob._run_locked(True, cfg, be, [('data', root)])
    for i in range(4):
        (root / str(i)).write_text('x')
    original = ob.file_list
    def disappearing(group):
        files = original(group)
        if group['name'].endswith('/3'):
            for i in range(3):
                (root / str(i)).unlink()
        return files
    monkeypatch.setattr(ob, 'file_list', disappearing)
    with pytest.raises(ob.BackupError, match='下跌'):
        ob._run_locked(True, cfg, be, [('data', root)])


def test_changed_retry_never_publishes_latest(tmp_path, monkeypatch):
    import pytest
    root = tmp_path / "source"
    root.mkdir()
    (root / "a").write_text("a")
    key = tmp_path / "key"
    key.write_text("key")
    cfg = {"backend": "local:" + str(tmp_path / "remote"), "key_file": str(key)}
    monkeypatch.setattr(ob, "STATE", tmp_path / "state")
    monkeypatch.setattr(ob, "_workroot", lambda *args: tmp_path)
    monkeypatch.setattr(ob, "pack", lambda *args: (_ for _ in ()).throw(ob.SourceChanged("changed")))
    with pytest.raises(ob.SourceChanged):
        ob._run_locked(False, cfg, ob.backend_for(cfg["backend"]), [("data", root)])
    assert not (tmp_path / "remote" / "manifests" / "LATEST").exists()
    assert not list((tmp_path / "remote").rglob("LATEST.*"))


def test_group_relists_after_disappearance(tmp_path, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    data = root / 'data'
    data.mkdir()
    (data / 'a').write_text('a')
    (data / 'b').write_text('b')
    group = ob.plan_groups([('test', root)])[0]
    files = ob.file_list(group)
    (data / 'a').unlink()
    ob._validate_with_relisting(group, files)
    assert [row[0] for row in files] == ['data/b']
    calls = []
    def fake_pack(group, listed, key, work):
        calls.append(list(listed))
        if len(calls) == 1:
            (data / 'b').rename(data / 'c')
            raise ob.SourceChanged('renamed')
        part = work / 'part.000'
        part.write_text('packed')
        return [part]
    monkeypatch.setattr(ob, 'pack', fake_pack)
    ob._pack_with_relisting(group, files, 'key', tmp_path)
    assert len(calls) == 2
    assert [row[0] for row in files] == ['data/c']


def test_group_relisting_fails_after_three_attempts(tmp_path, monkeypatch):
    import pytest
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'a').write_text('a')
    group = ob.plan_groups([('test', root)])[0]
    files = ob.file_list(group)
    attempts = []
    def fail(*args):
        attempts.append(1)
        raise ob.SourceChanged('changed')
    monkeypatch.setattr(ob, 'pack', fail)
    with pytest.raises(ob.SourceChanged, match='changed'):
        ob._pack_with_relisting(group, files, 'key', tmp_path)
    assert len(attempts) == 3


def test_content_change_during_pack_is_accepted_without_retry(tmp_path, monkeypatch):
    """控制資料夾成日寫：內容郁過（檔案仍在）唔可以令備份重試或者中止。"""
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'a').write_text('a')
    group = ob.plan_groups([('test', root)])[0]
    files = ob.file_list(group)
    calls = []

    def fake_pack(*args):
        calls.append(1)
        (root / 'a').write_text('changed while packing')
        return []
    monkeypatch.setattr(ob, 'pack', fake_pack)
    assert ob._pack_with_relisting(group, files, 'key', tmp_path) == []
    assert len(calls) == 1


def test_plain_io_error_fails_only_that_group(tmp_path, monkeypatch):
    import pytest
    root = tmp_path / 'source'
    root.mkdir()
    (root / 'a').write_text('a')
    group = ob.plan_groups([('test', root)])[0]

    def denied(*args):
        raise PermissionError('denied')
    monkeypatch.setattr(ob, 'pack', denied)
    with pytest.raises(ob.BackupError) as caught:
        ob._pack_with_relisting(group, ob.file_list(group), 'key', tmp_path)
    assert not isinstance(caught.value, ob.SourceChanged)   # SourceChanged 會中止成個 run


def test_cmd_run_writes_banner_before_started_at_with_microseconds(monkeypatch, tmp_path):
    from datetime import datetime, timezone
    import io
    import json

    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    monkeypatch.setattr(ob, 'STATE', tmp_path / 'state.json')
    monkeypatch.setattr(ob, 'backend_for', lambda name: object())
    monkeypatch.setattr(ob, '_lock', lambda: io.StringIO())

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 23, 4, 0, 5, 543210, tzinfo=tz or timezone.utc)

    monkeypatch.setattr(ob, 'datetime', FixedDatetime)

    seen_banner = []
    running_docs = []

    class SpyStderr(io.StringIO):
        def write(self, s):
            if 'offsite backup' in s:
                seen_banner.append(list(tmp_path.glob('runs/central/*/offsite-backup/attempt-*.json')))
            return super().write(s)

    monkeypatch.setattr(ob.sys, 'stderr', SpyStderr())

    def fake_run_locked(*args):
        for path in tmp_path.glob('runs/central/*/offsite-backup/attempt-*.json'):
            running_docs.append(json.loads(path.read_text(encoding='utf-8')))
        return {'failed_groups': []}

    monkeypatch.setattr(ob, '_run_locked', fake_run_locked)
    ob.cmd_run(cfg={'backend': 'test'})

    assert seen_banner == [[]]
    assert len(running_docs) == 1
    assert datetime.fromisoformat(running_docs[0]['started_at']).microsecond == 543210


import pytest  # noqa: E402


def _utc(text):
    from datetime import datetime, timezone
    return datetime.fromisoformat(text).replace(tzinfo=timezone.utc)


def _health_offsite(st: dict):
    """將 status() 真輸出交俾健康.sh 原文嘅 PYOFF 段落跑。→ (rc, 輸出)。"""
    import json
    import re
    import subprocess
    script = (Path(__file__).resolve().parents[3] / "健康.sh").read_text(encoding="utf-8")
    body = re.search(r"<<'PYOFF'\n(.*?)\nPYOFF", script, re.S).group(1)
    proc = subprocess.run([sys.executable, "-", json.dumps(st, ensure_ascii=False)], input=body,
                          capture_output=True, text=True)
    return proc.returncode, proc.stdout


def _put_attempt(tmp_path, day, num, rec):
    """寫一份 attempt；dict 會補齊 offsite_receipt 要求嘅時間欄（started_at 同日、completed_at 之後）。"""
    import json
    d = tmp_path / "control" / "runs" / "central" / day / "offsite-backup"
    d.mkdir(parents=True, exist_ok=True)
    if isinstance(rec, dict):
        rec = {"started_at": f"{day}T01:00:00+00:00", "status": rec.get("state"), **rec}
        if rec["state"] != "running":
            rec.setdefault("completed_at", f"{day}T02:00:00+00:00")
        rec = json.dumps(rec)
    (d / f"attempt-{num}.json").write_text(rec)
    return d / f"attempt-{num}.json"


def _status_env(monkeypatch, tmp_path, with_state=False, attempt=None, state_bytes=None):
    """本機造 state／attempt，status() 只讀本機。attempt = (日, 號, dict)。"""
    import json
    key = tmp_path / "k.key"
    key.write_text("secret-key\n")
    cfg = {"backend": f"local:{tmp_path / 'remote'}", "key_file": str(key)}
    (tmp_path / "offsite.json").write_text(json.dumps(cfg))
    monkeypatch.setattr(ob, "CONFIG", tmp_path / "offsite.json")
    monkeypatch.setattr(ob, "STATE", tmp_path / "state.json")
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    if state_bytes is not None:
        (tmp_path / "state.json").write_bytes(state_bytes)
    elif with_state:
        ident = json.dumps([cfg["backend"], ob._key_fingerprint(key)], separators=(",", ":"))
        prof = {"backend": cfg["backend"], "last_success": "2026-12-29T00:00:00+00:00"}
        (tmp_path / "state.json").write_text(json.dumps({"profiles": {ident: prof}}))
    if attempt:
        _put_attempt(tmp_path, *attempt)
    return _utc("2026-12-29 12:00")


def test_status_local_state_fields_normal_not_flagged(monkeypatch, tmp_path):
    now = _status_env(monkeypatch, tmp_path, with_state=True, attempt=("2026-12-29", 1, {"state": "ok"}))
    st = ob.status(now=now)
    assert (st["state_valid"], st["last_attempt_state"]) == (True, "ok")
    assert "publication_pending" not in st             # 本機分唔到，唔輸出
    rc, out = _health_offsite(st)
    assert "❌" not in out and "publication_pending" not in out


def test_status_missing_data_is_not_flagged(monkeypatch, tmp_path):
    now = _status_env(monkeypatch, tmp_path)           # 冇 state、冇 attempt
    st = ob.status(now=now)
    assert st["state_valid"] is None and st["last_attempt_state"] is None
    _, out = _health_offsite(st)
    assert "狀態檔無法核實" not in out and "最近一次執行" not in out


def test_status_corrupt_state_flags(monkeypatch, tmp_path):
    now = _status_env(monkeypatch, tmp_path, state_bytes=b"{not json")
    st = ob.status(now=now)
    assert st["state_valid"] is False
    rc, out = _health_offsite(st)
    assert rc == 20 and "state_valid=false" in out


def test_status_non_utf8_state_does_not_crash(monkeypatch, tmp_path):
    now = _status_env(monkeypatch, tmp_path, state_bytes=b'{"a": "\xff\xfe"}')
    st = ob.status(now=now)                            # 唔可以拋 UnicodeDecodeError
    assert st["state_valid"] is False


@pytest.mark.parametrize("s2,s10,expect", [("ok", "failed", "failed"), ("failed", "ok", "ok")])
def test_status_attempt_numeric_order_uses_receipt(monkeypatch, tmp_path, s2, s10, expect):
    """attempt-2 同 attempt-10 狀態相反：要揀 10（數值），字串排序會揀 2。舊日紀錄唔影響。"""
    now = _status_env(monkeypatch, tmp_path, attempt=("2026-12-28", 1, {"state": "failed" if expect == "ok" else "ok"}))
    _put_attempt(tmp_path, "2026-12-29", 2, {"state": s2})
    _put_attempt(tmp_path, "2026-12-29", 10, {"state": s10})
    st = ob.status(now=now)
    assert st["last_attempt_state"] == expect
    rc, out = _health_offsite(st)
    if expect == "failed":
        assert rc == 20 and "最近一次執行狀態：failed" in out
    else:
        assert "最近一次執行狀態" not in out


def test_status_running_alive_vs_dead_pid_and_unreadable_attempt(monkeypatch, tmp_path):
    now = _status_env(monkeypatch, tmp_path, with_state=True,
                      attempt=("2026-12-29", 1, {"state": "running", "pid": os.getpid()}))
    assert ob.status(now=now)["last_attempt_state"] == "running"
    f = _put_attempt(tmp_path, "2026-12-29", 1, {"state": "running", "pid": 99999999})   # 中途被殺
    assert ob.status(now=now)["last_attempt_state"] == "invalid"
    f.write_text("garbage")
    assert ob.status(now=now)["last_attempt_state"] == "invalid"
    # 重跑：status 冇副作用，連續兩次一樣
    assert ob.status(now=now) == ob.status(now=now)


# 悉尼：2026-12 係夏令（UTC+11）；2027-04-04 星期日 03:00 轉返標準時間（UTC+10）；2027-10-03 星期日 02:00 轉夏令。
@pytest.mark.parametrize("drill_at,now,overdue", [
    (None, "2026-12-28 10:00", None),                     # 從未演練：照舊寫法（只報未做過，唔計逾期）
    ("2026-12-19 22:00", "2026-12-26 18:00", False),      # 星期日 05:00 班仲跑緊備份、未到演練
    ("2026-12-19 22:00", "2026-12-28 04:00", False),      # 星期一 15:00：部機瞓咗遲跑，仍喺寬限內
    ("2026-12-19 22:00", "2026-12-28 06:00", True),       # 星期一 17:00：寬限過咗都冇演練 = 逾期
    ("2026-12-27 20:00", "2026-12-29 00:00", False),      # 星期日深夜先跑、星期一 07:00 先演練完
    ("2027-10-02 17:30", "2027-10-05 00:00", False),      # 轉夏令嗰個星期日 04:30 演練（固定 +10 會誤判逾期）
    ("2027-04-03 18:30", "2027-04-06 00:00", False),      # 轉標準時間嗰個星期日 04:30 演練
    ("2027-04-03 17:30", "2027-04-06 00:00", True),       # 同日 03:30（早過 04:00 班）唔算嗰班
])
def test_status_drill_overdue_follows_sunday_schedule(monkeypatch, tmp_path, drill_at, now, overdue):
    import json
    from datetime import datetime, timedelta

    src = tmp_path / "src" / "A"
    src.mkdir(parents=True)
    (src / "one.json").write_text('{"a": 1}')
    key = tmp_path / "k.key"
    key.write_text("secret-key\n")
    cfg = {"backend": f"local:{tmp_path / 'remote'}", "key_file": str(key)}
    (tmp_path / "offsite.json").write_text(json.dumps(cfg))
    monkeypatch.setattr(ob, "CONFIG", tmp_path / "offsite.json")
    monkeypatch.setattr(ob, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(ob, "_workroot", lambda *args: tmp_path)
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    sources = [("data", tmp_path / "src")]

    def at(when, fn):
        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                return when.astimezone(tz) if tz else when.astimezone().replace(tzinfo=None)
        with monkeypatch.context() as m:
            m.setattr(ob, "datetime", Frozen)
            return fn()

    now = _utc(now)
    if drill_at:
        drill_at = _utc(drill_at)
        at(drill_at - timedelta(hours=1), lambda: ob.cmd_run(cfg=cfg, sources=sources))
        assert at(drill_at, lambda: ob.cmd_drill(1, cfg=cfg, sources=sources))["ok"]
    at(now - timedelta(hours=2), lambda: ob.cmd_run(cfg=cfg, sources=sources))   # 備份新鮮，只考演練
    st = ob.status(now=now)
    assert st["fresh"] is True
    assert st["drill_overdue"] is overdue
    rc, out = _health_offsite(st)
    assert rc == (10 if overdue else 0), out
    assert ("演練逾期" in out) is bool(overdue)
    if drill_at is None:
        assert "未做過" in out
