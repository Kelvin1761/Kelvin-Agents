"""job_freshness：新鮮／過期／自癒／最新 run 寫住 failed／未登記照睇退出碼。"""
from __future__ import annotations

import json
import os
import plistlib
import sys
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import job_freshness as jf  # noqa: E402


class JobFreshnessTests(unittest.TestCase):
    def setUp(self):
        self.sleep_patch = patch.object(jf, "sleep_windows", return_value=None)
        self.sleep_patch.start()
        self.addCleanup(self.sleep_patch.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self._reg = dict(jf.REGISTRY)
        self._plist_dir = jf.PLIST_DIR
        jf.PLIST_DIR = self.t / "LaunchAgents"     # 唔好讀到真 ~/Library/LaunchAgents
        jf.PLIST_DIR.mkdir()
        jf.REGISTRY.clear()
        jf.REGISTRY.update({
            "x.log": ([str(self.t / "x.log")], 2),
            "x.manifest": ([str(self.t / "runs" / "*" / "attempt-*.json")], 2),
        })

    def tearDown(self):
        jf.REGISTRY.clear()
        jf.REGISTRY.update(self._reg)
        jf.PLIST_DIR = self._plist_dir
        self.tmp.cleanup()

    def test_nba_warmup_retry_lock_and_exit_75_are_bad(self):
        label = "nba-wong-choi.warmup"
        manifest = self.t / "attempt-2.json"
        jf.REGISTRY[label] = ([str(manifest)], 28)
        manifest.write_text(json.dumps({"state": "blocked", "operations": [{"status": "skipped_locked"}]}))
        self.assertEqual(jf.classify(label, 0)[0], "bad")
        retry = "nba-wong-choi.warmup-retry"
        log = self.t / "retry.log"
        log.write_text('{"status":"warmup_retry_noop","reason":"過咗截止"}\n')
        jf.REGISTRY[retry] = ([str(log)], 28)
        self.assertEqual(jf.classify(retry, 75)[0], "bad")
        self.assertEqual(jf.classify(retry, 0)[0], "ok")

    def test_problem_board_uses_heartbeat_timestamp_and_status(self):
        label = 'central-wong-choi.problem-board'
        self.assertTrue(self._reg[label][0][0].endswith('/bugs/last_run.json'))
        path = self.t / 'last_run.json'
        jf.REGISTRY[label] = ([str(path)], 28)
        now = time.time()
        path.write_text(json.dumps({'completed_at': datetime.fromtimestamp(now - 30 * 3600).astimezone().isoformat(), 'status': 'succeeded'}))
        self.assertFalse(jf.check(label, now)['fresh'])
        path.write_text(json.dumps({'completed_at': datetime.fromtimestamp(now).astimezone().isoformat(), 'status': 'failed'}))
        self.assertEqual(jf.classify(label, 0, now)[0], 'bad')
        path.write_text(json.dumps({'status': 'succeeded'}))
        self.assertFalse(jf.check(label, now)['fresh'])

    def _night(self, now, log_start=None, **status):
        """寫網球夜班狀態檔＋共用 log；時間用「幾多個鐘前」。"""
        label = "tennis-wong-choi.night"
        iso = lambda hours: datetime.fromtimestamp(now - hours * 3600).astimezone().isoformat()
        path, log = self.t / "tennis_night_status.json", self.t / "tennis_daily_schedule.log"
        jf.REGISTRY[label] = ([str(path), str(log)], 26)
        for key in ("started_at", "completed_at"):
            if isinstance(status.get(key), (int, float)):
                status[key] = iso(status[key])
        path.write_text(json.dumps(status))
        lines = [f"[{iso(log_start)}] Starting NIGHT 23:00 for x. run_source=launchd mode=night"] if log_start is not None else []
        log.write_text("\n".join([*lines, f"[{iso(0)}] Starting daily for x. run_source=launchd mode=daily"]) + "\n")
        return label, path

    def test_tennis_night_failure_is_not_hidden_by_the_shared_log(self):
        now = time.time()
        label, path = self._night(now, 10, state="failed", started_at=10, completed_at=9.9)
        result = jf.check(label, now)
        self.assertEqual((result["state"], result["manifest_path"], result["current_run_evidence"]), ("failed", str(path), True))
        self.assertAlmostEqual(result["age_hours"], 9.9, places=1)
        self.assertEqual(jf.classify(label, 1, now)[0], "bad")
        self.assertEqual(jf.classify(label, 0, now)[0], "bad")

    def test_tennis_night_success_heals_old_exit_code_but_goes_stale(self):
        now = time.time()
        label, _ = self._night(now, 10, state="succeeded", started_at=10, completed_at=9.9)
        self.assertEqual(jf.classify(label, 1, now)[0], "ok")
        # 夜班停咗兩日，共用 log 日日有第二班寫：以前永遠當新鮮
        label, _ = self._night(now, 50, state="succeeded", started_at=50, completed_at=49.9)
        self.assertEqual(jf.classify(label, 0, now)[0], "bad")

    def test_tennis_night_stale_status_never_hides_a_newer_log(self):
        now = time.time()
        old = dict(state="succeeded", started_at=26, completed_at=25.9)
        label, path = self._night(now, 2, **old)
        result = jf.check(label, now)
        self.assertIsNone(result["state"])
        self.assertIsNone(result["manifest_path"])
        for code in (0, 1):
            level, msg = jf.classify(label, code, now)
            self.assertEqual(level, "warn")
            self.assertIn("舊過共用 log", msg)
        # 夜班嗰行已經轉咗去 .1
        log = self.t / "tennis_daily_schedule.log"
        log.rename(self.t / "tennis_daily_schedule.log.1")
        log.write_text("x\n")
        self.assertIsNone(jf.check(label, now)["state"])
        done, start = (f'"{k}": "{datetime.fromtimestamp(now - 60).astimezone().isoformat()}"' for k in ("completed_at", "started_at"))
        odd = [f'{{"state": {state}, {start}, {done}}}' for state in ('""', '"RUNNING"', '"running"', '"ok"', "null", "[]")]
        odd.append(f'{{"state": "succeeded", {start}}}')            # 話成功但冇完成時間
        early = datetime.fromtimestamp(now - 90).astimezone().isoformat()
        odd += [f'{{"state": "{s}", {done}}}' for s in ("succeeded", "failed")]                         # 冇開始時間
        odd += [f'{{"state": "succeeded", "started_at": "{bad}", {done}}}' for bad in ("x", "2999-01-01T00:00:00+00:00")]
        odd.append(f'{{"state": "succeeded", {start}, "completed_at": "{early}"}}')                     # 完成早過開始
        for broken in (*odd, "{", "[]", "{}", '{"state": "succeeded"}', '{"state": "succeeded", "completed_at": "2999-01-01T00:00:00+00:00"}'):
            path.write_text(broken)
            self.assertEqual(jf.classify(label, 0, now)[0], "warn", broken)

    def test_tennis_night_giving_up_during_another_run_is_not_hidden_by_its_success(self):
        """人手班 22:50 開、23:45 成功；23:00 主卡等唔到鎖，23:40 放棄。"""
        now = time.time()
        def night(gave_up, **status):
            label, _ = self._night(now, status["started_at"], **status)
            with (self.t / "tennis_daily_schedule.log").open("a") as log:
                stamp = datetime.fromtimestamp(now - gave_up * 3600).astimezone().isoformat(timespec="seconds")
                log.write(f"[{stamp}] NIGHT 23:00: scheduler busy for 40 min; giving up.\n")
            return label
        overlap = dict(started_at=2, completed_at=1)
        label = night(1.1, state="succeeded", **overlap)
        self.assertIsNone(jf.check(label, now)["state"])
        self.assertEqual(jf.classify(label, 75, now)[0], "warn")
        self.assertEqual(jf.classify(night(2.1, state="succeeded", **overlap), 75, now)[0], "ok")      # 之後嗰班補返
        # 揸住鎖嗰班自己失敗或者卡死：放棄嗰行唔可以將紅燈變黃燈
        for status in (dict(state="failed", **overlap), dict(state="partial", **overlap), dict(state="running", started_at=5)):
            self.assertEqual(jf.classify(night(1.1, **status), 75, now)[0], "bad", status)

    def test_giving_up_does_not_borrow_daily_log_freshness(self):
        now = time.time()
        label, _ = self._night(now, 50, state="succeeded", started_at=50, completed_at=49)
        with (self.t / "tennis_daily_schedule.log").open("a") as log:
            stamp = datetime.fromtimestamp(now - 49.5 * 3600).astimezone().isoformat()
            log.write(f"[{stamp}] NIGHT 23:00: scheduler busy; giving up.\n")
        self.assertEqual(jf.classify(label, 75, now)[0], "bad")

    def test_giving_up_in_same_second_is_not_hidden(self):
        now = int(time.time()) + 1
        label, _ = self._night(now, 0.5, state="succeeded", started_at=0.5, completed_at=0.1)
        stamp = datetime.fromtimestamp(int(now - 1800)).astimezone().isoformat(timespec="seconds")
        # 舊 log 只有秒，開始時間係同一秒嘅微秒。
        path = self.t / "tennis_night_status.json"
        data = json.loads(path.read_text())
        data["started_at"] = datetime.fromtimestamp(now - 1800 + 0.1).astimezone().isoformat()
        path.write_text(json.dumps(data))
        with (self.t / "tennis_daily_schedule.log").open("a") as log:
            log.write(f"[{stamp}] NIGHT 23:00: scheduler busy; giving up.\n")
        self.assertEqual(jf.classify(label, 75, now)[0], "warn")

    def test_extreme_naive_date_does_not_crash(self):
        # 模擬本機 astimezone 對極端日期拋錯。
        class BrokenDate:
            tzinfo = None
            def astimezone(self):
                raise ValueError("year 0 is out of range")
        with patch.object(jf, "datetime") as dt:
            dt.fromisoformat.return_value = BrokenDate()
            self.assertIsNone(jf._parse_iso_ts("0001-01-01T00:00:00"))

    def test_tennis_night_without_status_file_keeps_old_behaviour(self):
        now = time.time()
        label, path = self._night(now, 2, state="succeeded", started_at=2)
        path.unlink()
        self.assertEqual(jf.classify(label, 0, now)[0], "ok")
        self.assertEqual(jf.classify(label, 1, now)[0], "warn")

    def test_tennis_night_running_needs_a_live_recent_process(self):
        from shared_wong_choi.research_liveness import probe_process_start_token
        now = time.time()
        me = dict(state="running", pid=os.getpid(), process_start_token=probe_process_start_token(os.getpid()))
        dead = subprocess.Popen([sys.executable, "-c", ""])
        dead.wait()
        cases = [(0.5, me, "running"),
                 (0.5, {**me, "pid": dead.pid}, "interrupted"),                  # 行程死咗
                 (0.5, {**me, "process_start_token": "linux:1"}, "interrupted"),       # PID 俾人重用
                 (0.5, {**me, "process_start_token": None}, "running"),                # 核對唔到，未夠鐘
                 (5, me, "interrupted"),                                          # 太耐
                 (5, {"state": "running"}, "interrupted")]
        for hours, status, want in cases:
            label, _ = self._night(now, hours, started_at=hours, **status)
            self.assertEqual(jf.check(label, now)["state"], want, status)
            if want == "interrupted":
                for code in (0, 1, None):
                    self.assertEqual(jf.classify(label, code, now)[0], "bad")

    def test_tennis_night_traceback_belongs_to_the_run_only_for_a_short_while(self):
        now = time.time()
        err = self.t / "err.log"
        err.write_text("x")
        with (jf.PLIST_DIR / "com.antigravity.tennis-wong-choi.night.plist").open("wb") as f:
            plistlib.dump({"StandardErrorPath": str(err)}, f)
        done, killed = dict(started_at=3, completed_at=2.5), dict(started_at=3, pid=2 ** 22 + 5)
        cases = [("failed", done, 2.5 * 3600 - 5, True),            # 失敗：寫完狀態檔先印 traceback
                 ("failed", done, 0, False),                        # 之後啟動即死
                 ("succeeded", done, 2.5 * 3600 - 5, False),        # 成功之後五秒重跑死咗
                 ("partial", done, 2.5 * 3600 - 5, False),
                 ("running", killed, 3 * 3600 - 600, True),         # 行到一半俾人殺咗
                 ("running", killed, 3600, False)]                  # 兩個鐘後嗰班啟動即死
        for state, stamps, err_age, current in cases:
            label, _ = self._night(now, 3, state=state, **stamps)
            os.utime(err, (now - err_age,) * 2)
            result = jf.check(label, now)
            self.assertEqual(result["current_run_evidence"], current, (state, err_age))
            self.assertEqual(result["state"], "interrupted" if state == "running" else state)
            if state == "succeeded":
                self.assertEqual(jf.classify(label, 1, now)[0], "warn")

    def test_snapshot_observer_succeeded_recovers_old_exit_code(self):
        label = 'central-wong-choi.snapshot-observer'
        status = self.t / 'snapshot_observer_status.json'
        jf.REGISTRY[label] = ([str(status)], 2)
        status.write_text(json.dumps({'state': 'succeeded', 'count': 0}))
        self.assertEqual(jf.classify(label, 1)[0], 'ok')
        status.write_text(json.dumps({'state': 'success', 'count': 0}))
        self.assertEqual(jf.classify(label, 1)[0], 'warn')


    def test_quarterly_sidecar_alone_is_not_fresh(self):
        label = 'central-wong-choi.quarterly-screen'
        self.assertTrue(self._reg[label][0][0].endswith('/manifest.json'))
        jf.REGISTRY[label] = ([str(self.t / 'screens' / '*' / 'manifest.json')], 2400)
        folder = self.t / 'screens' / '2026Q3'
        folder.mkdir(parents=True)
        (folder / 'au.ids-abc.json').write_text('[]')
        self.assertFalse(jf.check(label)['fresh'])

    def test_quarterly_expected_period_cannot_be_masked_by_old_rerun(self):
        from zoneinfo import ZoneInfo
        now = datetime(2026, 10, 8, 11, tzinfo=ZoneInfo('Australia/Sydney')).timestamp()
        for kind, expected, old in [('screen', '2026Q3', '2026Q2'), ('seal', '2026Q4', '2026Q3')]:
            label = 'central-wong-choi.quarterly-' + kind
            jf.REGISTRY[label] = ([str(self.t / kind / '*' / 'manifest.json')], 2400)
            old_path = self.t / kind / old / 'manifest.json'
            old_path.parent.mkdir(parents=True)
            old_path.write_text(json.dumps({'quarter': old, 'status': 'ok', 'domains': {d: {'status': 'ok'} for d in ('au', 'hkjc', 'nba', 'tennis')}}))
            os.utime(old_path, (now, now))
            self.assertEqual(jf.classify(label, 0, now=now)[0], 'bad')
            target = self.t / kind / expected / 'manifest.json'
            target.parent.mkdir(parents=True)
            target.write_text(old_path.read_text())  # wrong quarter inside correct path
            os.utime(target, (now, now))
            self.assertEqual(jf.classify(label, 0, now=now)[0], 'bad')
            data = json.loads(target.read_text()); data['quarter'] = expected
            target.write_text(json.dumps(data)); os.utime(target, (now, now))
            self.assertEqual(jf.classify(label, 0, now=now)[0], 'ok')

    def test_quarterly_invalid_manifest_and_first_slot(self):
        from zoneinfo import ZoneInfo
        tz = ZoneInfo('Australia/Sydney')
        for kind, month, day, quarter in [('screen', 10, 8, '2026Q3'), ('seal', 12, 20, '2027Q1')]:
            label = 'central-wong-choi.quarterly-' + kind
            jf.REGISTRY[label] = ([str(self.t / kind / '*' / 'manifest.json')], 2400)
            slot = datetime(2026, month, day, 10, tzinfo=tz).timestamp()
            plist = jf.PLIST_DIR / f'com.antigravity.{label}.plist'
            plist.touch()
            os.utime(plist, (slot - 3600, slot - 3600))
            self.assertTrue(jf.check(label, now=slot - 1)['pending_first_run'])
            self.assertEqual(jf.classify(label, 0, now=slot - 1)[0], 'ok')
            self.assertEqual(jf.classify(label, 0, now=slot)[0], 'bad')
            manifest = self.t / kind / quarter / 'manifest.json'
            manifest.parent.mkdir(parents=True)
            for raw in ('{broken', '[]', '[1]'):
                manifest.write_text(raw)
                os.utime(manifest, (slot, slot))
                self.assertEqual(jf.check(label, now=slot)['state'], 'failed')
                self.assertEqual(jf.classify(label, 0, now=slot)[0], 'bad')

    def test_sleep_windows_adjust_freshness_and_darkwake_is_awake(self):
        log = ("2026-12-01 00:00:00 +0000 Sleep                \tEntering Sleep\n"
               "2026-12-01 03:00:00 +0000 DarkWake             \tMaintenance\n"
               "2026-12-01 03:30:00 +0000 Sleep                \tEntering Sleep\n"
               "2026-12-01 04:00:00 +0000 Wake                 \tWake\n")
        windows = jf.parse_sleep_windows(log)
        start = datetime.fromisoformat("2026-12-01T00:00:00+00:00").timestamp()
        p = self.t / "x.log"
        p.write_text("hi")
        os.utime(p, (start, start))
        with patch.object(jf, "sleep_windows", return_value=windows):
            level, msg = jf.classify("x.log", 0, now=start + 5 * 3600)
            self.assertEqual(level, "ok")
            self.assertIn("扣除睡眠 3.5 小時", msg)
            level, msg = jf.classify("x.log", 0, now=start + 7 * 3600)
            self.assertEqual(level, "bad")
            self.assertIn("過期 3.5 小時（扣除睡眠 3.5 小時）", msg)

    def test_sleep_adjustment_does_not_hide_failed_manifest(self):
        p = self.t / "runs" / "a" / "attempt-1.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"state": "failed"}))
        now = time.time()
        os.utime(p, (now - 4 * 3600,) * 2)
        with patch.object(jf, "sleep_windows", return_value=[(now - 4 * 3600, now - 3600)]):
            level, msg = jf.classify("x.manifest", 0, now=now)
            self.assertEqual(level, "bad")
            self.assertIn("failed", msg)

    def test_bad_pmset_falls_back_to_wall_clock(self):
        p = self.t / "x.log"
        p.write_text("hi")
        now = time.time()
        os.utime(p, (now - 3 * 3600,) * 2)
        self.sleep_patch.temp_original.cache_clear()
        with patch.object(jf, "sleep_windows", wraps=self.sleep_patch.temp_original):
            with patch.object(jf.subprocess, "run", return_value=type("R", (), {"stdout": "bad log"})()):
                level, msg = jf.classify("x.log", 0, now=now)
                self.assertEqual(level, "bad")
                self.assertIn("冇睡眠資料", msg)
                self.sleep_patch.temp_original.cache_clear()

    def test_registered_slots_include_drifted_latest_attempt(self):
        for label in ("hkjc-wong-choi.postrace", "nba-wong-choi.health"):
            pattern = self._reg[label][0][0]
            self.assertIn("/*/attempt-*.json", pattern)
            jf.REGISTRY[label] = ([str(self.t / "runs" / "*" / "attempt-*.json")], 28)
            for slot, state in (("08%3A30", "succeeded"), ("08%3A42", "failed")):
                path = self.t / "runs" / slot / "attempt-1.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"state": state}))
                os.utime(path, (time.time() - (60 if state == "succeeded" else 0),) * 2)
            self.assertEqual(jf.classify(label, 0)[0], "bad")

    def test_fresh_log_with_nonzero_exit_is_only_warn(self):
        (self.t / "x.log").write_text("hi")                      # 失敗嗰次都會寫 log，證明唔到自癒
        self.assertEqual(jf.classify("x.log", 75)[0], "warn")

    def test_newer_stdout_or_stderr_cannot_identify_manifest_run(self):
        now = time.time()
        manifest = self.t / 'attempt.json'
        stdout = self.t / 'out.log'
        stderr = self.t / 'err.log'
        manifest.write_text(json.dumps({'state': 'succeeded'}))
        stdout.write_text('output')
        stderr.write_text('OSError')
        jf.REGISTRY['x.mixed'] = ([str(manifest), str(stdout)], 28)
        (jf.PLIST_DIR / 'com.antigravity.x.mixed.plist').write_bytes(
            plistlib.dumps({'StandardErrorPath': str(stderr)}))
        for stdout_age, stderr_age in ((30, 300), (300, 30)):
            os.utime(manifest, (now - 250, now - 250))
            os.utime(stdout, (now - stdout_age, now - stdout_age))
            os.utime(stderr, (now - stderr_age, now - stderr_age))
            self.assertFalse(jf.check('x.mixed', now)['current_run_evidence'])
            self.assertEqual(jf.classify('x.mixed', 1, now)[0], 'warn')

    def test_newest_manifest_succeeded_heals_nonzero_exit(self):
        d = self.t / "runs" / "2026-11-24"
        d.mkdir(parents=True)
        (d / "attempt-2.json").write_text(json.dumps({"state": "succeeded"}))
        level, msg = jf.classify("x.manifest", 75)
        self.assertEqual(level, "ok")
        self.assertIn("已自癒", msg)

    def test_older_success_cannot_prove_crash_healed(self):
        d = self.t / "runs" / "2026-11-24"
        d.mkdir(parents=True)
        p = d / "attempt-2.json"
        p.write_text(json.dumps({"state": "succeeded"}))
        now = time.time()
        os.utime(p, (now - 12 * 3600, now - 12 * 3600))
        jf.REGISTRY["x.manifest"] = ([str(p)], 24)
        stderr = self.t / "err.log"                              # 崩潰寫 stderr（比舊成功 manifest 新）
        stderr.write_text("Traceback")
        (jf.PLIST_DIR / "com.antigravity.x.manifest.plist").write_bytes(
            plistlib.dumps({"StandardErrorPath": str(stderr)}))
        level, msg = jf.classify("x.manifest", 2, now=now)
        self.assertEqual(level, "warn")
        self.assertIn("冇 run 狀態可以證明", msg)

    def test_stale_output_is_bad_even_with_exit_zero(self):
        p = self.t / "x.log"
        p.write_text("hi")
        old = time.time() - 5 * 3600
        os.utime(p, (old, old))
        self.assertEqual(jf.classify("x.log", 0)[0], "bad")

    def test_missing_output_is_bad(self):
        level, msg = jf.classify("x.log", 0)
        self.assertEqual(level, "bad")
        self.assertIn("從未寫過", msg)

    def test_newest_manifest_failed_is_bad(self):
        d = self.t / "runs" / "2026-11-24"
        d.mkdir(parents=True)
        (d / "attempt-1.json").write_text(json.dumps({"state": "succeeded"}))
        time.sleep(0.01)
        (d / "attempt-2.json").write_text(json.dumps({"status": "failed"}))
        level, msg = jf.classify("x.manifest", 1)
        self.assertEqual(level, "bad")
        self.assertIn("failed", msg)

    # ── 新裝、未到第一次排程（2026-11-26 astra-audit 假警報）──
    def _plist(self, label, age_hours, plist_dir=None):
        p = (plist_dir or jf.PLIST_DIR) / f"com.antigravity.{label}.plist"
        p.write_text("<plist/>")
        t = time.time() - age_hours * 3600
        os.utime(p, (t, t))
        return p

    def test_manifest_newly_ready_is_not_interrupted(self):
        path = self.t / "runs" / "d" / "attempt-1.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"state": "ready", "started_at": datetime.now().astimezone().isoformat()}))
        self.assertNotEqual(jf.classify("x.manifest", 0)[0], "bad")

    def test_manifest_stuck_in_ready_is_bad_even_with_exit_zero(self):
        path = self.t / "runs" / "d" / "attempt-1.json"
        path.parent.mkdir(parents=True)
        started = datetime.now().astimezone() - timedelta(minutes=6)
        path.write_text(json.dumps({"state": "ready", "started_at": started.isoformat()}))
        self.assertEqual(jf.classify("x.manifest", 0)[0], "bad")

    def test_never_written_but_freshly_installed_is_pending_not_bad(self):
        self._plist("x.log", 1)                                   # 上限 2 鐘
        level, msg = jf.classify("x.log", None)
        self.assertEqual(level, "ok")
        self.assertIn("新裝、未到第一次排程", msg)
        self.assertTrue(jf.check("x.log")["pending_first_run"])

    def test_injected_plist_dir_and_now(self):
        other = self.t / "other"
        other.mkdir()
        self._plist("x.log", 1, other)
        self.assertEqual(jf.classify("x.log", 0, plist_dir=other)[0], "ok")
        self.assertEqual(jf.classify("x.log", 0)[0], "bad")       # 預設目錄冇 plist → 照舊
        later = time.time() + 5 * 3600                            # 裝咗 6 鐘 > 上限 2 鐘
        self.assertEqual(jf.classify("x.log", 0, now=later, plist_dir=other)[0], "bad")

    def test_never_written_and_plist_older_than_max_age_is_bad(self):
        self._plist("x.log", 5)
        level, msg = jf.classify("x.log", 0)
        self.assertEqual(level, "bad")
        self.assertIn("從未寫過", msg)

    def test_existing_stale_output_ignores_fresh_plist(self):
        self._plist("x.log", 0.5)                                 # 啱啱重裝 plist 唔可以遮住過期輸出
        p = self.t / "x.log"
        p.write_text("hi")
        old = time.time() - 5 * 3600
        os.utime(p, (old, old))
        self.assertEqual(jf.classify("x.log", 0)[0], "bad")
        self.assertFalse(jf.check("x.log")["pending_first_run"])

    # ── 撞鎖跳過 ──
    def _manifest(self, state, op_status, payload_status):
        d = self.t / "runs" / "2026-11-26"
        d.mkdir(parents=True, exist_ok=True)
        (d / "attempt-1.json").write_text(json.dumps({"state": state, "operations": [
            {"operation": "predict", "status": op_status,
             "detail": {"exit_code": 0, "source_payload": {"status": payload_status}}}]}))

    def test_blocked_skipped_locked_is_warn(self):
        self._manifest("blocked", "skipped_locked", "skipped_locked")
        level, msg = jf.classify("x.manifest", 0)
        self.assertEqual(level, "warn")
        self.assertIn("撞鎖跳過", msg)

    def test_blocked_by_payload_only_is_warn(self):
        self._manifest("blocked", "blocked", "skipped_locked")
        self.assertEqual(jf.classify("x.manifest", 0)[0], "warn")

    def _hkjc_locked(self, skips):
        d = self.t / "runs" / "2026-11-29"
        d.mkdir(parents=True, exist_ok=True)
        (d / "attempt-1.json").write_text(json.dumps({"state": "blocked", "operations": [
            {"operation": "discover", "status": "blocked", "detail": {"exit_code": 0, "source_payload": {
                "status": "blocked", "reason": "scheduler_locked", "consecutive_skips": skips,
                "holder": "prerace（pid 1）霸住"}}}]}))

    def test_hkjc_scheduler_locked_is_warn_until_starved(self):
        """HKJC lineup 撞賽日 prerace 鎖 = 撞鎖跳過（2026-11-29 假警報）；連續 ≥5 次或者冇有效計數先當失敗。"""
        self._hkjc_locked(1)
        self.assertEqual(jf.classify("x.manifest", 0)[0], "warn")
        self._hkjc_locked(4)
        self.assertEqual(jf.classify("x.manifest", 0)[0], "warn")
        self._hkjc_locked(5)
        self.assertEqual(jf.classify("x.manifest", 0)[0], "bad")
        for bad in (None, "bad", 0, True):                   # Tennis 冇計數／壞計數 → 照舊失敗，唔可以拋錯
            self._hkjc_locked(bad)
            self.assertEqual(jf.classify("x.manifest", 0)[0], "bad")

    def test_postrace_lock_warning_does_not_claim_an_immediate_next_slot(self):
        self._hkjc_locked(1)
        label = "hkjc-wong-choi.postrace"
        jf.REGISTRY[label] = jf.REGISTRY["x.manifest"]
        level, msg = jf.classify(label, 0)
        self.assertEqual(level, "warn")
        self.assertIn("每日一轉", msg)
        self.assertNotIn("下一轉會做返", msg)

    def test_other_blocked_or_failed_stay_bad(self):
        self._manifest("blocked", "blocked", "firewall_blocked")
        self.assertEqual(jf.classify("x.manifest", 0)[0], "bad")
        self._manifest("failed", "skipped_locked", "skipped_locked")   # 只有 blocked 先降級
        self.assertEqual(jf.classify("x.manifest", 0)[0], "bad")
        self._manifest("partial", "succeeded", "partial")
        self.assertEqual(jf.classify("x.manifest", 0)[0], "bad")

    def test_unregistered_falls_back_to_exit_code(self):
        self.assertEqual(jf.classify("hkjc-wong-choi.live", 0), ("ok", "hkjc-wong-choi.live"))
        self.assertEqual(jf.classify("hkjc-wong-choi.live", 3)[0], "warn")

    def test_every_installed_plist_is_registered_or_explained(self):
        labels = {p.stem.removeprefix("com.antigravity.")
                  for p in self._plist_dir.glob("com.antigravity.*.plist")}
        known = set(self._reg) | set(jf.UNREGISTERED_REASON)
        self.assertFalse(labels - known, f"新 launchd job 未登記輸出：{sorted(labels - known)}")

    def test_benign_failure_superseded_blocked_within_6h_and_timeout_fails(self):
        d = self.t / "runs" / "2026-11-30"
        d.mkdir(parents=True)
        blocked = {"state": "blocked", "completed_at": "2026-11-30T10:00:00+00:00",
                   "mode": "lineup", "target_date": "2026-11-30", "scheduled_slot": "20:00",
                   "operations": [{"status": "skipped_locked", "detail": {"source_payload": {"status": "skipped_locked"}}}]}
        (d / "attempt-1.json").write_text(json.dumps(blocked))
        # 冇後續成功 → 唔當 benign
        self.assertIsNone(jf.benign_failure("x.manifest", blocked))
        # 7 個鐘後先成功（超 6 個鐘窗）→ 唔當 benign
        (d / "attempt-2.json").write_text(json.dumps({"state": "succeeded", "completed_at": "2026-11-30T17:01:00+00:00",
                                                          "mode": "lineup", "target_date": "2026-11-30", "scheduled_slot": "20:00"}))
        self.assertIsNone(jf.benign_failure("x.manifest", blocked))
        # 2 個鐘後有 ok/succeeded → 回 superseded_blocked
        (d / "attempt-3.json").write_text(json.dumps({"status": "ok", "completed_at": "2026-11-30T12:00:00+00:00",
                                                          "mode": "lineup", "target_date": "2026-11-30", "scheduled_slot": "20:00"}))
        self.assertEqual(jf.benign_failure("x.manifest", blocked), "superseded_blocked")
        # 非撞鎖（firewall_blocked）唔當 benign
        firewall = {"state": "blocked", "completed_at": "2026-11-30T10:00:00+00:00",
                    "operations": [{"status": "blocked", "detail": {"source_payload": {"status": "firewall_blocked"}}}]}
        self.assertIsNone(jf.benign_failure("x.manifest", firewall))
        # classify 經 benign_failure 判 ok
        os.utime(d / "attempt-1.json", (time.time(), time.time()))
        os.utime(d / "attempt-3.json", (time.time() - 10, time.time() - 10))
        level, msg = jf.classify("x.manifest", 0)
        self.assertEqual(level, "ok")
        self.assertIn("superseded_blocked", msg)

    def test_benign_failure_au_odds_degraded_only_and_rejects_other_causes(self):
        jf.REGISTRY["au-wong-choi.evening"] = ([str(self.t / "au" / "attempt-*.json")], 28)
        d = self.t / "au"
        d.mkdir(parents=True)
        good_au = {
            "domain": "au",
            "state": "partial",
            "operations": [{"operation": "predict", "status": "partial", "detail": {"exit_code": 75, "source_payload": {
                "status": "partial",
                "errors": [],
                "meetings_processed": [{"meeting": "Randwick", "status": "analysed"}],
                "dashboard_validation": {"ok": True, "quality_issues": ["Randwick R1: dashboard win/place odds 0/8 runners"]},
                "cloudflare_deployment": {"ok": True, "verified": {"ok": True}},
                "steps": [
                    {"step": "verify-live", "status": "ok"},
                    {"step": "outcome", "status": "odds-degraded", "meetings": ["Randwick"]},
                    {"step": "outcome", "status": "partial", "retryable": None, "reasons": ["odds_missing"]},
                ],
            }}}],
        }
        (d / "attempt-1.json").write_text(json.dumps(good_au))
        self.assertEqual(jf.benign_failure("au-wong-choi.evening", good_au), "odds_degraded_only")
        level, msg = jf.classify("au-wong-choi.evening", 75)
        self.assertEqual(level, "ok")
        self.assertIn("odds_degraded_only", msg)

        # 有 retryable / errors / 未驗證部署 → 照報 bad
        with_retry = json.loads(json.dumps(good_au))
        with_retry["operations"][0]["detail"]["source_payload"]["steps"][2]["retryable"] = ["pending_extraction"]
        self.assertIsNone(jf.benign_failure("au-wong-choi.evening", with_retry))
        (d / "attempt-1.json").write_text(json.dumps(with_retry))
        self.assertEqual(jf.classify("au-wong-choi.evening", 75)[0], "bad")

        unverified = json.loads(json.dumps(good_au))
        unverified["operations"][0]["detail"]["source_payload"]["cloudflare_deployment"] = {"ok": True, "verified": {"ok": False}}
        self.assertIsNone(jf.benign_failure("au-wong-choi.evening", unverified))

        # 非 AU label 唔認 odds_degraded_only
        non_au = json.loads(json.dumps(good_au))
        non_au["domain"] = "nba"
        self.assertIsNone(jf.benign_failure("nba-wong-choi.production", non_au))

    def _au(self, **over):
        import copy
        base = {"domain": "au", "state": "partial", "operations": [{"operation": "predict", "status": "partial", "detail": {"source_payload": {
            "status": "partial", "errors": [], "meetings_processed": [{"meeting": "R", "status": "analysed"}],
            "dashboard_validation": {"ok": True}, "cloudflare_deployment": {"ok": True, "verified": {"ok": True}},
            "steps": [{"step": "outcome", "status": "odds-degraded", "meetings": ["R"]},
                      {"step": "outcome", "status": "partial", "reasons": ["odds_missing", "display_issues"]}]}}}]}
        run = copy.deepcopy(base)
        payload = run["operations"][0]["detail"]["source_payload"]
        for k, v in over.items():
            if k == "reasons":
                payload["steps"][1]["reasons"] = v
            elif k == "no_reasons":
                payload["steps"][1].pop("reasons")
            else:
                payload[k] = v
        return run

    def test_au_partial_needs_explicit_odds_only_reasons_and_complete_publication(self):
        """Sol 2026-11-30 (c2)：producer 冇明寫原因／逐批發佈未完成／原因夾雜其他 = 唔 benign。"""
        label = "au-wong-choi.evening"
        self.assertEqual(jf.benign_failure(label, self._au()), "odds_degraded_only")
        self.assertIsNone(jf.benign_failure(label, self._au(no_reasons=True)))
        self.assertIsNone(jf.benign_failure(label, self._au(reasons=["odds_missing", "hard_temporary"])))
        self.assertIsNone(jf.benign_failure(label, self._au(reasons=["publication_rejected"])))
        # 逐批發佈 complete=false + pending，沿用上一批部署成功 → 唔 benign
        self.assertIsNone(jf.benign_failure(label, self._au(
            progressive_publication={"complete": False, "pending": ["Randwick"], "published": {}})))
        self.assertEqual(jf.benign_failure(label, self._au(
            progressive_publication={"complete": True, "pending": [], "rejected": {}})), "odds_degraded_only")

    def test_superseded_blocked_requires_same_scope_and_escalates_on_starvation(self):
        """Sol 2026-11-30 (c1)：同 label 不同 target_date／mode 嘅成功唔算；連撞 ≥5 次照報。"""
        d = self.t / "runs" / "d"
        d.mkdir(parents=True)

        def blocked(hh, day="2026-11-30", mode="lineup", skips=None):
            payload = {"status": "blocked", "reason": "scheduler_locked"}
            if skips:
                payload["consecutive_skips"] = skips
            return {"state": "blocked", "mode": mode, "target_date": day, "scheduled_slot": "20:00",
                    "completed_at": f"2026-11-30T{hh:02d}:00:00+00:00",
                    "operations": [{"status": "blocked", "detail": {"source_payload": payload}}]}

        def ok(hh, day="2026-11-30", mode="lineup"):
            return {"state": "succeeded", "mode": mode, "target_date": day, "scheduled_slot": "20:00",
                    "completed_at": f"2026-11-30T{hh:02d}:30:00+00:00"}

        first = blocked(1)
        (d / "attempt-b1.json").write_text(json.dumps(first))
        # 不同 target_date 嘅成功 → 唔算同範圍
        (d / "attempt-s1.json").write_text(json.dumps(ok(2, day="2026-12-01")))
        self.assertIsNone(jf.benign_failure("x.manifest", first))
        # 不同 mode → 唔算
        (d / "attempt-s2.json").write_text(json.dumps(ok(2, mode="prerace")))
        self.assertIsNone(jf.benign_failure("x.manifest", first))
        # 同範圍成功 → benign
        (d / "attempt-s3.json").write_text(json.dumps(ok(2)))
        self.assertEqual(jf.benign_failure("x.manifest", first), "superseded_blocked")
        # 冇 mode／target_date 嘅 blocked → fail closed
        self.assertIsNone(jf.benign_failure("x.manifest", {k: v for k, v in first.items() if k != "target_date"}))
        # HKJC 自報連續 5 次 → 照報
        self.assertIsNone(jf.benign_failure("x.manifest", blocked(1, skips=5)))
        # 連續 5 個撞鎖 manifest（中間冇成功），之後先有成功 → 第 5 個唔 benign
        for p in d.glob("attempt-*.json"):
            p.unlink()
        for i in range(5):
            (d / f"attempt-b{i}.json").write_text(json.dumps(blocked(i + 1)))
        (d / "attempt-s9.json").write_text(json.dumps(ok(9)))
        self.assertIsNone(jf.benign_failure("x.manifest", blocked(5)))
        self.assertEqual(jf.benign_failure("x.manifest", blocked(4)), "superseded_blocked")

    def test_success_without_slot_cannot_supersede_specific_slot(self):
        """Sol round 3 (c1)：缺 scheduled_slot 嘅成功唔可以取代指定 slot 嘅撞鎖。"""
        d = self.t / "runs" / "e"
        d.mkdir(parents=True)
        blocked = {"state": "blocked", "mode": "lineup", "target_date": "2026-11-30", "scheduled_slot": "20:00",
                   "completed_at": "2026-11-30T01:00:00+00:00",
                   "operations": [{"status": "blocked", "detail": {"source_payload": {
                       "status": "blocked", "reason": "scheduler_locked"}}}]}
        (d / "attempt-b.json").write_text(json.dumps(blocked))
        (d / "attempt-s.json").write_text(json.dumps({
            "state": "succeeded", "mode": "lineup", "target_date": "2026-11-30",
            "completed_at": "2026-11-30T02:00:00+00:00"}))
        self.assertIsNone(jf.benign_failure("x.manifest", blocked))
        (d / "attempt-s2.json").write_text(json.dumps({
            "state": "succeeded", "mode": "lineup", "target_date": "2026-11-30", "scheduled_slot": "20:00",
            "completed_at": "2026-11-30T02:10:00+00:00"}))
        self.assertEqual(jf.benign_failure("x.manifest", blocked), "superseded_blocked")

    def test_lock_streak_is_one_shared_definition(self):
        d = self.t / "runs" / "f"
        d.mkdir(parents=True)

        def blocked(hh):
            return {"state": "blocked", "mode": "lineup", "target_date": "2026-11-30", "scheduled_slot": "20:00",
                    "completed_at": f"2026-11-30T{hh:02d}:00:00+00:00",
                    "operations": [{"status": "blocked", "detail": {"source_payload": {
                        "status": "blocked", "reason": "scheduler_locked"}}}]}
        for i in range(5):
            (d / f"attempt-b{i}.json").write_text(json.dumps(blocked(i + 1)))
        self.assertEqual(jf.lock_streak("x.manifest", blocked(5)), 5)
        self.assertEqual(jf.lock_streak("x.manifest", blocked(3)), 3)
        os.utime(d / "attempt-b4.json", None)
        self.assertEqual(jf.check("x.manifest")["lock_streak"], 5)

    def test_round4_varying_slots_still_escalate_and_health_classify_agrees(self):
        """Sol round 4 (c1)：NBA postgame 每輪 slot 都唔同，連 5 輪撞鎖都要升級；健康.sh classify 同一個定義。"""
        d = self.t / "runs" / "g"
        d.mkdir(parents=True)

        def blocked(i):
            return {"state": "blocked", "mode": "postgame", "target_date": "2026-11-30",
                    "scheduled_slot": f"0{i}:15",
                    "completed_at": f"2026-11-30T0{i}:20:00+00:00",
                    "operations": [{"status": "skipped_locked", "detail": {}}]}
        for i in range(1, 6):
            (d / f"attempt-b{i}.json").write_text(json.dumps(blocked(i)))
        self.assertEqual(jf.lock_streak("x.manifest", blocked(5)), 5)
        self.assertIsNone(jf.benign_failure("x.manifest", blocked(5)))
        c = jf.check("x.manifest")
        self.assertEqual(c["lock_streak"], 5)
        level, msg = jf.classify("x.manifest", 0)
        self.assertEqual(level, "bad", msg)
        self.assertIn("連續 5 輪", msg)
        (d / "attempt-b5.json").unlink()
        os.utime(d / "attempt-b4.json", None)
        level, msg = jf.classify("x.manifest", 0)
        self.assertEqual(level, "warn", msg)

    def test_round4_newer_stdout_does_not_mask_same_run_manifest(self):
        """Sol round 4 (d)：stdout 較新都要讀 manifest 嘅 state／起訖。"""
        d = self.t / "runs" / "h"
        d.mkdir(parents=True)
        man = d / "attempt-1.json"
        man.write_text(json.dumps({"state": "succeeded", "mode": "pregame", "target_date": "2026-11-30",
                                   "started_at": "2026-11-30T01:00:00+00:00",
                                   "completed_at": "2026-11-30T01:05:00+00:00"}))
        log = self.t / "prod.log"
        log.write_text("later stdout\n")
        os.utime(man, (time.time() - 60, time.time() - 60))
        jf.REGISTRY["x.both"] = ([str(self.t / "runs" / "*" / "attempt-*.json"), str(log)], 2)
        c = jf.check("x.both")
        self.assertEqual(c["state"], "succeeded")
        self.assertEqual(c["started_at"], "2026-11-30T01:00:00+00:00")
        self.assertTrue(c["fresh_manifest"])

    def test_round5_fresh_stdout_does_not_lend_freshness_to_old_manifest_state(self):
        """Sol round 5：48 小時前 manifest ＋ 新 stdout，狀態證據要當未知。"""
        d = self.t / "runs" / "old"
        d.mkdir(parents=True)
        log = self.t / "prod2.log"
        log.write_text("fresh stdout\n")
        jf.REGISTRY["x.both2"] = ([str(self.t / "runs" / "*" / "attempt-*.json"), str(log)], 28)
        man = d / "attempt-1.json"
        old = time.time() - 48 * 3600
        for state, code, want in (("succeeded", 75, "warn"), ("failed", 0, "ok")):
            man.write_text(json.dumps({"state": state}))
            os.utime(man, (old, old))
            c = jf.check("x.both2")
            self.assertTrue(c["fresh"])
            self.assertFalse(c["fresh_manifest"])
            self.assertIsNone(c["state"])
            self.assertEqual(jf.classify("x.both2", code)[0], want, state)
        # manifest 本身夠新就照用
        os.utime(man, None)
        man.write_text(json.dumps({"state": "failed"}))
        self.assertEqual(jf.classify("x.both2", 0)[0], "bad")

    def test_round5_alternating_success_and_blocked_streak_stays_one(self):
        d = self.t / "runs" / "alt"
        d.mkdir(parents=True)
        base = time.time() - 3600
        for i in range(6):
            blocked = i % 2 == 1
            ts = datetime.fromtimestamp(base + i * 600).astimezone().isoformat()
            body = {"state": "blocked" if blocked else "succeeded", "mode": "postgame",
                    "target_date": "2026-11-30", "scheduled_slot": f"s{i}", "completed_at": ts}
            if blocked:
                body["operations"] = [{"status": "skipped_locked", "detail": {}}]
            f = d / f"attempt-{i}.json"
            f.write_text(json.dumps(body))
            os.utime(f, (base + i * 600, base + i * 600))
        self.assertEqual(jf.check("x.manifest")["lock_streak"], 1)

    def test_round6_yesterday_success_cannot_explain_current_failed_exit(self):
        d = self.t / "runs" / "yesterday"
        d.mkdir(parents=True)
        man, log = d / "attempt-1.json", self.t / "production.log"
        man.write_text(json.dumps({"state": "succeeded"}))
        log.write_text("current run\n")
        now = time.time()
        os.utime(man, (now - 24 * 3600, now - 24 * 3600))
        os.utime(log, (now - 30, now - 30))
        jf.REGISTRY["x.production"] = ([str(man), str(log)], 28)
        self.assertEqual(jf.classify("x.production", 75, now)[0], "warn")
        self.assertFalse(jf.check("x.production", now)["current_run_evidence"])


class ColabEpochTimestampTests(unittest.TestCase):
    def test_epoch_started_finished_are_understood(self):
        data = {"started": 1_700_000_000.0, "finished": 1_700_000_500.0}
        self.assertEqual(jf._run_timestamp(data), 1_700_000_500.0)
        self.assertEqual(jf._run_timestamp({"started": 1_700_000_000.0}), 1_700_000_000.0)
        self.assertEqual(jf._parse_iso_ts(jf._iso_or_epoch_field(data, "started_at", "started")), 1_700_000_000.0)
        self.assertEqual(jf._parse_iso_ts(jf._iso_or_epoch_field(data, "completed_at", "finished")), 1_700_000_500.0)

    def test_iso_wins_and_bad_epoch_ignored(self):
        self.assertEqual(jf._iso_or_epoch_field({"started_at": "2026-01-01T00:00:00+00:00", "started": 5.0},
                                                "started_at", "started"), "2026-01-01T00:00:00+00:00")
        self.assertIsNone(jf._iso_or_epoch_field({"started": True}, "started_at", "started"))
        self.assertIsNone(jf._run_timestamp({"started": -1}))


if __name__ == "__main__":
    unittest.main()


def test_scheduled_slots_follow_control_plane_and_midday_plist(tmp_path, monkeypatch):
    import plistlib
    from control_plane import Domain, FIXED_MODE_SLOTS, NBA_FINAL_REFRESH_SLOTS, NBA_ROLE_SLOTS

    monkeypatch.setattr(jf, 'PLIST_DIR', tmp_path)
    plist = tmp_path / 'com.antigravity.au-wong-choi.midday.plist'
    plist.write_bytes(plistlib.dumps({'ProgramArguments': ['runner', '--slot', '12:45']}))
    assert jf._midday_slot() == '12:45'
    assert '12%3A45' in jf._slot_glob('au', 'morning', jf._midday_slot())
    assert jf._slot_glob('au', 'morning', FIXED_MODE_SLOTS[(Domain.AU, 'morning')]) in jf.REGISTRY['au-wong-choi.morning'][0]
    assert jf.REGISTRY['nba-wong-choi.final-refresh'][0] == [
        jf._slot_glob('nba', 'pregame', slot) for slot in NBA_FINAL_REFRESH_SLOTS]
    assert jf._slot_glob('nba', 'pregame', NBA_ROLE_SLOTS['warmup']) in jf.REGISTRY['nba-wong-choi.warmup'][0]
    plist.unlink()
    assert jf._midday_slot() is None


def test_midday_classify_plist_failures(tmp_path, monkeypatch):
    import plistlib
    from unittest.mock import patch

    label = "au-wong-choi.midday"
    plist = tmp_path / f"com.antigravity.{label}.plist"
    monkeypatch.setattr(jf, "CP", tmp_path / "runs")
    plist.write_bytes(plistlib.dumps({"ProgramArguments": ["runner", "--slot", "12:45"]}))
    assert jf.classify(label, 0, plist_dir=tmp_path)[0] == "ok"  # new installation
    plist.unlink()
    assert jf.classify(label, 0, plist_dir=tmp_path)[0] == "bad"
    plist.write_bytes(b"<?xml version='1.0'?><plist><dict>")
    assert jf.classify(label, 0, plist_dir=tmp_path)[0] == "bad"
    plist.write_bytes(plistlib.dumps({"ProgramArguments": ["runner", "--slot", 123]}))
    assert jf.classify(label, 0, plist_dir=tmp_path)[0] == "bad"
    plist.write_bytes(plistlib.dumps({"ProgramArguments": ["runner", "--slot", "25:00"]}))
    assert jf.classify(label, 0, plist_dir=tmp_path)[0] == "bad"
    with patch.object(type(plist), "open", side_effect=PermissionError("denied")):
        level, reason = jf.classify(label, 0, plist_dir=tmp_path)
        assert level == "bad" and "plist" in reason



def test_text_report_shows_slot_error_without_crashing(monkeypatch, capsys):
    import job_freshness as jf
    monkeypatch.setattr(jf, "REGISTRY", {"a": None, "b": None})
    def fake_check(key):
        if key == "a":
            return {"label": "壞 slot", "registered": True, "slot_error": "plist 未能讀取、損毀或 slot 格式無效"}
        return {"label": "正常", "fresh": True, "benign": True, "state": "ok", "age_hours": 1,
                "max_age_hours": 24, "sleep_data_available": None}
    monkeypatch.setattr(jf, "check", fake_check)
    assert jf.main([]) == 0
    out = capsys.readouterr().out
    assert "❌ 壞 slot" in out and "slot 格式無效" in out and "正常" in out


def test_benter_first_output_deadline_and_offline_streak(tmp_path, monkeypatch):
    from datetime import timezone
    monkeypatch.setattr(jf, 'AU_RACING', tmp_path)
    monkeypatch.setattr(jf, 'check', lambda *a: {'registered': True, 'age_hours': 0, 'fresh': True,
                        'max_age_hours': 72, 'sleep_hours': 0})
    def at(day):
        return datetime.fromisoformat(day + 'T12:00:00+11:00').timestamp()
    label = 'au-wong-choi.benter-stage2'
    assert jf.classify(label, 0, at('2026-12-30'))[0] == 'ok'
    assert jf.classify(label, 0, at('2026-12-31'))[0] == 'warn'
    path = tmp_path / 'AU_Benter_Stage2_Status.jsonl'
    rows = [{'day': f'2026-12-{d:02}', 'status': 'offline'} for d in range(20, 25)]
    path.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert jf.classify(label, 0, at('2026-12-24'))[0] == 'warn'
    path.write_text(path.read_text() + json.dumps({'day': '2026-12-24', 'status': 'ok'}) + '\n')
    assert jf.classify(label, 0, at('2026-12-24'))[0] == 'warn'


def test_au_benter_completed_races_require_accounted_candidates(tmp_path):
    today = date(2026, 12, 20)
    assert jf._au_benter_output_health(tmp_path, today, []) is None
    meeting = tmp_path / '2026-12-19_Test'
    meeting.mkdir()
    (meeting / 'Race_Results_Test.json').write_text('{}')
    assert jf._au_benter_output_health(tmp_path, today, [])[0] == 'bad'
    arms = {arm: {'candidates': 3, 'written': 0, 'skipped': 3,
                  'skip_reasons': {'invalid_prices': 3}}
            for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')}
    rows = [{'day': '2026-12-19', 'status': 'ok', 'arms': arms}]
    level, message = jf._au_benter_output_health(tmp_path, today, rows)
    assert level == 'warn' and 'invalid_prices' in message
    for arm in arms:
        arms[arm] = {'candidates': 3, 'written': 1, 'skipped': 2, 'skip_reasons': {'invalid_prices': 2}}
    arms['sb_early'] = {'candidates': 0, 'written': 0, 'skipped': 0, 'skip_reasons': {}}
    assert jf._au_benter_output_health(tmp_path, today, rows)[0] == 'bad'
    arms['sb_early'] = {'candidates': 3, 'written': 0, 'skipped': 3, 'skip_reasons': {}}
    assert jf._au_benter_output_health(tmp_path, today, rows)[0] == 'bad'


def test_hkjc_benter_first_output_and_race_day(tmp_path):
    from datetime import date
    assert jf._hkjc_benter_health(tmp_path, date(2026, 12, 29))[0] == 'ok'
    assert jf._hkjc_benter_health(tmp_path, date(2026, 12, 30))[0] == 'bad'
    meeting = tmp_path / '2026-12-29_HappyValley'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text('{"1": {}}')
    output = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    output.write_text(json.dumps({'kind': 'seal', 'date': '2026-12-28', 'venue': 'ShaTin'}) + '\n')
    assert jf._hkjc_benter_health(tmp_path, date(2026, 12, 30))[0] == 'bad'
    seal = {'kind': 'seal', 'date': '2026-12-29', 'venue': 'HappyValley', 'race': 1,
            'model_version': 'v1', 'snapshot_sha256': 'abc', 'quote_sha256': 'def',
            'runners': [{'no': '1', 'name': '甲'}, {'no': '2', 'name': '乙'}]}
    result = {'kind': 'result', 'date': '2026-12-29', 'venue': 'HappyValley', 'race': 1,
              'winner_no': '1', 'winner_name': '甲(J123)'}
    output.write_text(json.dumps(seal) + '\n')
    assert jf._hkjc_benter_health(tmp_path, date(2027, 1, 1))[0] == 'bad'
    output.write_text(''.join(json.dumps(r) + '\n' for r in (seal, result)))
    assert jf._hkjc_benter_health(tmp_path, date(2027, 1, 1))[0] == 'ok'
    output.write_text(''.join(json.dumps(r) + '\n' for r in (seal, result, {**result, 'kind': 'settle_error'})))
    assert jf._hkjc_benter_health(tmp_path, date(2027, 1, 1))[0] == 'bad'


def test_hkjc_benter_void_and_aging_errors(tmp_path):
    from datetime import date
    output = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    rows = []
    for day in ('2026-12-20', '2026-12-23', '2026-12-26', '2026-12-29'):
        meeting = tmp_path / f'{day}_HappyValley'
        meeting.mkdir()
        names = [{'no': '1', 'name': '甲'}, {'no': '2', 'name': '乙'}]
        result = {'racedate': day, 'venue': 'HappyValley', 'race_no': 1,
                  'results': [{'horse_no': '1', 'horse_name': '甲', 'pos': '1'},
                              {'horse_no': '2', 'horse_name': '乙', 'pos': 'SCR'}]}
        (meeting / '全日賽果.json').write_text(json.dumps({'1': result}))
        base = {'date': day, 'venue': 'HappyValley', 'race': 1}
        rows.extend([{**base, 'kind': 'seal', 'runners': names}, {**base, 'kind': 'void', 'reason': 'scratched_after_seal'}])
    output.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert jf._hkjc_benter_health(tmp_path, date(2026, 12, 30))[0] == 'ok'
    rows[1] = {**rows[1], 'kind': 'settle_error'}
    output.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    level, message = jf._hkjc_benter_health(tmp_path, date(2026, 12, 30))
    assert level == 'warn' and '2026-12-20' in message
    rows[3] = {**rows[3], 'kind': 'settle_error'}
    output.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    level, message = jf._hkjc_benter_health(tmp_path, date(2026, 12, 30))
    assert level == 'bad' and '2026-12-23' in message and '2026-12-20' in message
    # A new void without matching official proof cannot clear a previous error.
    result['racedate'] = '2026-12-23'
    result['results'][1]['pos'] = '2'
    (tmp_path / '2026-12-23_HappyValley/全日賽果.json').write_text(json.dumps({'1': result}))
    rows.append({'kind': 'void', 'date': '2026-12-23', 'venue': 'HappyValley', 'race': 1, 'reason': 'scratched_after_seal'})
    output.write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert jf._hkjc_benter_health(tmp_path, date(2026, 12, 30))[0] == 'bad'


def test_hkjc_benter_old_missing_and_conflicting_events(tmp_path):
    from datetime import date
    meeting = tmp_path / '2026-12-20_HappyValley'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text('{"1": {}}')
    level, message = jf._hkjc_benter_health(tmp_path, date(2027, 1, 5))
    assert level == 'warn' and '--backfill-from' in message
    base = {'date': '2026-12-20', 'venue': 'HappyValley', 'race': 1}
    rows = [{**base, 'kind': kind} for kind in ('seal', 'result', 'void', 'settle_error')]
    rows[2]['reason'] = 'scratched_after_seal'
    (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
    assert jf._hkjc_benter_health(tmp_path, date(2026, 12, 20))[0] == 'bad'


def test_hkjc_benter_switch_day_and_place_independence(tmp_path, monkeypatch):
    from datetime import date, timedelta
    monkeypatch.syspath_prepend(str(Path(jf.__file__).resolve().parents[1] / 'skills/hkjc_racing/hkjc_daily_auto'))
    import hkjc_benter_stage2 as stage

    switch = date(2026, 12, 25)
    monkeypatch.setattr(stage, 'HKJC_WIN_V2_SWITCH_DAY', switch.isoformat())
    earlier = switch - timedelta(days=1)
    for day in (earlier, switch):
        meeting = tmp_path / f'{day}_HappyValley'
        meeting.mkdir()
        (meeting / '全日賽果.json').write_text('{"1": {}}')
    assert jf._hkjc_benter_health(tmp_path, earlier)[0] == 'ok'
    assert jf._hkjc_benter_health(tmp_path, switch)[0] == 'bad'
    ledger = tmp_path / 'HKJC_Benter_Stage2.jsonl'
    ledger.write_text(json.dumps({'kind': 'place_seal', 'date': earlier.isoformat(),
                                  'venue': 'HappyValley', 'race': 1}) + '\n')
    assert jf._hkjc_benter_win_health(tmp_path, earlier)[0] == 'ok'
    assert jf._hkjc_benter_place_health(tmp_path, earlier)[0] == 'bad'
    assert jf._hkjc_benter_win_health(tmp_path, switch)[0] == 'bad'


def test_exotic_shadow_only_expected_after_meeting_and_grace(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(jf, 'EXOTIC_ROLLOUT', date(2026, 12, 16))  # 邏輯測試用固定日期
    tz = ZoneInfo('Asia/Hong_Kong')
    now = lambda day: datetime(2026, 12, day, 12, tzinfo=tz).timestamp()
    meeting = tmp_path / '2026-12-16_ShaTin'
    meeting.mkdir()
    assert jf.exotic_shadow_health(now(16), tmp_path)[0] == 'ok'
    assert jf.exotic_shadow_health(now(17), tmp_path)[0] == 'warn'
    assert jf.exotic_shadow_health(now(30), tmp_path)[0] == 'bad'
    (meeting / jf.EXOTIC_SHADOW_OUTPUT).write_text(json.dumps({'meeting': meeting.name, 'races': {'1': {}}}))
    assert jf.exotic_shadow_health(now(17), tmp_path)[0] == 'warn'
    from hkjc_exotic_shadow import _digest
    pools = {p: [{'combination': [1, 2], 'model_probability': .2}] for p in ('Q', 'QP', 'TRIO')}
    prediction = {'races': {'1': {'start_at': '2026-12-16T15:00:00+08:00', 'horse_numbers': [1, 2], 'pools': pools}}}
    (meeting / jf.EXOTIC_SHADOW_OUTPUT).write_text(json.dumps({'meeting': meeting.name, 'prediction': prediction,
        'prediction_sha256': _digest(prediction), 'price_seals': {}}))
    assert jf.exotic_shadow_health(now(17), tmp_path)[0] == 'ok'
    doc = json.loads((meeting / jf.EXOTIC_SHADOW_OUTPUT).read_text())
    doc['settlement'] = {'status': 'settle_error', 'rows': []}
    (meeting / jf.EXOTIC_SHADOW_OUTPUT).write_text(json.dumps(doc))
    assert jf.exotic_shadow_health(now(17), tmp_path)[0] == 'bad'
    del doc['settlement']
    (meeting / jf.EXOTIC_SHADOW_OUTPUT).write_text(json.dumps(doc))
    second = tmp_path / '2026-12-18_HappyValley'
    second.mkdir()
    assert jf.exotic_shadow_health(now(19), tmp_path)[0] == 'bad'


def test_exotic_missing_meeting_with_scheduled_run_is_bad(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setattr(jf, 'EXOTIC_ROLLOUT', date(2026, 12, 16))  # 邏輯測試用固定日期
    run = tmp_path / 'attempt.json'
    run.write_text(json.dumps({'state': 'succeeded', 'operations': [{'detail': {'meeting': '2026-12-16|ShaTin'}}]}))
    monkeypatch.setitem(jf.REGISTRY, 'hkjc-wong-choi.prerace', ([str(run)], 13))
    now = datetime(2026, 12, 17, 12, tzinfo=ZoneInfo('Asia/Hong_Kong')).timestamp()
    assert jf.exotic_shadow_health(now, tmp_path)[0] == 'bad'
    (tmp_path / '2026-12-16_HappyValley').mkdir()
    assert jf.exotic_shadow_health(now, tmp_path)[0] == 'bad'


def test_exotic_warning_cannot_mask_failed_run(monkeypatch):
    monkeypatch.setattr(jf, 'check', lambda *args: {'registered': True, 'age_hours': 1, 'fresh': True,
        'state': 'failed', 'benign': False, 'sleep_data_available': None})
    monkeypatch.setattr(jf, 'exotic_shadow_health', lambda *args: ('warn', 'missing'))
    assert jf.classify('hkjc-wong-choi.prerace', 0)[0] == 'bad'


def test_exotic_rollout_is_after_actual_deploy():
    """ed5671b3 喺 12-17 先上線；12-16 跑馬地冇 shadow，唔准當缺封印（Astra 12-17 審計）。"""
    assert jf.EXOTIC_ROLLOUT >= date(2026, 12, 18)


def test_step_labels_are_registered_and_checked_daily():
    """冇自己 plist 嘅 step label 一定要喺 REGISTRY，而且 daily health 唔准當「未安裝」跳過。"""
    assert jf.STEP_LABELS <= set(jf.REGISTRY)
    assert {"hkjc-wong-choi.benter-stage2", "au-wong-choi.benter-stage2"} <= jf.STEP_LABELS


def test_au_benter_old_offline_and_already_sealed(tmp_path):
    day = '2026-12-19'
    meeting = tmp_path / (day + ' Test Race 1-2')
    meeting.mkdir()
    (meeting / 'Race_Results_Test.json').write_text('{}')
    assert jf._au_benter_output_health(tmp_path, date(2026, 12, 23), [{'day': day, 'status': 'offline'}])[0] == 'warn'
    arms = {arm: {'candidates': 1, 'written': 0, 'skipped': 1, 'skip_reasons': {'already_sealed': 1}} for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')}
    rows = [{'day': day, 'status': 'ok', 'arms': arms}]
    assert jf._au_benter_output_health(tmp_path, date(2026, 12, 23), rows)[0] == 'warn'
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(json.dumps({'day': day, 'arm': arm, 'meeting': day + ' Test Race 1-2', 'race': 1}) + '\n' for arm in arms))
    assert jf._au_benter_output_health(tmp_path, date(2026, 12, 23), rows)[0] == 'ok'


def test_au_benter_collects_bad_after_warning_and_old_offline(tmp_path):
    for day in ('2026-12-19', '2026-12-20'):
        meeting = tmp_path / (day + '_Test')
        meeting.mkdir()
        (meeting / 'Race_Results_Test.json').write_text('{}')
    rows = [{'day': '2026-12-19', 'status': 'offline'},
            {'day': '2026-12-20', 'status': 'ok', 'arms': {}}]
    level, detail = jf._au_benter_output_health(tmp_path, date(2026, 12, 22), rows)
    assert level == 'bad' and 'offline' in detail
    level, detail = jf._au_benter_output_health(tmp_path, date(2027, 1, 10), rows[:1])
    assert level == 'bad' and 'offline' in detail


def test_au_benter_written_count_requires_matching_seals(tmp_path):
    day = '2026-12-19'
    meeting = tmp_path / (day + ' Test Race 1-2')
    meeting.mkdir()
    (meeting / 'Race_Results_Test.json').write_text('{}')
    arms = {arm: {'candidates': 2, 'written': 2, 'skipped': 0, 'skip_reasons': {}} for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')}
    rows = [{'day': day, 'status': 'ok', 'arms': arms}]
    path = tmp_path / 'AU_Benter_Stage2.jsonl'
    path.write_text(''.join(json.dumps({'day': day, 'arm': arm, 'meeting': day + ' Test Race 1-2', 'race': 1}) + '\n' for arm in arms))
    assert jf._au_benter_output_health(tmp_path, date(2026, 12, 20), rows)[0] == 'bad'
    first = path.read_text()
    path.write_text(first * 2)
    assert jf._au_benter_output_health(tmp_path, date(2026, 12, 20), rows)[0] == 'bad'
    path.write_text(first + first.replace('"race": 1', '"race": 2'))
    assert jf._au_benter_output_health(tmp_path, date(2026, 12, 20), rows) is None


def test_au_exotic_registered_with_benter_freshness():
    patterns, hours = jf.REGISTRY['au-wong-choi.exotic-shadow']
    assert patterns[0].endswith('/* Race *-*/AU_Exotic_Shadow.json')
    assert hours == jf.REGISTRY['au-wong-choi.benter-stage2'][1]
    assert 'au-wong-choi.exotic-shadow' in jf.STEP_LABELS


def test_au_exotic_archive_and_non_race_grace(tmp_path, monkeypatch):
    from zoneinfo import ZoneInfo
    label = 'au-wong-choi.exotic-shadow'
    monkeypatch.setattr(jf, 'AU_RACING', tmp_path)
    monkeypatch.setitem(jf.REGISTRY, label, ([str(tmp_path / '* Race *-*' / 'AU_Exotic_Shadow.json'),
                                              str(tmp_path / 'Archive' / '* Race *-*' / 'AU_Exotic_Shadow.json')], 72))
    now = datetime(2026, 12, 19, 11, tzinfo=ZoneInfo('Australia/Sydney'))
    assert jf.classify(label, 0, now.timestamp())[0] == 'ok'
    meeting = tmp_path / '2026-12-19 Venue Race 1-2'
    meeting.mkdir()
    assert jf.classify(label, 0, now.replace(hour=10, minute=29).timestamp())[0] == 'ok'
    assert jf.classify(label, 0, now.timestamp())[0] == 'bad'
    archived = tmp_path / 'Archive' / '2026-12-18 Venue Race 1-2'
    archived.mkdir(parents=True)
    path = archived / 'AU_Exotic_Shadow.json'
    path.write_text('{}')
    os.utime(path, (now.timestamp(), now.timestamp()))
    assert jf.classify(label, 0, now.timestamp())[0] == 'ok'


def test_mixed_benter_reruns_require_distinct_new_and_existing_races(tmp_path):
    day, today = '2026-12-19', date(2026, 12, 20)
    meeting = tmp_path / (day + ' Test Race 1-3')
    meeting.mkdir()
    (meeting / 'Race_Results_Test.json').write_text('{}')
    arms = {arm: {'candidates': 3, 'written': 0, 'skipped': 3,
                  'skip_reasons': {'already_sealed': 2, 'no_probability': 1}}
            for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')}
    rows = [{'day': day, 'status': 'ok', 'arms': arms}]
    seals = [{'day': day, 'arm': arm, 'meeting': meeting.name, 'race': race}
             for arm in arms for race in (1, 2)]
    path = tmp_path / 'AU_Benter_Stage2.jsonl'
    def check():
        path.write_text(''.join(json.dumps(s) + '\n' for s in seals))
        return jf._au_benter_output_health(tmp_path, today, rows)
    level, detail = check()
    assert level == 'warn' and '原有封印 2 場' in detail and 'no_probability 1 場' in detail
    assert '全部跳過' not in detail
    arms['bf_t10']['no_probability_details'] = {'scoring_after_quote': 1}
    assert '評分遲過報價 1' in check()[1]
    for invalid in ({'no_quote': True}, {'private': 1}, {'no_match': 2}, {}, None):
        arms['bf_t10']['no_probability_details'] = invalid
        level, detail = check()
        assert level == 'bad' and 'private' not in detail
    arms['bf_t10'] = {'candidates': 3, 'written': 1, 'skipped': 2, 'skip_reasons': {'already_sealed': 2}}
    assert check()[0] == 'bad'
    seals.append({**seals[0], 'race': 3})
    assert check()[0] == 'warn'
    for invalid in (True, 0, '3', 4):
        seals[-1]['race'] = invalid
        assert check()[0] == 'bad'


def test_au_benter_wrong_meeting_venue_fails_even_when_count_matches(tmp_path):
    day, today = '2026-12-19', date(2026, 12, 20)
    meeting = tmp_path / (day + ' Randwick Race 1-2')
    meeting.mkdir()
    (meeting / 'Race_Results_Randwick.json').write_text('{}')
    arms = {arm: {'candidates': 2, 'written': 2, 'skipped': 0, 'skip_reasons': {}}
            for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')}
    rows = [{'day': day, 'status': 'ok', 'arms': arms}]
    path = tmp_path / 'AU_Benter_Stage2.jsonl'

    def write(meetings):
        path.write_text(''.join(
            json.dumps({'day': day, 'arm': arm, 'meeting': name, 'race': race}) + '\n'
            for arm in arms for race, name in enumerate(meetings, 1)
        ))
        return jf._au_benter_output_health(tmp_path, today, rows)

    wrong = day + ' Elsewhere Race 1-2'
    level, detail = write([wrong, wrong])
    assert level == 'bad' and '場地同已完成場次不符' in detail and 'Elsewhere' in detail
    level, detail = write([meeting.name, wrong])
    assert level == 'bad' and 'Elsewhere' in detail
    wrong_range = day + ' Randwick Race 1-3'
    level, detail = write([wrong_range, wrong_range])
    assert level == 'bad' and wrong_range in detail
    assert write([meeting.name, meeting.name]) is None
    archived = tmp_path / 'Archive' / meeting.name
    archived.parent.mkdir()
    meeting.rename(archived)
    assert write([meeting.name, meeting.name]) is None


def test_hkjc_benter_dead_heat_needs_official_proof(tmp_path):
    from datetime import date
    meeting = tmp_path / '2026-12-23_HappyValley'
    meeting.mkdir()
    official = meeting / '全日賽果.json'
    def results(second='1 平頭馬'):
        official.write_text(json.dumps({'1': {'racedate': '2026-12-23', 'venue': 'HappyValley', 'race_no': 1, 'results': [
            {'horse_no': '1', 'horse_name': '甲', 'pos': '1 平頭馬'},
            {'horse_no': '2', 'horse_name': '乙', 'pos': second}]}}, ensure_ascii=False))
    base = {'date': '2026-12-23', 'venue': 'HappyValley', 'race': 1}
    seal = {**base, 'kind': 'seal', 'runners': [{'no': '1', 'name': '甲'}, {'no': '2', 'name': '乙'}]}
    error = {**base, 'kind': 'settle_error', 'reason': 'missing or ambiguous winner'}
    void = {**base, 'kind': 'void', 'reason': 'dead_heat_winner'}
    result = {**base, 'kind': 'result', 'winner_no': '1', 'winner_name': '甲'}
    def level(*rows):
        (tmp_path / 'HKJC_Benter_Stage2.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
        return jf._hkjc_benter_health(tmp_path, date(2026, 12, 24))[0]
    results()
    assert level(seal, error, void) == 'ok'
    assert level(seal, error) == 'bad'
    assert level(seal, void, result) == 'bad'
    assert level(seal, void, {**error, 'reason': 'runner identity mismatch'}) == 'bad'
    assert level({**seal, 'runners': [{'no': '1'}, {'no': '2', 'name': '乙'}]}, void) == 'bad'
    results('2')
    assert level(seal, error, void) == 'bad'
    assert level(seal, void) == 'bad'
    assert level(seal, {k: v for k, v in void.items() if k != 'date'}) == 'bad'
    official.unlink()
    assert level(seal, error, void) == 'bad'


def test_main_table_shows_a_deliberately_paused_job(monkeypatch, tmp_path, capsys):
    (tmp_path / 'paused-launchd').mkdir()
    (tmp_path / 'paused-launchd/com.antigravity.central-wong-choi.research-review.plist').write_text('x')
    monkeypatch.setenv('WC_PAUSED_LAUNCHD_ROOT', str(tmp_path))
    monkeypatch.setattr(jf, 'PLIST_DIR', tmp_path)
    monkeypatch.setattr(jf, '_not_loaded', lambda label: True)
    monkeypatch.setattr(jf, 'REGISTRY', {'central-wong-choi.research-review': ([], 28), 'other.job': ([], 28)})
    jf.main([])
    paused, other = sorted(capsys.readouterr().out.splitlines(), key=lambda line: 'other.job' in line)
    assert paused.startswith('⏸') and other.startswith('❌')

    (tmp_path / 'com.antigravity.central-wong-choi.research-review.plist').write_text('x')
    jf.main([])
    assert '⏸' not in capsys.readouterr().out
    (tmp_path / 'com.antigravity.central-wong-choi.research-review.plist').unlink()
    monkeypatch.setattr(jf, '_not_loaded', lambda label: False)
    jf.main([])
    assert '⏸' not in capsys.readouterr().out


def test_launchctl_problems_never_count_as_not_loaded(monkeypatch):
    for outcome, expected in ((113, True), (0, False), (1, False), (subprocess.TimeoutExpired('launchctl', 10), False)):
        def run(*_a, outcome=outcome, **_k):
            if isinstance(outcome, Exception):
                raise outcome
            return subprocess.CompletedProcess([], outcome)
        monkeypatch.setattr(jf.subprocess, 'run', run)
        assert jf._not_loaded('x') is expected


def test_aware_extreme_date_safe_local_conversion():
    from datetime import datetime as real_datetime
    class LocalBroken(real_datetime):
        @classmethod
        def fromtimestamp(cls, timestamp, tz=None):
            raise ValueError('year 0 is out of range')
    with patch.object(jf, 'datetime', LocalBroken):
        assert jf._parse_iso_ts('0001-01-01T00:00:00+00:00') is None


def test_control_registry_uses_configured_root(tmp_path):
    env = dict(os.environ, WONGCHOI_CONTROL_STATE_ROOT=str(tmp_path))
    code = "import sys; sys.path.insert(0, '.agents/scripts'); import job_freshness as j; print(j.CP)"
    proc = subprocess.run([sys.executable, '-c', code], env=env, text=True, capture_output=True, check=True)
    assert proc.stdout.strip() == str(tmp_path / 'runs')
    root = str(jf.CP.parent)
    for label in ('central-wong-choi.model-probe', 'central-wong-choi.astra-audit', 'central-wong-choi.review-weekly', 'central-wong-choi.health-sweep', 'central-wong-choi.self-repair', 'central-wong-choi.data-health', 'central-wong-choi.offsite-backup'):
        assert all(p.startswith(root + '/') for p in jf.REGISTRY[label][0])


def test_midday_supersession_uses_current_plist(tmp_path, monkeypatch):
    label = 'au-wong-choi.midday'
    monkeypatch.setattr(jf, 'CP', tmp_path / 'runs')
    monkeypatch.setattr(jf, 'PLIST_DIR', tmp_path)
    (tmp_path / 'com.antigravity.au-wong-choi.midday.plist').write_bytes(plistlib.dumps({'ProgramArguments': ['run', '--slot', '12:45']}))
    out = jf.CP / 'au/2026-12-03/morning/12%3A45/attempt-2.json'
    out.parent.mkdir(parents=True)
    run = {'mode': 'morning', 'target_date': '2026-12-03', 'scheduled_slot': '12:45', 'state': 'blocked', 'status': 'blocked', 'reason': 'scheduler_locked', 'completed_at': '2026-12-03T01:00:00+00:00'}
    out.write_text(json.dumps(dict(run, state='succeeded', status='succeeded', completed_at='2026-12-03T02:00:00+00:00')))
    assert jf.benign_failure(label, run) == 'superseded_blocked'


def test_stale_running_manifest_retains_raw_state(tmp_path, monkeypatch):
    path = tmp_path / 'attempt.json'
    path.write_text(json.dumps({'state': 'running'}))
    now = time.time()
    os.utime(path, (now - 3 * 3600, now - 3 * 3600))
    monkeypatch.setitem(jf.REGISTRY, 'x.stuck', ([str(path)], 1))
    result = jf.check('x.stuck', now, plist_dir=tmp_path)
    assert result['state'] is None
    assert result['raw_state'] == 'running'
    assert not result['fresh_manifest']


def test_raw_state_uses_same_manifest_snapshot(tmp_path, monkeypatch):
    path = tmp_path / 'latest.json'
    path.write_text(json.dumps({'state': 'failed'}))
    now = time.time()
    os.utime(path, (now - 3 * 3600, now - 3 * 3600))
    monkeypatch.setitem(jf.REGISTRY, 'x.race', ([str(path)], 1))
    original = jf._read_json
    def read_then_replace(p):
        data = original(p)
        path.write_text(json.dumps({'state': 'running'}))
        return data
    monkeypatch.setattr(jf, '_read_json', read_then_replace)
    result = jf.check('x.race', now, plist_dir=tmp_path)
    assert result['raw_state'] == 'failed'
    assert result['age_hours'] == 3.0


def test_colab_work_evidence_boundaries():
    label = "central-wong-choi.colab-queue"
    start = 1795000000.0
    iso = lambda t: datetime.fromtimestamp(t).astimezone().isoformat()
    fresh = {"started_at": iso(start), "completed_at": iso(start + 60)}
    assert not jf.has_work_evidence(label, fresh, start)
    for timestamp in (start - 1, start, start + 61):
        fresh["work_started_at"] = iso(timestamp)
        assert not jf.has_work_evidence(label, fresh, start)
    fresh["work_started_at"] = "invalid"
    assert not jf.has_work_evidence(label, fresh, start)
    fresh["work_started_at"] = iso(start + 1)
    assert jf.has_work_evidence(label, fresh, start)
    assert jf.has_work_evidence(label, fresh, start)
    assert jf.has_work_evidence("other", {}, start)


def test_au_closed_market_gaps_warn_on_race_day_and_next_morning_only(tmp_path, monkeypatch):
    day = date(2026, 12, 24)
    meeting = tmp_path / f'{day} Wagga Race 1-2'
    meeting.mkdir()
    (meeting / 'Race_Results_Official.json').write_text('{}')
    arms = {}
    seals = []
    for arm, gap in [('sb_early', 'scratched_field_mismatch'), ('sb_place_early', 'score_after_quote'),
                     ('bf_t10', 'no_probability'), ('bf_place_t10', 'no_probability')]:
        arms[arm] = dict(candidates=2, written=0, skipped=2, skip_reasons={'already_sealed': 1, gap: 1})
        if arm.startswith('bf'):
            arms[arm]['no_probability_details'] = {'no_quote': 1}
        seals.append(dict(day=str(day), meeting=meeting.name, arm=arm, race=1))
    rows = [dict(day=str(day), status='ok', arms=arms)]
    ledger = tmp_path / 'AU_Benter_Stage2.jsonl'
    ledger.write_text(''.join(json.dumps(s) + '\n' for s in seals))
    def check(offset):
        return jf._au_benter_output_health(tmp_path, day + timedelta(days=offset), rows)
    assert check(0)[0] == check(1)[0] == 'warn'
    level, detail = check(2)
    assert level == 'ok' and 'scratched_field_mismatch 1 場' in detail and 'score_after_quote 1 場' in detail
    assert check(2) == (level, detail)
    place = arms['sb_place_early']
    place['skip_reasons'] = {'no_eligible_scoring_snapshot': 1, 'already_sealed': 1}
    monkeypatch.setattr(jf, '_legacy_sb_timing', lambda *a: {})
    assert check(2)[0] == 'warn'
    monkeypatch.setattr(jf, '_legacy_sb_timing', lambda *a: {(meeting.name, 1): 'timing_match_only',
                                                           (meeting.name, 2): 'no_eligible_early_quote'})
    assert check(2)[0] == 'ok'
    place['skip_reasons'] = {'runner_mismatch': 1, 'already_sealed': 1}
    assert check(2)[0] == 'warn'
    monkeypatch.setattr(jf, '_legacy_sb_timing', lambda *a: {(meeting.name, 1): 'timing_match_only',
                                                           (meeting.name, 2): 'scratched_field_mismatch'})
    assert check(2)[0] == 'ok'
    place['skip_reasons'] = {'no_unique_early_quote': 1, 'already_sealed': 1}
    assert check(2)[0] == 'warn'
    place['skip_reasons'] = {'score_after_quote': 1}
    place.update(written=1, skipped=1)
    assert check(0)[0] == 'warn' and 'score_after_quote 1 場' in check(0)[1]
    assert check(2)[0] == 'ok'
    place['skip_reasons'] = {'invalid_odds_file': 1}
    assert check(2)[0] == 'warn'
    place['skip_reasons'] = {'score_after_quote': 1}
    arms['bf_t10']['no_probability_details'] = {'unknown_status': 1}
    assert check(2)[0] == 'warn'
    ledger.write_text('')
    assert check(2)[0] != 'ok'
    ledger.write_text('{')
    assert check(2)[0] == 'bad'


def test_au_missing_start_summary_survives_other_warnings_and_errors(tmp_path):
    old = tmp_path / '2026-12-27 Venue Race 1-1'
    old.mkdir()
    (old / 'Race_Results_Official.json').write_text('{}')
    arms = {a: dict(candidates=1, written=0, skipped=1, skip_reasons={'already_sealed': 1})
            for a in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')}
    (tmp_path / 'AU_Benter_Stage2.jsonl').write_text(''.join(
        json.dumps(dict(day='2026-12-27', meeting=old.name, race=1, arm=a)) + '\n' for a in arms))
    rows = [dict(day='2026-12-27', status='ok', arms=arms, missing_start=[['venue', 2]]),
            dict(day='2026-12-29', status='offline')]
    level, detail = jf._au_benter_output_health(tmp_path, date(2026, 12, 30), rows)
    assert level == 'warn' and 'offline' in detail and '2026-12-27 開跑時間漏錄 1 場' in detail
    arms['bf_t10']['candidates'] = 2
    level, detail = jf._au_benter_output_health(tmp_path, date(2026, 12, 30), rows)
    assert level == 'bad' and '2026-12-27 開跑時間漏錄 1 場' in detail


def test_tennis_dns_partial_requires_same_daily_workflow_to_finish(tmp_path, monkeypatch):
    label = 'tennis-wong-choi.daily'
    manifest = tmp_path / 'attempt-3.json'
    day, target = '2026-12-28', '2026-12-29'
    payload = dict(exit_code=75, mode='daily', reason='temporary_data_unavailable',
                   status='partial', target_date=target)
    data = dict(domain='tennis', mode='daily', scheduled_slot='18:00', state='partial', target_date=day,
                completed_at=day + 'T18:00:05+11:00',
                operations=[dict(operation='settle', status='partial', detail=dict(exit_code=75, source_payload=payload))])
    failed = datetime.fromisoformat(data['completed_at']).timestamp()
    now = failed + 6 * 3600
    def write():
        manifest.write_text(json.dumps(data))
        os.utime(manifest, (failed, failed))
    write()
    monkeypatch.setitem(jf.REGISTRY, label, ([str(manifest)], 28))
    monkeypatch.setattr(jf, 'TLOG', tmp_path)
    stderr = tmp_path / 'stderr'
    stderr.touch()
    os.utime(stderr, (failed + 7200, failed + 7200))
    (tmp_path / ('com.antigravity.' + label + '.plist')).write_bytes(plistlib.dumps(dict(StandardErrorPath=str(stderr))))
    def level(at=now):
        return jf.classify(label, 75, at, tmp_path)[0]
    log = tmp_path / 'tennis_daily_schedule.log'
    start = f'[{day}T21:46:50+11:00] Starting daily for {target}. run_source=manual mode=daily\n'
    health = f'[{day}T21:58:49+11:00] HEALTH_JSON ' + json.dumps(dict(date=target, severity='ok', horizon='next_day')) + '\n'
    done = f'[{day}T22:02:49+11:00] Scheduled workflow complete.\n'
    night = f'[{day}T23:00:05+11:00] Starting NIGHT 23:00 for {target}. run_source=launchd mode=night\n'
    assert level() == 'bad'
    for text in (night + health + done, start + health, start + night + done,
                 start.replace(target, day) + health + done, start + health.replace(target, day) + done,
                 start.replace('21:46:50', '18:00:05') + health + done,
                 start + health.replace('21:58:49', '23:00:00') + done,
                 start + night.replace('launchd', 'control-plane') + health + done):
        log.write_text(text)
        assert level() == 'bad'
    log.with_suffix('.log.1').write_text(start)
    log.write_text(health + done + night)
    assert level(failed + 3 * 3600) == 'bad'
    assert level() == level() == 'ok'
    assert jf.classify(label, 70, now, tmp_path)[0] == 'bad'
    rotated = log.with_suffix('.log.1')
    rotated.rename(log.with_suffix('.log.2'))
    assert level() == 'bad'  # The missing generation may contain a new start or failure.
    log.with_suffix('.log.2').rename(rotated)
    data['errors'] = ['unexpected']
    write()
    assert level() == 'bad'
    data['errors'] = []
    write()
    for severity in ('warning', 'expected_empty', 'error', 'retry', 'warn'):
        log.write_text(health.replace('"ok"', json.dumps(severity)) + done + night)
        assert level() == ('ok' if severity in ('warning', 'expected_empty') else 'bad')
    log.write_text(health + done + night)
    os.utime(stderr, (now - 1, now - 1))
    assert level() != 'ok'
    os.utime(stderr, (failed, failed))
    payload['reason'] = 'disk_headroom_low'
    write()
    assert level() == 'bad'
