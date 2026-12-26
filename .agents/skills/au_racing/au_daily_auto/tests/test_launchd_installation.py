#!/usr/bin/env python3
from __future__ import annotations

import plistlib
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent


class LaunchdInstallationTests(unittest.TestCase):
    def _plist(self, label: str) -> dict:
        path = HERE / "launchd" / f"{label}.plist.template"
        return plistlib.loads(path.read_bytes())

    def test_every_runtime_job_has_a_reinstallable_template(self):
        labels = (
            "com.antigravity.au-wong-choi.evening-analyse",
            "com.antigravity.au-wong-choi.evening",
            "com.antigravity.au-wong-choi.morning",
            "com.antigravity.au-wong-choi.midday",
            "com.antigravity.au-wong-choi.healthcheck",
            "com.antigravity.au-wong-choi.boot-recovery",
            "com.antigravity.au-wong-choi.bot",
        )
        installer = (HERE / "install_macos_launchd.sh").read_text(encoding="utf-8")
        for label in labels:
            self.assertEqual(self._plist(label)["Label"], label)
            labels_block = installer.split("LABELS=(", 1)[1].split(")", 1)[0]
            self.assertIn(label, labels_block.split())

    def test_evening_split_schedule_times_and_modes(self):
        analyse = self._plist("com.antigravity.au-wong-choi.evening-analyse")
        self.assertEqual(analyse["StartCalendarInterval"], {"Hour": 19, "Minute": 0})
        self.assertEqual(analyse["ProgramArguments"][2], "evening-analyse")
        self.assertTrue(analyse["ProgramArguments"][1].endswith("/run_au_daily_schedule.sh"))
        evening = self._plist("com.antigravity.au-wong-choi.evening")
        self.assertEqual(evening["StartCalendarInterval"], {"Hour": 22, "Minute": 30})
        self.assertEqual(evening["ProgramArguments"][2], "evening")
        self.assertTrue(evening["ProgramArguments"][1].endswith("/run_au_daily_schedule.sh"))

    def test_midday_refresh_only_refreshes_and_owns_its_slot(self):
        # 用獨立 slot：唔傳 --slot 會食咗 10:00 morning 嗰格（control plane 按 mode 推 slot）。
        args = self._plist("com.antigravity.au-wong-choi.midday")["ProgramArguments"]
        self.assertTrue(args[1].endswith("/run_au_daily_schedule.sh"))
        self.assertEqual(args[2], "morning")
        slot = args[args.index("--slot") + 1]
        self.assertNotEqual(slot, "10:00")
        self.assertIn("--skip-review", args)
        self.assertIn("--skip-analysis", args)

    def test_afternoon_refreshes_each_own_a_distinct_slot(self):
        # 2026-10-12：12:00 之後退出嘅馬一直掛喺 dashboard 做首選。每個時段要自己個
        # slot，唔可以共用 12:00，否則 control plane 會當重複 run 跳過。
        slots = set()
        for label, hour in (("com.antigravity.au-wong-choi.midday", 12),
                            ("com.antigravity.au-wong-choi.afternoon", 14),
                            ("com.antigravity.au-wong-choi.late", 16)):
            plist = self._plist(label)
            self.assertEqual(plist["Label"], label)
            self.assertEqual(plist["StartCalendarInterval"]["Hour"], hour)
            args = plist["ProgramArguments"]
            self.assertEqual(args[2], "morning")
            self.assertIn("--skip-review", args)
            self.assertIn("--skip-analysis", args)
            slots.add(args[args.index("--slot") + 1])
        self.assertEqual(slots, {"12:00", "14:00", "16:00"})

    def test_auxiliary_jobs_use_the_environment_wrapper(self):
        for label, task in (("com.antigravity.au-wong-choi.healthcheck", "healthcheck"),
                            ("com.antigravity.au-wong-choi.boot-recovery", "boot-recovery"),
                            ("com.antigravity.au-wong-choi.bot", "bot")):
            args = self._plist(label)["ProgramArguments"]
            self.assertTrue(args[1].endswith("/run_au_auxiliary.sh"))
            self.assertEqual(args[2], task)

    def test_boot_recovery_runs_only_at_load_without_interval(self):
        plist = self._plist("com.antigravity.au-wong-choi.boot-recovery")
        self.assertIs(plist.get("RunAtLoad"), True)
        self.assertNotIn("StartInterval", plist)
        self.assertNotIn("StartCalendarInterval", plist)
        args = plist["ProgramArguments"]
        self.assertTrue(args[1].endswith("/run_au_auxiliary.sh"))
        self.assertEqual(args[2], "boot-recovery")
        wrapper = (HERE / "run_au_auxiliary.sh").read_text(encoding="utf-8")
        self.assertIn("boot-recovery)", wrapper)
        self.assertIn("--recover-killed-evening-only", wrapper)

    def test_scheduled_runner_waits_for_remote_dns_before_self_update(self):
        runner = (HERE / "run_au_daily_schedule.sh").read_text(encoding="utf-8")
        gate = runner.index('"$NETWORK_READINESS"')
        update = runner.index('"$SELF_UPDATE" --print-warning')
        self.assertLess(gate, update)
        for host in ("github.com", "wongchoi-dashboard.pages.dev",
                     "www.sportsbet.com.au"):
            self.assertIn(f"--host {host}", runner)


if __name__ == "__main__":
    unittest.main()

    def test_mobile_sectionals_job_runs_in_the_quiet_window(self):
        # EXP-20261116-20：04:30 抓手機逐駒分段，避開 22:00 evening job 同 10:00–16:00 refresh（全部都打 sportsbetform）。
        plist = self._plist("com.antigravity.au-wong-choi.mobile-sectionals")
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 4, "Minute": 30})
        args = plist["ProgramArguments"]
        self.assertTrue(args[1].endswith("/run_au_auxiliary.sh"))
        self.assertEqual(args[2], "mobile-sectionals")
        wrapper = (HERE / "run_au_auxiliary.sh").read_text(encoding="utf-8")
        self.assertIn("mobile-sectionals)", wrapper)
        self.assertIn("au_mobile_sectionals.py", wrapper)
