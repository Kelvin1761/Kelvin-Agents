"""self_repair：fake launchctl／freshness／state，唔會真係叫 launchctl。"""
from __future__ import annotations

import fcntl
import json
import os
import plistlib
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import job_freshness  # noqa: E402
import self_repair as sr  # noqa: E402

NOW = 1_795_000_000.0  # 固定時間
TICK = "tennis-wong-choi.settle"      # REPAIR_SAFE
SLOT = "au-wong-choi.morning"         # 日曆 slot job


class FakeSystem(sr.System):
    def __init__(self, tmp: Path, plists: dict, *, disabled=(), paused=(), busy=(), free=50.0,
                 alive=(), mounted=True, recovery_mtime=None):
        self.plists = {}
        for label in plists:
            p = tmp / f"{sr.PREFIX}{label}.plist"
            p.write_bytes(plistlib.dumps({"Label": sr.PREFIX + label}))
            self.plists[label] = p
        self.info = plists  # label → ("loaded", info) | ("missing", None) | ("error", msg)
        self.disabled = None if disabled is None else set(disabled)
        self.paused = set(paused)
        self.busy = {str(b) for b in busy}
        self.free = free
        self.alive = set(alive)
        self.mounted = mounted
        self.recovery_mtime = recovery_mtime
        self.calls: list[tuple] = []
        self.telegrams: list[str] = []
        self.on_act = None
        self.tails, self.jsons, self.mtimes, self.outputs = {}, {}, {}, None
        self.telegram_result = {"status": "sent"}

    def _run(self, cmd, timeout=30):
        self.calls.append(("run", tuple(cmd)))
        return 0, ""

    def unresolved_network_hosts(self):
        return []

    def installed_plists(self):
        return dict(self.plists)

    def launchctl_print(self, label):
        return self.info[label]

    def disabled_labels(self):
        return self.disabled

    def paused_labels(self):
        return self.paused

    def _record(self, call):
        self.calls.append(call)
        if self.on_act:
            self.on_act(call)
        return 0, ""

    def bootstrap(self, plist):
        return self._record(("bootstrap", plist.name))

    def kickstart(self, label):
        return self._record(("kickstart", label))

    def file_in_use(self, path):
        return str(path) in self.busy

    def pid_alive(self, pid):
        return pid in self.alive

    def newest_mtime(self, folder):
        return self.recovery_mtime

    def disk_free_gb(self):
        return self.free

    def is_mounted(self, path):
        return self.mounted

    def run_cleaner(self, cmd):
        return self._record(("cleaner", Path(cmd[1]).name))

    def tail(self, path, lines=80):
        return self.tails.get(str(path), "")

    def newest_output(self, patterns):          # 唔讀真 ~/WongChoiData
        return self.outputs

    def read_json(self, path):
        return self.jsons.get(str(path))

    def mtime(self, path):
        return self.mtimes.get(str(path))

    def send_telegram(self, text):
        self.telegrams.append(text)
        return self.telegram_result

    def spawn_llm(self, cmd, cwd, out):
        self.calls.append(("llm", tuple(cmd)))
        return 4242


def loaded(running=False):
    return ("loaded", {"loaded": True, "state": "running" if running else "not running",
                       "pid": 99 if running else None, "last_exit": 0, "running": running})


MISSING = ("missing", None)


def span(start, end=None):
    """明確開始＋完成時間（驗證要求）。"""
    end = start + 60 if end is None else end
    return {"started_at": sr._iso(start), "completed_at": sr._iso(end), "run_at": sr._iso(end)}


class SelfRepairTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.control = self.tmp / "control"
        self.control.mkdir()
        self._locks = sr.PRODUCTION_LOCKS
        sr.PRODUCTION_LOCKS = [self.tmp / "prod.lock"]
        self.fresh = {}

    def tearDown(self):
        sr.PRODUCTION_LOCKS = self._locks
        self._tmp.cleanup()

    def freshness(self, label, now):
        return self.fresh.get(label, {"fresh": True, "state": "succeeded"})

    def make(self, system, *, dry_run=False, now=NOW, allow_llm=False, holders=(), summary_hour=24):
        return sr.SelfRepair(system, dry_run=dry_run, now=now, control=self.control,
                             freshness=self.freshness, allow_llm=allow_llm, holder_records=list(holders),
                             summary_hour=summary_hour)

    def stale(self, label):
        self.fresh[label] = {"fresh": False, "age_hours": 9.0, "max_age_hours": 1, "state": None}

    def kinds(self, fake, kind):
        return [c for c in fake.calls if c[0] == kind]

    def test_one_network_incident_rechecks_each_member_after_restart(self):
        labels = (SLOT, "hkjc-wong-choi.lineup", "nba-wong-choi.final-refresh")
        fake = FakeSystem(self.tmp, {lab: loaded() for lab in labels})
        for idx, label in enumerate(labels):
            path = str(self.tmp / f"{idx}.json")
            detail = {"exit_code": 75, "network_failure": "outage" if idx < 2 else "source"}
            fake.jsons[path] = {"state": "partial", "operations": [{"detail": detail}],
                                **span(NOW - 70)}
            self.fresh[label] = {"fresh": True, "state": "partial", "manifest_path": path,
                                 "current_run_evidence": True, **span(NOW - 70)}
            fake.info[label][1]["last_exit"] = 75
        with mock.patch.object(sr.SelfRepair, "_launch_llm", autospec=True) as launch:
            first = self.make(fake, allow_llm=True).run()
            self.assertEqual([c.args[1]["label"] for c in launch.call_args_list], [labels[2]])
            group, = [item for item in first.unknown if item["label"] == "network.outage"]
            self.assertTrue(all(label in group["reason"] for label in labels[:2]))
            self.fresh[labels[0]] = {"fresh": True, "state": "succeeded", **span(NOW + 30)}
            fake.info[labels[0]] = loaded()
            second = self.make(fake, now=NOW + 1800, allow_llm=True).run()
            group, = [item for item in second.unknown if item["label"] == "network.outage"]
            self.assertIn(labels[1], group["reason"])
            self.assertNotIn(labels[0], group["reason"])
            self.fresh[labels[1]] = {"fresh": True, "state": "succeeded", **span(NOW + 1801)}
            fake.info[labels[1]] = loaded()
            third = self.make(fake, now=NOW + 3600, allow_llm=True).run()
            self.assertFalse(any(item["label"] == "network.outage" for item in third.unknown))

    def test_active_dispatch_is_waiting_on_its_own_network_attempt(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded(running=True)})
        # launchd still shows the preceding exit while the current dispatcher waits.
        path = str(self.tmp / "partial.json")
        fake.jsons[path] = {"state": "partial", "pid": 99, **span(NOW - 70),
                            "operations": [{"detail": {"exit_code": 75, "network_failure": "outage"}}]}
        self.fresh[SLOT] = {"fresh": True, "state": "partial", "manifest_path": path,
                            "current_run_evidence": True, **span(NOW - 70)}
        seen = self.make(fake).run()
        self.assertFalse(any(item.get("bundle") for item in seen.unknown))
        fake.jsons[path]["pid"] = 100
        self.assertTrue(any(item.get("bundle") for item in self.make(fake).run().unknown))

    def test_native_network_failures_need_both_probes_and_current_evidence(self):
        labels = (SLOT, "hkjc-wong-choi.lineup", "nba-wong-choi.final-refresh")
        fake = FakeSystem(self.tmp, {lab: loaded() for lab in labels})
        hosts = list(sr.network_readiness.ONLINE_HOSTS)
        fake.unresolved_network_hosts = mock.Mock(return_value=hosts[:1])
        for i, lab in enumerate(labels):
            path = str(self.tmp / f"native-{i}.json")
            fake.jsons[path] = {**span(NOW - 80), "state": "failed", "error": "network is unreachable"}
            self.fresh[lab] = {**span(NOW - 80), "state": "failed", "fresh": True,
                               "current_run_evidence": True, "manifest_path": path}
            fake.info[lab][1]["last_exit"] = 1
        fake.jsons[self.fresh[labels[1]]["manifest_path"]]["error"] = "HTTP 429"
        self.fresh[labels[2]]["current_run_evidence"] = False
        orig = self.make(fake).run()
        self.assertEqual({i["label"] for i in orig.unknown}, set(labels))
        fake.unresolved_network_hosts.return_value = hosts
        grouped = self.make(fake, now=NOW + 60).run()
        self.assertEqual({i["label"] for i in grouped.unknown}, {"network.outage", *labels[1:]})
        # Returning DNS or an older successful report cannot clear the failed job.
        fake.unresolved_network_hosts.return_value = []
        self.fresh[SLOT] = {"fresh": True, "current_run_evidence": True, "state": "succeeded", **span(NOW - 300)}
        fake.info[SLOT] = loaded()
        stale = self.make(fake, now=NOW + 1800).run()
        self.assertIn("network.outage", [i["label"] for i in stale.unknown])
        self.fresh[SLOT].update(span(NOW + 1800))
        healthy = self.make(fake, now=NOW + 3600).run()
        self.assertNotIn("network.outage", [i["label"] for i in healthy.unknown])

    # ── 1. bootstrap ──
    def test_unloaded_tick_job_bootstraps_only_on_second_confirming_run(self):
        fake = FakeSystem(self.tmp, {TICK: MISSING})
        self.make(fake).run()
        self.make(fake, now=NOW + 10 * 60).run()  # 未夠 25 分鐘
        self.assertFalse(self.kinds(fake, "bootstrap"))
        self.make(fake, now=NOW + 30 * 60).run()
        self.assertEqual(self.kinds(fake, "bootstrap"), [("bootstrap", f"{sr.PREFIX}{TICK}.plist")])

    def test_unloaded_calendar_slot_job_is_never_bootstrapped(self):
        fake = FakeSystem(self.tmp, {SLOT: MISSING})
        for i in range(3):
            report = self.make(fake, now=NOW + i * 3600).run()
        self.assertFalse(self.kinds(fake, "bootstrap"))
        self.assertEqual(report.unknown[0]["label"], SLOT)

    def test_launchctl_error_is_not_treated_as_unloaded(self):
        fake = FakeSystem(self.tmp, {TICK: ("error", "launchctl print rc=5: boom")})
        for i in range(3):
            report = self.make(fake, now=NOW + i * 3600).run()
        self.assertFalse(self.kinds(fake, "bootstrap"))
        self.assertIn("launchctl 查唔到狀態", report.unknown[0]["reason"])

    def test_system_maps_only_exit_113_to_missing(self):
        class Probe(sr.System):
            def __init__(self, rc):
                self.rc = rc

            def _run(self, cmd, timeout=30):
                return self.rc, "Could not find service" if self.rc == 113 else "Operation not permitted"
        self.assertEqual(Probe(113).launchctl_print("x"), ("missing", None))
        self.assertEqual(Probe(1).launchctl_print("x")[0], "error")

    def test_disabled_paused_ignored_or_unknown_disabled_set_never_bootstrap(self):
        labels = ["tennis-wong-choi.settle", "tennis-wong-choi.preclose", "tennis-wong-choi.betfair"]
        fake = FakeSystem(self.tmp, {lab: MISSING for lab in labels},
                          disabled={labels[0]}, paused={labels[1]})
        (self.control / "self_repair_ignore.json").write_text(json.dumps([labels[2]]))
        for i in range(3):
            self.make(fake, now=NOW + i * 3600).run()
        self.assertFalse(self.kinds(fake, "bootstrap"))
        fake2 = FakeSystem(self.tmp, {TICK: MISSING}, disabled=None)  # print-disabled 讀唔到
        for i in range(3):
            self.make(fake2, now=NOW + i * 3600).run()
        self.assertFalse(self.kinds(fake2, "bootstrap"))

    # ── release 互鎖 ──
    def test_release_in_progress_blocks_every_action(self):
        cases = [
            dict(busy={self.control / "auto-release.lock"}),
            dict(alive={777}),
            dict(recovery_mtime=NOW - 600),
        ]
        for kwargs in cases:
            (self.control / "auto-release.lock.json").write_text(json.dumps({"pid": 777}))
            fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded()}, free=5.0, **kwargs)
            self.stale("au-wong-choi.bot")
            report = self.make(fake).run()
            self.assertFalse(self.kinds(fake, "kickstart") + self.kinds(fake, "cleaner"), kwargs)
            self.assertTrue(any("release 互鎖" in n for n in report.notes), kwargs)

    def test_old_activation_snapshot_and_dead_holder_do_not_block(self):
        (self.control / "auto-release.lock.json").write_text(json.dumps({"pid": 777}))
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded()}, recovery_mtime=NOW - 86400)
        self.stale("au-wong-choi.bot")
        self.make(fake).run()
        self.assertEqual(self.kinds(fake, "kickstart"), [("kickstart", "au-wong-choi.bot")])

    # ── 2. kickstart ──
    def test_stale_safe_job_kickstarts_once_per_day_then_escalates(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded()})
        self.stale("au-wong-choi.bot")
        self.make(fake).run()
        report = self.make(fake, now=NOW + 1800).run()
        self.assertEqual(self.kinds(fake, "kickstart"), [("kickstart", "au-wong-choi.bot")])
        self.assertEqual([u["label"] for u in report.unknown], ["au-wong-choi.bot"])
        self.assertEqual(len(fake.telegrams), 1)

    def test_ledger_action_escalation_and_recovery(self):
        label = "au-wong-choi.bot"
        fake = FakeSystem(self.tmp, {label: loaded()})
        self.stale(label)
        self.make(fake).run()
        self.make(fake, now=NOW + 1800).run()
        self.fresh[label] = {"fresh": True, "state": "succeeded", **span(NOW + 3600)}
        self.make(fake, now=NOW + 3700).run()
        events = [json.loads(line) for line in (self.control / "self_repair_incidents.jsonl").read_text().splitlines()]
        self.assertEqual([e["event"] for e in events], ["seen", "action", "escalated_opus", "resolved"])
        self.assertEqual(len({e["incident_id"] for e in events}), 1)
        self.assertEqual(events[1]["kind"], "kickstart")

    def test_ledger_failure_and_crash_replay_keep_identity(self):
        fake = FakeSystem(self.tmp, {})
        repair = self.make(fake)
        with mock.patch.object(repair, "_append_ledger", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                repair._ledger_event("job", "seen")
        self.assertNotIn("job", repair.state.get("incident_ledger", {}))
        repair = self.make(fake, now=NOW + 3600)
        repair._ledger_event("job", "seen")
        # Crash after append, before incident state is persisted.
        again = self.make(fake, now=NOW + 7200)
        again._ledger_event("job", "seen")
        events = [json.loads(x) for x in (self.control / "self_repair_incidents.jsonl").read_text().splitlines()]
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["event_id"], events[1]["event_id"])

    def test_failed_action_and_resolution_replay_in_weekly_report(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "shared_wong_choi"))
        from self_repair_weekly import weekly_self_repair
        from zoneinfo import ZoneInfo

        fake = FakeSystem(self.tmp, {})
        repair = self.make(fake)
        repair._ledger_event("job", "seen")
        with mock.patch.object(repair, "_write_ledger_record", side_effect=OSError("disk full")):
            repair._act("kickstart", "job", "test", lambda: (0, ""))
        queued = json.loads(repair.state_path.read_text())["incident_ledger_pending"][0]
        self.assertEqual(queued["event"], "action")
        repair = self.make(fake, now=NOW + 60)
        steps = ("check_release_activity", "check_jobs", "check_shadow", "check_holders",
                 "check_disk", "check_verifications", "check_stale_worktrees", "notify")
        with mock.patch.multiple(repair, **{name: mock.DEFAULT for name in steps}):
            repair.run()
        self.assertEqual(repair.state["incident_ledger_pending"], [])
        repair.now = NOW + 120
        with mock.patch.object(repair, "_write_ledger_record", side_effect=OSError("disk full")):
            repair._resolve_alert("job")
        pending = json.loads(repair.state_path.read_text())["incident_ledger_pending"]
        self.assertEqual(pending[0]["event"], "resolved")
        # Simulate an append that reached disk before a crash prevented dequeue.
        with (self.control / "self_repair_incidents.jsonl").open("a") as fh:
            fh.write(json.dumps(pending[0]) + "\n")
        repair = self.make(fake, now=NOW + 180)
        with mock.patch.multiple(repair, **{name: mock.DEFAULT for name in steps}):
            repair.run()
        records = [json.loads(line) for line in (self.control / "self_repair_incidents.jsonl").read_text().splitlines()]
        self.assertEqual([r for r in records if r["event"] == "action"], [queued])
        self.assertEqual([r["event_id"] for r in records if r["event"] == "resolved"],
                         [pending[0]["event_id"]] * 2)
        today = datetime.fromtimestamp(NOW, ZoneInfo("Australia/Sydney")).date().isoformat()
        report = weekly_self_repair(self.control, today)
        self.assertEqual((report["attempted"], report["verified_fixed"], report["still_open"], report["success_rate"]),
                         (1, 1, 0, 1.0))
        self.assertEqual(len(fake.calls), 0)
        self.assertEqual(fake.telegrams, [])

    def test_ledger_queue_limit_discards_oldest(self):
        repair = self.make(FakeSystem(self.tmp, {}))
        repair.state["incident_ledger_pending"] = [{"label": "old", "event": "seen"}] * 500
        with mock.patch.object(repair, "_write_ledger_record", side_effect=OSError("disk full")):
            repair._append_ledger("id", "new", "action", "kickstart")
        pending = json.loads(repair.state_path.read_text())["incident_ledger_pending"]
        self.assertEqual(len(pending), 500)
        self.assertEqual(pending[-1]["label"], "new")
        self.assertTrue(any("超過 500" in note for note in repair.report.notes))

    def test_reservation_precedes_action_event_on_crash(self):
        repair = self.make(FakeSystem(self.tmp, {}))
        with mock.patch.object(repair, "_reserve", side_effect=OSError("crash")):
            with self.assertRaises(OSError):
                repair._act("kickstart", "job", "test", lambda: (0, ""))
        self.assertFalse((self.control / "self_repair_incidents.jsonl").exists())
        called = []
        with mock.patch.object(repair, "_append_ledger", side_effect=OSError("disk full")):
            repair._act("kickstart", "job", "test", lambda: (called.append(True) or (0, "")))
            repair.report.unknown.append({"label": "job", "bucket": "opus", "reason": "failure"})
            repair.notify()
        self.assertEqual(called, [True])
        self.assertEqual(self.make(FakeSystem(self.tmp, {}))._used("kickstart", "job"), 1)
        self.assertTrue(any("warning" in note for note in repair.report.notes))

    def test_disk_incident_recovery_and_legacy_incidents(self):
        fake = FakeSystem(self.tmp, {}, free=5)
        repair = self.make(fake)
        repair.check_disk()
        repair._ledger_event("compress", "action", "cleaner")
        repair._ledger_event("offload", "action", "cleaner")
        repair._save_state()
        fake.free = 50
        self.make(fake, now=NOW + 60).check_disk()
        events = [json.loads(x) for x in (self.control / "self_repair_incidents.jsonl").read_text().splitlines()]
        self.assertEqual({e["label"] for e in events if e["event"] == "resolved"}, {"disk", "compress", "offload"})
        self.assertEqual({e["label"] for e in events if e["event"] == "action" and e["label"] == "disk"}, {"disk"})

    def test_backfill_seen_uses_first_seen(self):
        repair = self.make(FakeSystem(self.tmp, {}))
        repair.state["incident_first_seen"]["old"] = "2026-12-01T10:00:00+11:00"
        repair._ledger_event("old", "seen")
        event = json.loads((self.control / "self_repair_incidents.jsonl").read_text().splitlines()[0])
        self.assertEqual(sr._parse_iso_ts(event["ts"]), sr._parse_iso_ts("2026-12-01T10:00:00+11:00"))

    def test_ledger_dry_run_writes_nothing(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.stale(SLOT)
        self.make(fake, dry_run=True).run()
        self.assertFalse((self.control / "self_repair_incidents.jsonl").exists())

    def test_calendar_slot_job_is_diagnosed_not_kickstarted(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.stale(SLOT)
        report = self.make(fake).run()
        self.assertFalse(self.kinds(fake, "kickstart"))
        bundle = Path(report.unknown[0]["bundle"])
        self.assertEqual(json.loads(bundle.read_text())["label"], SLOT)
        self.assertIn("診斷包", fake.telegrams[0])   # 2026-11-26：手動指引改做「叫 Claude Code 讀診斷包」

    def test_running_job_or_busy_production_lock_waits(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded(running=True), TICK: loaded()},
                          busy={self.tmp / "prod.lock"})
        self.stale("au-wong-choi.bot")
        self.stale(TICK)
        report = self.make(fake).run()
        self.assertFalse(self.kinds(fake, "kickstart"))
        self.assertEqual(len(report.skipped), 2)
        self.assertEqual(report.unknown, [])

    def test_stale_running_manifest_escalates_only_with_current_evidence(self):
        label = "au-wong-choi.bot"
        fake = FakeSystem(self.tmp, {label: loaded(running=True)})
        self.stale(label)
        self.fresh[label].update(raw_state="running", current_run_evidence=True)
        report = self.make(fake, dry_run=True).run()
        self.assertTrue(any("可能卡死" in row["reason"] for row in report.unknown))
        self.fresh[label]["current_run_evidence"] = False
        report = self.make(fake, dry_run=True).run()
        self.assertFalse(report.unknown)
        self.assertTrue(any("等佢完" in row["reason"] for row in report.skipped))

    def test_manual_control_plane_lock_avoids_launchd_false_alarm(self):
        import hashlib
        label = "au-wong-choi.evening"
        key = "wc:au:run:2026-12-14:evening:22%3A00"
        lock = self.control / "locks" / (hashlib.sha256(key.encode()).hexdigest() + ".lock")
        fake = FakeSystem(self.tmp, {label: loaded()}, busy={lock})
        path = str(self.tmp / "attempt-2.json")
        fake.jsons[path] = {"state": "running", "started_at": sr._iso(NOW - 600),
                            "idempotency_key": key}
        self.fresh[label] = {"fresh": True, "state": "running", "manifest_path": path,
                             "current_run_evidence": True}
        with mock.patch.object(sr.self_repair_triage, "boot_time", return_value=NOW - 1000):
            report = self.make(fake, dry_run=True).run()
        self.assertEqual(report.unknown, [])
        self.assertTrue(any("identity_lock_in_use" in x["reason"] for x in report.skipped))

    def test_unfinished_preboot_run_is_diagnosed_not_marked_success(self):
        label = "au-wong-choi.evening"
        fake = FakeSystem(self.tmp, {label: loaded()})
        path = str(self.tmp / "attempt-2.json")
        fake.jsons[path] = {"state": "running", "started_at": sr._iso(NOW - 600), "pid": 42}
        self.fresh[label] = {"fresh": True, "state": "running", "manifest_path": path,
                             "current_run_evidence": True}
        with mock.patch.object(sr.self_repair_triage, "boot_time", return_value=NOW - 300):
            report = self.make(fake, dry_run=True).run()
        self.assertIn("interrupted_by_reboot", report.unknown[0]["reason"])
        self.assertFalse(self.kinds(fake, "kickstart"))

    def test_fresh_but_failed_run_is_unknown_and_alerts_once_a_day(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.evening": loaded()})
        self.fresh["au-wong-choi.evening"] = {"fresh": True, "state": "partial"}
        report = self.make(fake).run()
        self.assertEqual(report.unknown[0]["label"], "au-wong-choi.evening")
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(len(fake.telegrams), 1)

    # ── 3. 鎖、上限、state ──
    def test_quota_is_on_disk_before_the_action_runs(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded()})
        self.stale("au-wong-choi.bot")
        seen = {}

        def check(call):
            state = json.loads((self.control / "self_repair_state.json").read_text())
            seen["count"] = state["actions"][sr.datetime.fromtimestamp(NOW).date().isoformat()]
        fake.on_act = check
        self.make(fake).run()
        self.assertEqual(seen["count"], {"kickstart:au-wong-choi.bot": 1})

    def test_crash_mid_action_does_not_repeat_it(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded()})
        self.stale("au-wong-choi.bot")

        def boom(call):
            raise SystemExit("killed")
        fake.on_act = boom
        with self.assertRaises(SystemExit):
            self.make(fake).run()
        fake.on_act = None
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(len(self.kinds(fake, "kickstart")), 1)

    def test_corrupt_state_refuses_to_act_and_keeps_the_file(self):
        bad = self.control / "self_repair_state.json"
        bad.write_text("{not json")
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded()}, free=5.0)
        self.stale("au-wong-choi.bot")
        report = self.make(fake).run()
        self.assertFalse(self.kinds(fake, "kickstart") + self.kinds(fake, "cleaner"))
        self.assertEqual(bad.read_text(), "{not json")
        self.assertIn("self_repair.state", [u["label"] for u in report.unknown])
        self.assertEqual(len(fake.telegrams), 1)

    def test_second_instance_exits_while_first_holds_the_lock(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded()})
        self.stale("au-wong-choi.bot")
        with (self.control / "self_repair.lock").open("a") as held:
            fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            report = self.make(fake).run()
        self.assertFalse(self.kinds(fake, "kickstart"))
        self.assertIn("另一個 self_repair 跑緊，今輪唔做", report.notes)

    def test_dead_holder_record_is_only_diagnosed_never_deleted(self):
        rec = self.tmp / "a.json"
        rec.write_text(json.dumps({"pid": 111}))
        fake = FakeSystem(self.tmp, {})
        report = self.make(fake, holders=[(rec, self.tmp / "a.lock")]).run()
        self.assertTrue(rec.exists())
        reason = next(u["reason"] for u in report.unknown if u["label"] == "holder:a.json")
        self.assertIn(f"rm -- '{rec}'", reason)

    # ── 4. 磁碟 ──
    def test_low_disk_runs_safe_cleaners_and_skips_offload_without_disk(self):
        fake = FakeSystem(self.tmp, {}, free=6.0, mounted=False)
        self.make(fake).run()
        self.assertEqual(self.kinds(fake, "cleaner"), [("cleaner", "compress_data_root.py")])
        self.control = self.tmp / "control2"
        self.control.mkdir()
        fake2 = FakeSystem(self.tmp, {}, free=6.0, mounted=True)
        self.make(fake2).run()
        self.assertEqual([c[1] for c in self.kinds(fake2, "cleaner")],
                         ["compress_data_root.py", "offload_prediction_snapshots.py"])

    # ── dry-run ──
    def test_dry_run_changes_nothing_and_writes_dryrun_latest(self):
        fake = FakeSystem(self.tmp, {TICK: MISSING, "au-wong-choi.bot": loaded()})
        self.stale("au-wong-choi.bot")
        report = self.make(fake, dry_run=True).run()
        self.assertFalse([c for c in fake.calls if c[0] in {"bootstrap", "kickstart", "run"}])
        self.assertEqual({a["kind"] for a in report.actions}, {"bootstrap", "kickstart"})
        self.assertFalse((self.control / "self_repair_state.json").exists())
        self.assertTrue((self.control / "self_repair" / "latest-dryrun.json").exists())
        self.assertFalse((self.control / "self_repair" / "latest.json").exists())
        self.assertEqual(fake.telegrams, [])

    # ── LLM ──
    def test_llm_is_opt_in_read_only_and_once_per_day(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.stale(SLOT)
        self.make(fake).run()
        self.assertFalse(self.kinds(fake, "llm"))
        self.control = self.tmp / "control3"
        self.control.mkdir()
        self.make(fake, allow_llm=True).run()
        self.make(fake, allow_llm=True, now=NOW + 1800).run()
        llm = self.kinds(fake, "llm")
        self.assertEqual(len(llm), 1)
        cmd = list(llm[0][1])
        # 第二層（2026-11-26）：交 self_repair_triage.py（Hydrogen 唯讀診斷 → Python 核證據 → 分流 Opus）
        self.assertTrue(cmd[1].endswith("self_repair_triage.py"))
        self.assertIn("--bundle", cmd)
        self.assertIn("self-repair-", cmd[cmd.index("--worktree") + 1])
        worktree_cmds = [c[1] for c in fake.calls if c[0] == "run" and "worktree" in c[1]]
        self.assertIn("--detach", worktree_cmds[0])

    # ── 其他 ──
    def test_parse_launchctl_print_uses_top_level_state(self):
        text = "gui/501/x = {\n\tstate = not running\n\tlast exit code = 75: EX_TEMPFAIL\n" \
               "\tendpoints = {\n\t\tstate = active\n\t}\n}"
        info = sr.parse_launchctl_print(text)
        self.assertEqual((info["state"], info["last_exit"], info["running"]), ("not running", 75, False))

    def test_plist_template_renders_dry_run_by_default_and_live_on_request(self):
        tpl = (Path(__file__).resolve().parents[2] / "skills/central_wong_choi/launchd"
               / "com.antigravity.central-wong-choi.self-repair.plist.template").read_text()
        for mode, extra in (("", []), ("<string>--live</string>", ["--live"])):
            body = tpl.replace("__SCRIPT_DIR__", "/s").replace("__PROJECT_ROOT__", "/p").replace("__MODE_ARGS__", mode)
            spec = plistlib.loads(body.encode())
            self.assertEqual(spec["ProgramArguments"], ["/bin/zsh", "/s/run_self_repair.sh", *extra])
            self.assertEqual(spec["StartInterval"], 1800)

    def test_pending_first_run_is_skipped_not_unknown(self):
        label = "central-wong-choi.astra-audit"
        fake = FakeSystem(self.tmp, {label: loaded()})
        self.fresh[label] = {"fresh": False, "age_hours": None, "max_age_hours": 172,
                             "pending_first_run": True, "state": None}
        report = self.make(fake).run()
        self.assertFalse(report.unknown)
        self.assertFalse(self.kinds(fake, "kickstart"))
        self.assertIn("新裝、未到第一次排程", [s["reason"] for s in report.skipped if s["label"] == label])
        self.assertFalse(list((self.control).rglob("*bundle*")))

    def test_skipped_locked_is_skipped_not_unknown(self):
        label = "nba-wong-choi.warmup"
        fake = FakeSystem(self.tmp, {label: loaded()})
        self.fresh[label] = {"fresh": True, "state": "blocked", "skipped_locked": True}
        report = self.make(fake).run()
        self.assertFalse(report.unknown)
        self.fresh[label] = {"fresh": True, "state": "blocked", "skipped_locked": False}
        self.assertEqual(self.make(fake).run().unknown[0]["label"], label)

    def test_freshness_registry_accepts_live_or_dryrun_latest(self):
        patterns = job_freshness.REGISTRY["central-wong-choi.self-repair"][0]
        self.assertEqual(sorted(Path(p).name for p in patterns), ["latest-dryrun.json", "latest.json"])

    def test_benign_failure_skips_incident_and_counts_in_summary(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.evening": loaded(), SLOT: loaded()})
        self.fresh["au-wong-choi.evening"] = {
            "fresh": True, "state": "partial", "benign": "odds_degraded_only",
            "run_at": sr._iso(NOW - 60),
        }
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        report = self.make(fake).run()
        self.assertEqual([u["label"] for u in report.unknown], [SLOT])
        self.assertEqual(len(fake.telegrams), 1)
        self.assertIn("今日：benign 1｜等驗證 0｜已驗證 0｜要 Opus 1｜自動動作 0", fake.telegrams[0])

    def test_pending_verification_enters_on_fix_commit_and_verifies_success(self):
        class GitFake(FakeSystem):
            def _run(self, cmd, timeout=30):
                self.calls.append(("run", tuple(cmd)))
                if "log" in cmd:
                    assert "self-repair" not in cmd       # 只 grep label
                    return 0, "abc1234deadbeef\n"
                return 0, ""

        fake = GitFake(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", "run_at": sr._iso(NOW - 60)}
        # 1. 首報事故
        r1 = self.make(fake, now=NOW).run()
        self.assertEqual(len(r1.unknown), 1)
        self.assertEqual(len(fake.telegrams), 1)
        # 2. 第二輪 git log 有 commit → 入 pending，唔再報
        r2 = self.make(fake, now=NOW + 1800).run()
        self.assertEqual(r2.unknown, [])
        self.assertEqual(len(fake.telegrams), 1)
        state = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual(state["pending_verification"][SLOT]["commit"], "abc1234deadbeef")
        # 3. 仲未有新 run（run_at <= since）→ 留喺 pending
        self.make(fake, now=NOW + 3600).run()
        self.assertEqual(len(fake.telegrams), 1)
        # 4. 新 run 成功 → 發「✅ <label> 修正已驗證」並移除 pending
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 4000)}
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), 2)
        self.assertIn(f"✅ {SLOT} 修正已驗證", fake.telegrams[1])
        self.assertIn("今日：benign 0｜等驗證 0｜已驗證 1｜要 Opus 1｜自動動作 0", fake.telegrams[1])
        state_after = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertNotIn(SLOT, state_after["pending_verification"])
        events = [json.loads(line) for line in (self.control / "self_repair_incidents.jsonl").read_text().splitlines()]
        self.assertEqual([e["event"] for e in events], ["seen", "escalated_opus", "verified_ok", "resolved"])
        self.assertEqual(len({e["incident_id"] for e in events}), 1)

    def test_pending_verification_failure_notifies_invalid_and_blocks_same_commit(self):
        class GitFake(FakeSystem):
            def _run(self, cmd, timeout=30):
                self.calls.append(("run", tuple(cmd)))
                if "log" in cmd:
                    return 0, "badfix123456\n"
                return 0, ""

        (self.control / "self_repair_state.json").write_text(json.dumps({
            "pending_verification": {SLOT: {"since": sr._iso(NOW), "commit": "badfix123456",
                                            "deployed_at": sr._iso(NOW)}},
        }))
        fake = GitFake(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 1000)}
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.assertIn(f"❌ {SLOT} 修正無效", fake.telegrams[0])
        events = [json.loads(line) for line in (self.control / "self_repair_incidents.jsonl").read_text().splitlines()]
        self.assertEqual([e["event"] for e in events], ["seen", "verify_failed", "escalated_opus"])
        self.assertEqual(len({e["incident_id"] for e in events}), 1)
        self.assertIn("今日：benign 0｜等驗證 0｜已驗證 0｜要 Opus 1｜自動動作 0", fake.telegrams[0])
        state = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertNotIn(SLOT, state["pending_verification"])
        # 同一個失敗咗嘅 commit 唔可以再入 pending
        self.make(fake, now=NOW + 3600).run()
        state2 = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertNotIn(SLOT, state2["pending_verification"])

    def test_daily_summary_line_includes_auto_actions_and_pending_counts(self):
        (self.control / "self_repair_state.json").write_text(json.dumps({
            "pending_verification": {TICK: {"since": sr._iso(NOW - 600), "commit": "fix1111"}},
        }))
        fake = FakeSystem(self.tmp, {"au-wong-choi.bot": loaded(), TICK: loaded(), SLOT: loaded()})
        self.stale("au-wong-choi.bot")
        self.fresh[TICK] = {"fresh": True, "state": "failed", "run_at": sr._iso(NOW - 1200)}
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, now=NOW).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.assertIn("今日：benign 0｜等驗證 1｜已驗證 0｜要 Opus 1｜自動動作 1", fake.telegrams[0])


class RepairNewBehaviorTests(unittest.TestCase):
    def test_recent_log_excludes_older_and_untimed_lines(self):
        manifest = {"text": json.dumps({"started_at": "2026-11-30T10:00:00+00:00"})}
        log = "2026-11-29T10:00:00+00:00 old\nold untimed\n2026-11-30T10:01:00+00:00 current"
        self.assertEqual(sr.recent_log(log, manifest), "2026-11-30T10:01:00+00:00 current")
        self.assertIn("省略", sr.recent_log(log, None))

    def test_llm_fingerprint_and_daily_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            fake = FakeSystem(path, {})
            repair = sr.SelfRepair(fake, control=path, now=NOW)
            for n in range(7):
                repair._launch_llm({"label": f"job{n}", "reason": "failed", "bundle": str(path / f"{n}.json")})
            self.assertEqual(len([c for c in fake.calls if c[0] == "llm"]), 6)
            repair._launch_llm({"label": "job0", "reason": "failed", "bundle": str(path / "0.json")})
            self.assertEqual(len([c for c in fake.calls if c[0] == "llm"]), 6)


def _info(state="not running", last_exit=0, running=False):
    return ("loaded", {"loaded": True, "state": state, "pid": 9 if running else None,
                       "last_exit": last_exit, "running": running})


class Round3Tests(unittest.TestCase):
    """Sol 2026-11-30 覆核 FIX 項（a）–（e）＋git fetch。"""
    setUp = SelfRepairTests.setUp
    tearDown = SelfRepairTests.tearDown
    freshness = SelfRepairTests.freshness
    make = SelfRepairTests.make
    stale = SelfRepairTests.stale
    kinds = SelfRepairTests.kinds

    def state(self):
        return json.loads((self.control / "self_repair_state.json").read_text())

    def seed_pending(self, label=SLOT, **over):
        pinfo = {"since": sr._iso(NOW), "commit": "fix1234567", "deployed_at": sr._iso(NOW)}
        pinfo.update(over)
        (self.control / "self_repair_state.json").write_text(json.dumps({"pending_verification": {label: pinfo}}))

    def test_colab_idle_cannot_resolve_or_verify(self):
        label = "central-wong-choi.colab-queue"
        fresh = {"fresh": True, "state": "ok", "current_run_evidence": True,
                 **span(NOW + 10), "work_started_at": None}
        fake = FakeSystem(self.tmp, {label: loaded()})
        repair = self.make(fake, now=NOW + 100)
        repair.state.setdefault("incident_ledger", {})[label] = {"first_seen": NOW}
        self.assertFalse(repair._success_after_alert(label, fresh, loaded()[1]))
        repair.freshness = self.freshness
        self.fresh[label] = fresh
        repair.check_jobs()
        self.assertIn(label, repair.state["incident_ledger"])
        ledger = self.control / "self_repair_incidents.jsonl"
        self.assertFalse(ledger.exists() and '"resolved"' in ledger.read_text())
        self.run_pending(fresh, now=NOW + 100, label=label, fake=fake)
        self.assertIn(label, self.state()["pending_verification"])
        fresh["work_started_at"] = sr._iso(NOW + 20)
        self.run_pending(fresh, now=NOW + 100, label=label, fake=fake)
        self.assertNotIn(label, self.state()["pending_verification"])

    # ── (a) recent_log ──
    def test_a_recent_log_uses_start_and_end_and_keeps_traceback_per_format(self):
        start, end = NOW, NOW + 120
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()           # noqa: E731
        local = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")     # noqa: E731
        comma = lambda t: local(t) + ",123"                                          # noqa: E731
        manifest = {"started_at": iso(start), "completed_at": iso(end)}
        log = "\n".join([
            f"{iso(start - 3600)} 舊 run",
            "Traceback (most recent call last):",
            "  File old.py",
            "OldError: 舊",
            f"{iso(start + 1)} 開始",                      # ISO + offset
            f"[{local(start + 5)}] naive local 括號",        # [YYYY-MM-DD HH:MM:SS]
            f"{comma(start + 10)} ERROR boom",             # python logging
            "Traceback (most recent call last):",
            "  File new.py, line 1",
            "KeyError: 'x'",
            f"{iso(end + 3600)} 下一個 run",
            "Traceback (most recent call last):",
            "NextRunError: 下一個",
        ])
        out = sr.recent_log(log, manifest)
        for want in ("開始", "naive local", "ERROR boom", "new.py", "KeyError"):
            self.assertIn(want, out)
        for bad in ("舊 run", "OldError", "下一個", "NextRunError"):
            self.assertNotIn(bad, out)
        # 完整 manifest 冇 completed_at（仲跑緊）→ 結束開放
        self.assertIn("下一個 run", sr.recent_log(log, {"started_at": iso(start)}))
        # 舊格式 text JSON 仍然認
        legacy = {"text": json.dumps({"started_at": iso(start), "completed_at": iso(end)})}
        self.assertIn("KeyError", sr.recent_log(log, legacy))

    def test_a_untimestamped_shared_log_is_excluded_even_when_mtime_inside_window(self):
        manifest = {"started_at": datetime.fromtimestamp(NOW, timezone.utc).isoformat(),
                    "completed_at": datetime.fromtimestamp(NOW + 60, timezone.utc).isoformat()}
        text = "Traceback (most recent call last):\nValueError: bad"
        # 冇時間戳 + 冇 run 開始位置 → 一律唔收（Sol round 3：一次新寫入唔可以帶埋舊尾段）
        for mtime in (NOW + 30, NOW - 7200, None):
            self.assertIn("無可核實", sr.recent_log(text, manifest, mtime))

    def test_a_lines_after_completed_at_are_excluded_without_grace(self):
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()  # noqa: E731
        manifest = {"started_at": iso(NOW), "completed_at": iso(NOW + 60)}
        log = f"{iso(NOW + 30)} in-run\n{iso(NOW + 61)} next-run output\n{iso(NOW + 90)} later"
        out = sr.recent_log(log, manifest)
        self.assertIn("in-run", out)
        self.assertNotIn("next-run", out)
        self.assertNotIn("later", out)

    def test_a_old_untimestamped_tail_not_dragged_in_by_new_timestamped_write(self):
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()  # noqa: E731
        manifest = {"started_at": iso(NOW), "completed_at": iso(NOW + 60)}
        log = "Traceback (old)\nKeyError: old\n" + f"{iso(NOW + 500)} later run"
        out = sr.recent_log(log, manifest)
        self.assertNotIn("KeyError", out)
        self.assertNotIn("later run", out)

    def test_a_pure_log_job_approx_window(self):
        approx = {"approx_end": NOW}
        stamped = f"{datetime.fromtimestamp(NOW - 100).strftime('%Y-%m-%d %H:%M:%S')} ok\n" \
                  f"{datetime.fromtimestamp(NOW - 9000).strftime('%Y-%m-%d %H:%M:%S')} 舊"
        self.assertEqual(sr.recent_log(stamped, approx).count("ok"), 1)
        self.assertNotIn("舊", sr.recent_log(stamped, approx))

    def test_a_bundle_uses_full_manifest_not_truncated_tail(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        err = self.tmp / "err.log"
        fake.plists[SLOT].write_bytes(plistlib.dumps({"Label": sr.PREFIX + SLOT, "StandardErrorPath": str(err)}))
        iso = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()  # noqa: E731
        mpath = str(self.tmp / "attempt-1.json")
        fake.outputs = (NOW, mpath)
        fake.jsons[mpath] = {"started_at": iso(NOW - 60), "completed_at": iso(NOW)}
        fake.tails[mpath] = '{"truncated": '            # 尾段解析唔到（舊做法會 fail）
        fake.tails[str(err)] = (f"{iso(NOW - 7200)} 舊\nOldError: x\n{iso(NOW - 30)} ERROR now\n"
                                "Traceback (most recent call last):\nZeroDivisionError: division by zero")
        self.fresh[SLOT] = {"fresh": True, "state": "failed", "run_at": sr._iso(NOW)}
        report = self.make(fake).run()
        bundle = json.loads(Path(report.unknown[0]["bundle"]).read_text())
        self.assertIn("ZeroDivisionError", bundle["stderr_tail"])
        self.assertNotIn("OldError", bundle["stderr_tail"])
        self.assertEqual(bundle["cause"]["error"], "ZeroDivisionError")
        self.assertEqual(bundle["cause"]["state"], "failed")
        self.assertIsNone(bundle["log_mtime"])                  # 冇 log 寫入時間就留空，唔亂填

    def test_a_bundle_records_log_write_time_as_fault_time(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        err, out = self.tmp / "err.log", self.tmp / "out.log"
        fake.plists[SLOT].write_bytes(plistlib.dumps({"Label": sr.PREFIX + SLOT, "StandardErrorPath": str(err),
                                                      "StandardOutPath": str(out)}))
        fake.outputs = (NOW - 300, str(self.tmp / "postgame.log"))     # 純 log job
        fake.mtimes[str(err)], fake.mtimes[str(out)] = NOW - 120, NOW - 60
        self.fresh[SLOT] = {"fresh": True, "state": "failed", "run_at": sr._iso(NOW)}
        bundle = json.loads(Path(self.make(fake).run().unknown[0]["bundle"]).read_text())
        self.assertEqual(bundle["log_mtime"], NOW - 60)
        self.assertEqual(bundle["manifest"]["approx_end"], NOW - 300)

    # ── (b) 指紋 ──
    def test_b_fingerprint_is_structured_and_resets_on_resolution(self):
        fake = FakeSystem(self.tmp, {})
        repair = sr.SelfRepair(fake, control=self.control, now=NOW)
        base = {"label": "j", "state": "failed", "exit": 1, "error": "KeyError"}
        item = lambda **c: {"label": "j", "reason": "同一句提示", "bundle": str(self.tmp / "b.json"),  # noqa: E731
                            "cause": {**base, **c}}
        llm = lambda: len(self.kinds(fake, "llm"))  # noqa: E731
        repair._launch_llm(item()); self.assertEqual(llm(), 1)
        repair._launch_llm(item()); self.assertEqual(llm(), 1)                    # 同因 → 去重
        for change in ({"error": "TimeoutError"}, {"exit": 75}, {"state": "partial"}):
            before = llm(); repair._launch_llm(item(**change)); self.assertEqual(llm(), before + 1, change)
        repair._launch_llm(item(state="partial")); self.assertEqual(llm(), 4)     # 已診斷過
        repair._resolve_llm("j")                                                  # 事故解決
        repair._launch_llm(item(state="partial")); self.assertEqual(llm(), 5)     # 復發 → 重新診斷

    def test_b_recovery_run_clears_fingerprint_via_check_jobs(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, allow_llm=True).run()
        self.make(fake, allow_llm=True, now=NOW + 1800).run()
        self.assertEqual(len(self.kinds(fake, "llm")), 1)
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 3000)}
        self.make(fake, allow_llm=True, now=NOW + 3600).run()
        self.assertFalse(self.state()["llm_by_label"])
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, allow_llm=True, now=NOW + 5400).run()
        self.assertEqual(len(self.kinds(fake, "llm")), 2)

    # ── (c1) 持續撞鎖升級 ──
    def test_c1_persistent_lock_contention_escalates_after_five_distinct_runs(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        reports = []
        for n in range(6):
            self.fresh[SLOT] = {"fresh": True, "state": "blocked", "skipped_locked": True,
                                "run_at": sr._iso(NOW + n * 1800)}
            reports.append(self.make(fake, now=NOW + n * 1800 + 60).run())
        self.assertTrue(all(not r.unknown for r in reports[:4]))
        self.assertEqual([u["label"] for u in reports[4].unknown], [SLOT])
        self.assertIn("連續 5 輪撞鎖", reports[4].unknown[0]["reason"])
        # 同一個 run 重覆睇唔會多數
        fake2 = FakeSystem(self.tmp, {"au-wong-choi.evening": loaded()})
        self.fresh["au-wong-choi.evening"] = {"fresh": True, "state": "blocked", "skipped_locked": True, "run_at": "x"}
        for n in range(8):
            r = self.make(fake2, now=NOW + 99_999 + n).run()
        self.assertFalse(r.unknown)
        # 中間有正常 run 就歸零
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded"}
        self.make(fake, now=NOW + 20_000).run()
        self.assertNotIn(SLOT, self.state()["lock_streak"])

    # ── (d) pending 驗證 ──
    def run_pending(self, fresh, loaded_info=None, now=NOW + 3600, label=SLOT, fake=None):
        self.seed_pending(label)
        fake = fake or FakeSystem(self.tmp, {label: loaded_info or loaded()})
        self.fresh[label] = fresh
        self.make(fake, now=now).run()
        return fake

    def test_d_not_complete_states_never_verify(self):
        for state in ("ready", "running", "dormant"):
            fake = self.run_pending({"fresh": True, "state": state, **span(NOW + 1800)})
            self.assertFalse(fake.telegrams, state)
            self.assertIn(SLOT, self.state()["pending_verification"], state)

    def test_d_running_process_or_bad_last_exit_never_verifies(self):
        ok = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
        fake = self.run_pending(ok, _info(running=True, state="running"))
        self.assertFalse(fake.telegrams)
        fake = self.run_pending(ok, _info(last_exit=1))
        self.assertFalse(fake.telegrams)
        self.assertIn(SLOT, self.state()["pending_verification"])
        fake = self.run_pending(ok, _info(last_exit=0))
        self.assertIn("修正已驗證", fake.telegrams[0])

    def test_d_run_started_before_deployment_does_not_count(self):
        fake = self.run_pending({"fresh": True, "state": "succeeded", **span(NOW - 100, NOW + 100)})
        self.assertFalse(fake.telegrams)
        fake = self.run_pending({"fresh": True, "state": "succeeded", **span(NOW + 100, NOW + 160)})
        self.assertIn("修正已驗證", fake.telegrams[0])

    def test_d_undeployed_commit_waits_then_deadline_resumes_alerting(self):
        class Undeployed(FakeSystem):
            def commit_deployed(self, sha):
                return False
        fake = Undeployed(self.tmp, {SLOT: loaded()})
        (self.control / "self_repair_state.json").write_text(json.dumps({
            "pending_verification": {SLOT: {"since": sr._iso(NOW), "commit": "fix1234567"}}}))
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", "run_at": sr._iso(NOW + 900)}
        self.make(fake, now=NOW + 1800).run()
        self.assertFalse(fake.telegrams)
        self.assertNotIn("deployed_at", self.state()["pending_verification"][SLOT])
        # 逾 2× max_age（morning = 28 鐘 → 56 鐘）
        self.fresh[SLOT] = {"fresh": True, "state": "failed", "run_at": sr._iso(NOW + 57 * 3600)}
        r = self.make(fake, now=NOW + 57 * 3600).run()
        st = self.state()
        self.assertNotIn(SLOT, st["pending_verification"])
        self.assertIn("fix1234567", st["rejected_commits"][SLOT])
        self.assertTrue(any("驗證逾時" in t for t in fake.telegrams))
        # 同一輪之後（下一輪）失敗事故重新告警
        self.make(fake, now=NOW + 57 * 3600 + 1800).run()
        self.assertTrue(any("排程自動維修" in t and SLOT in t for t in fake.telegrams))

    def test_d_unloaded_or_unregistered_job_drops_pending_and_alerts(self):
        fake = FakeSystem(self.tmp, {TICK: MISSING})
        self.seed_pending(TICK)
        self.make(fake).run()
        self.assertNotIn(TICK, self.state()["pending_verification"])
        self.assertTrue(any("驗證取消" in t and "冇 load" in t for t in fake.telegrams))
        # 未登記輸出
        unreg = "hkjc-wong-choi.live"
        self.assertNotIn(unreg, job_freshness.REGISTRY)
        fake = FakeSystem(self.tmp, {unreg: loaded()})
        self.seed_pending(unreg)
        self.make(fake).run()
        self.assertNotIn(unreg, self.state()["pending_verification"])
        self.assertTrue(any("未登記" in t for t in fake.telegrams))

    def test_d_failed_verification_message_stays_for_retry(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.seed_pending()
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        st = self.state()
        self.assertNotIn(SLOT, st["pending_verification"])
        self.assertEqual([e["kind"] for e in st["verification_outbox"]], ["ok"])
        fake.telegram_result = {"ok": True, "status": "sent"}
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(self.state()["verification_outbox"], [])
        self.assertEqual(sum("修正已驗證" in t for t in fake.telegrams), 2)   # 失敗一次 + 重試成功一次


    # ── Sol round 3 (b)(c1)(d)(e) ──
    def test_b_resolving_label_clears_every_fingerprint_of_that_label(self):
        """同一 label 先 A 後 B 兩種故障；恢復後 A 復發都要重新診斷。"""
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, allow_llm=True).run()                         # 故障 A
        self.fresh[SLOT] = {"fresh": True, "state": "blocked", "skipped_locked": False}
        self.make(fake, allow_llm=True, now=NOW + 1800).run()         # 故障 B（不同 state）
        self.assertEqual(len(self.kinds(fake, "llm")), 2)
        self.assertEqual(len(self.state()["llm_by_label"][SLOT]), 2)
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 3000)}
        self.make(fake, allow_llm=True, now=NOW + 3600).run()         # 恢復
        self.assertFalse(self.state()["llm_by_label"])
        self.assertFalse(self.state()["llm_fingerprints"])
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, allow_llm=True, now=NOW + 5400).run()         # A 復發
        self.assertEqual(len(self.kinds(fake, "llm")), 3)

    def test_c1_shared_streak_escalates_on_first_sight_of_five_blocked_manifests(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "blocked", "skipped_locked": True,
                            "lock_streak": 5, "run_at": sr._iso(NOW)}
        r = self.make(fake).run()
        self.assertEqual([u["label"] for u in r.unknown], [SLOT])
        self.assertIn("連續 5 輪", r.unknown[0]["reason"])

    def test_d_log_mtime_only_or_missing_completion_never_verifies(self):
        for fresh in ({"fresh": True, "state": "succeeded", "run_at": sr._iso(NOW + 1800)},
                      {"fresh": True, "state": "succeeded", "started_at": sr._iso(NOW + 1800)},
                      {"fresh": True, "state": "succeeded", "completed_at": sr._iso(NOW + 1900)}):
            fake = self.run_pending(fresh)
            self.assertFalse(fake.telegrams, fresh)
            self.assertIn(SLOT, self.state()["pending_verification"])

    def test_d_unknown_exit_or_superseded_blocked_never_verifies(self):
        ok = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
        fake = self.run_pending(ok, _info(last_exit=None))
        self.assertFalse(fake.telegrams)
        sup = {"fresh": True, "state": "blocked", "benign": "superseded_blocked", **span(NOW + 1800)}
        fake = self.run_pending(sup, _info(last_exit=0))
        self.assertFalse(fake.telegrams)
        self.assertIn(SLOT, self.state()["pending_verification"])
        sup = {"fresh": True, "state": "blocked", "benign": "superseded_blocked", **span(NOW + 1800)}
        fake = self.run_pending(sup, _info(last_exit=1))
        self.assertFalse(fake.telegrams)

    def test_d_judged_by_completed_at_not_check_time(self):
        late_check = NOW + 57 * 3600                                   # 逾 56 鐘限期先巡到
        ok = {"fresh": True, "state": "succeeded", **span(NOW + 3600)}  # 但 run 喺限期前完成
        fake = self.run_pending(ok, now=late_check)
        self.assertTrue(any("修正已驗證" in t for t in fake.telegrams))
        self.assertFalse(any("逾時" in t for t in fake.telegrams))
        late_run = {"fresh": True, "state": "succeeded", **span(NOW + 56.5 * 3600, NOW + 56.6 * 3600)}
        fake = self.run_pending(late_run, now=late_check)
        self.assertTrue(any("逾時" in t for t in fake.telegrams))
        self.assertFalse(any("修正已驗證" in t for t in fake.telegrams))

    def test_d_disabled_or_zero_part_send_stays_in_outbox(self):
        for result in ({"ok": True, "status": "disabled", "sent_parts": 0},
                       {"ok": True, "status": "sent", "sent_parts": 0}):
            fake = FakeSystem(self.tmp, {SLOT: loaded()})
            fake.telegram_result = result
            self.seed_pending()
            self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
            self.make(fake, now=NOW + 3600).run()
            self.assertEqual([e["kind"] for e in self.state()["verification_outbox"]], ["ok"], result)

    def test_e_failed_alert_send_is_not_recorded_and_retries(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        fake.telegram_result = {"ok": False, "status": "request_failed", "sent_parts": 0}
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake).run()
        st = self.state()
        self.assertNotIn(SLOT, st["notified"].get(self.today_of(NOW), []))
        self.assertNotEqual(st.get("summary_sent"), self.today_of(NOW))
        fake.telegram_result = {"ok": True, "status": "sent", "sent_parts": 1}
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(len(fake.telegrams), 2)                       # 重試
        st = self.state()
        self.assertIn(SLOT, st["notified"][self.today_of(NOW)])
        self.assertEqual(st.get("summary_sent"), self.today_of(NOW))   # 已送達嘅告警帶摘要 = 當日摘要
        self.assertIn("今日：", fake.telegrams[-1])

    def test_alert_dedup_weekly_change_recovery_and_corruption(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake).run()
        self.make(fake, now=NOW + 86400).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.make(fake, now=NOW + 7 * 86400).run()
        self.assertIn("已知未修 7 日", fake.telegrams[-1])
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 7 * 86400)}
        self.make(fake, now=NOW + 7 * 86400 + 60).run()
        self.assertIn("已恢復", fake.telegrams[-1])
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, now=NOW + 7 * 86400 + 120).run()
        self.assertIn("唔識自己修", fake.telegrams[-1])
        (self.control / "self_repair" / "alert_state.json").write_text("broken")
        before = len(fake.telegrams)
        self.make(fake, now=NOW + 7 * 86400 + 180).run()
        self.assertEqual(len(fake.telegrams), before + 1)

    def test_alert_new_error_class_and_increased_severity(self):
        fake = FakeSystem(self.tmp, {})
        def send(now, state, error):
            repair = self.make(fake, now=now)
            repair.report.unknown.append({"label": SLOT, "reason": "failure", "cause":
                                          {"state": state, "error": error, "message": "failure"}})
            repair.notify()
        send(NOW, "partial", "ValueError")
        send(NOW + 10, "failed", "ValueError")
        send(NOW + 20, "failed", "TypeError")
        self.assertEqual(len(fake.telegrams), 3)

    def test_r2_lock_streak_changes_do_not_repeat_and_success_recovers(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        for i in (5, 6):
            self.fresh[SLOT] = {"fresh": True, "state": "blocked", "skipped_locked": True,
                                "lock_streak": i, **span(NOW + (i - 5) * 60)}
            self.make(fake, now=NOW + (i - 5) * 60 + 60).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 180)}
        self.make(fake, now=NOW + 300).run()
        self.assertIn("已恢復", fake.telegrams[-1])
        self.assertFalse(json.loads((self.control / "self_repair/alert_state.json").read_text()))

    def test_r2_benign_running_and_old_success_do_not_resolve(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake).run()
        for fresh in ({"fresh": True, "state": "blocked", "benign": "superseded_blocked", **span(NOW + 60)},
                      {"fresh": True, "state": "running", **span(NOW + 120)},
                      {"fresh": True, "state": "succeeded", **span(NOW - 200)}):
            self.fresh[SLOT] = fresh
            self.make(fake, now=NOW + 300).run()
        self.assertFalse(any("已恢復" in t for t in fake.telegrams))

    def test_r2_exit_and_failed_step_change_alert(self):
        fake = FakeSystem(self.tmp, {})
        for exit_code, step in ((1, "extract"), (2, "extract"), (2, "publish")):
            repair = self.make(fake, now=NOW + len(fake.telegrams) * 10)
            repair.report.unknown.append({"label": SLOT, "reason": "failed", "cause":
                {"state": "failed", "error": "none", "message": "failed", "exit": exit_code, "failed_step": step}})
            repair.notify()
        self.assertEqual(len(fake.telegrams), 3)

    def test_r2_load_alert_inside_lock_and_isolate_bad_entries(self):
        fake = FakeSystem(self.tmp, {})
        repair = self.make(fake)
        path = self.control / "self_repair/alert_state.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"bad": {"fingerprint": "x", "last_sent": float("nan"), "first_seen": NOW, "severity": 1},
                                    "good": {"fingerprint": "x", "last_sent": NOW, "first_seen": NOW, "severity": 1}}))
        repair.run()
        self.assertEqual(set(repair.alert_state), {"good"})

    def test_r3_dynamic_error_details_are_stable(self):
        a = {"label": SLOT, "reason": "failed", "cause": {"error": "ValueError", "message": "2026-12-10T12:30:00 pid=123 /tmp/tmpab12cd34 failed", "exit": 1, "failed_step": "extract"}}
        b = {"label": SLOT, "reason": "failed", "cause": {"error": "ValueError", "message": "2026-12-11T13:31:00 pid=456 /tmp/tmpzz98yy76 failed", "exit": 1, "failed_step": "extract"}}
        self.assertEqual(sr.SelfRepair._alert_details(a)[1], sr.SelfRepair._alert_details(b)[1])

    def test_r3_outbox_retry_does_not_swallow_new_failure(self):
        fake = FakeSystem(self.tmp, {})
        repair = self.make(fake)
        old = {"label": SLOT, "reason": "old", "cause": {"error": "OldError", "message": "old"}}
        new = {"label": SLOT, "reason": "new", "cause": {"error": "NewError", "message": "new"}}
        repair.report.unknown = [old]
        repair._queue_event("fail", SLOT, "abc")
        repair.report.unknown = [new]
        repair.notify()
        self.assertEqual(len(fake.telegrams), 2)
        self.assertEqual(repair.alert_state[SLOT]["fingerprint"], repair._alert_details(new)[1])

    def test_r3_old_success_does_not_clear_current_failure(self):
        fake = FakeSystem(self.tmp, {})
        repair = self.make(fake)
        repair._alerts_loaded = True
        repair._queue_event("ok", SLOT, "abc")
        item = {"label": SLOT, "reason": "new", "cause": {"error": "NewError", "message": "new"}}
        key, fp, severity = repair._alert_details(item)
        repair.alert_state[key] = {"fingerprint": fp, "severity": severity, "first_seen": NOW, "last_seen": NOW, "last_sent": NOW}
        repair.report.unknown = [item]
        repair.notify()
        self.assertIn(key, repair.alert_state)

    def test_r3_signal_and_benign_partial_do_not_verify(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        repair = self.make(fake)
        self.assertFalse(repair._success_after_alert(SLOT, {"fresh": True, "state": "succeeded", **span(NOW)}, {"last_exit": 0, "last_signal": "SIGTERM"}))
        self.seed_pending()
        self.fresh[SLOT] = {"fresh": True, "state": "partial", "benign": "odds_degraded_only", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        self.assertIn(SLOT, self.state()["pending_verification"])

    def test_r3_huge_integer_bad_state_is_isolated(self):
        path = self.control / "self_repair/alert_state.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"bad": {"fingerprint": "x", "last_sent": 10**400, "first_seen": NOW, "severity": 1}, "good": {"fingerprint": "x", "last_sent": NOW, "first_seen": NOW, "severity": 1}}))
        repair = self.make(FakeSystem(self.tmp, {}))
        repair.run()
        self.assertEqual(set(repair.alert_state), {"good"})

    def test_r2_verification_failure_does_not_send_duplicate_alert(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.seed_pending()
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.assertIn("修正無效", fake.telegrams[0])

    def test_r2_verification_failure_is_not_repeated_on_next_run(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.seed_pending()
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), 1)

    def test_r2_run_reloads_primary_state_after_construction(self):
        fake = FakeSystem(self.tmp, {})
        repair = self.make(fake)
        (self.control / "self_repair_state.json").write_text(json.dumps({"notified": {}, "marker": "new"}))
        repair.run()
        self.assertEqual(self.state()["marker"], "new")

    def test_r2_success_older_than_latest_failure_cannot_resolve(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 180)}
        self.make(fake, now=NOW + 300).run()
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 60)}
        self.make(fake, now=NOW + 400).run()
        self.assertFalse(any("已恢復" in t for t in fake.telegrams))

    def test_r2_repaired_state_before_lock_clears_stale_corruption(self):
        fake = FakeSystem(self.tmp, {})
        path = self.control / "self_repair_state.json"
        path.write_text("broken")
        repair = self.make(fake)
        path.write_text("{}")
        repair.run()
        self.assertTrue(repair.state_ok)
        self.assertIsNone(repair.frozen_reason)
        self.assertFalse(any(u["label"] == "self_repair.state" for u in repair.report.unknown))

    def today_of(self, ts):
        return datetime.fromtimestamp(ts).date().isoformat()

    # ── git fetch ──
    def test_git_fetch_failure_rejects_stale_candidate_and_retries_next_round(self):
        class FetchFails(FakeSystem):
            fail = True

            def _run(self, cmd, timeout=30):
                self.calls.append(("run", tuple(cmd)))
                if "fetch" in cmd:
                    return (124, "TimeoutExpired") if self.fail else (0, "")
                if "log" in cmd:
                    return 0, "abc1234deadbeef\n"
                return 0, ""
        fake = FetchFails(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", "run_at": sr._iso(NOW - 60)}
        self.make(fake, now=NOW).run()
        r2 = self.make(fake, now=NOW + 1800).run()
        self.assertNotIn(SLOT, self.state()["pending_verification"])
        self.assertTrue(any("git fetch 失敗" in n for n in r2.notes))
        self.assertFalse(any(c[1][3:5] == ("log", "origin/main") or "log" in c[1] for c in fake.calls if c[0] == "run"))
        self.assertIn("reason", self.state()["last_fetch_failure"])
        FetchFails.fail = False
        self.make(fake, now=NOW + 3600).run()
        self.assertEqual(self.state()["pending_verification"][SLOT]["commit"], "abc1234deadbeef")
        self.assertNotIn("last_fetch_failure", self.state())

    def test_llm_worktree_not_created_when_fetch_fails(self):
        class FetchFails(FakeSystem):
            def _run(self, cmd, timeout=30):
                self.calls.append(("run", tuple(cmd)))
                return (1, "boom") if "fetch" in cmd else (0, "")
        fake = FetchFails(self.tmp, {})
        repair = sr.SelfRepair(fake, control=self.control, now=NOW)
        repair._launch_llm({"label": "j", "reason": "x", "bundle": str(self.tmp / "b.json")})
        self.assertFalse(self.kinds(fake, "llm"))
        self.assertFalse([c for c in fake.calls if c[0] == "run" and "worktree" in c[1]])
        self.assertEqual(repair._used("llm", "all"), 0)

    # ── (e) 每日摘要 ──
    def test_e_summary_line_in_plain_report_and_json(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.evening": loaded()})
        self.fresh["au-wong-choi.evening"] = {"fresh": True, "state": "partial", "benign": "odds_degraded_only",
                                              "run_at": sr._iso(NOW - 60)}
        report = self.make(fake, dry_run=True).run()
        text = sr.render(report)
        self.assertIn("今日：benign 1｜等驗證 0｜已驗證 0｜要 Opus 0｜自動動作 0", text)
        self.assertEqual(report.as_dict()["summary_line"], report.summary_line)

    def test_e_benign_only_day_sends_one_daily_summary(self):
        fake = FakeSystem(self.tmp, {"au-wong-choi.evening": loaded()})
        self.fresh["au-wong-choi.evening"] = {"fresh": True, "state": "partial", "benign": "odds_degraded_only",
                                              "run_at": sr._iso(NOW - 60)}
        self.make(fake, now=NOW).run()                                   # summary_hour=24 → 未到時間
        self.assertFalse(fake.telegrams)
        self.make(fake, now=NOW + 60, summary_hour=0).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.assertIn("每日摘要", fake.telegrams[0])
        self.assertIn("benign 1", fake.telegrams[0])
        self.make(fake, now=NOW + 1800, summary_hour=0).run()            # 同日第二次 → 唔再發
        self.assertEqual(len(fake.telegrams), 1)
        self.make(fake, now=NOW + 86400 + 60, summary_hour=0).run()      # 翌日有新 benign 先再發
        self.assertEqual(len(fake.telegrams), 2)

    def test_e_pending_only_day_sends_summary_and_empty_day_sends_nothing(self):
        self.seed_pending(TICK)
        fake = FakeSystem(self.tmp, {TICK: loaded()})
        self.fresh[TICK] = {"fresh": True, "state": "failed", "run_at": sr._iso(NOW - 600)}
        self.make(fake, summary_hour=0).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.assertIn("等驗證 1", fake.telegrams[0])
        empty = FakeSystem(self.tmp, {})
        self.control = self.tmp / "ctl2"
        self.control.mkdir()
        self.make(empty, summary_hour=0).run()
        self.assertFalse(empty.telegrams)

    def test_e_alert_message_counts_as_the_daily_summary(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded(), "au-wong-choi.evening": loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.fresh["au-wong-choi.evening"] = {"fresh": True, "state": "partial", "benign": "odds_degraded_only",
                                              "run_at": sr._iso(NOW - 60)}
        self.make(fake, summary_hour=0).run()
        self.make(fake, now=NOW + 1800, summary_hour=0).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.assertIn("今日：", fake.telegrams[0])

class Round4Tests(Round3Tests):
    """Sol round 4 覆核 FIX 項。（繼承 Round3Tests 嘅 helper；重跑嗰批測試無害。）"""

    def test_a_no_lead_lines_before_started_at(self):
        start, end = NOW, NOW + 120
        local = lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")     # noqa: E731
        text = "\n".join([f"{local(start - 2)} ERROR ValueError: previous run",
                          f"{local(start)} INFO this run",
                          f"{local(end)} ERROR KeyError: this run"])
        out = sr.recent_log(text, {"started_at": sr._iso(start), "completed_at": sr._iso(end)})
        self.assertNotIn("ValueError", out)
        self.assertIn("this run", out)
        self.assertEqual(sr.error_class(out), "KeyError")

    def test_c1_varying_slots_cumulative_fallback_escalates(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        reports = []
        for n in range(5):
            self.fresh[SLOT] = {"fresh": True, "state": "blocked", "skipped_locked": True, "lock_streak": 0,
                                "run_at": sr._iso(NOW + n * 1800)}
            reports.append(self.make(fake, now=NOW + n * 1800 + 60).run())
        self.assertTrue(all(not r.unknown for r in reports[:4]))
        self.assertEqual([u["label"] for u in reports[4].unknown], [SLOT])

    def test_d_blocked_unknown_exit_or_stale_completed_attempt_expires_after_deadline(self):
        late = NOW + 57 * 3600                       # morning max 28h → 限期 56h
        run = span(NOW + 3600)                       # 限期內完成嘅 attempt
        cases = [
            ({"fresh": True, "state": "blocked", "skipped_locked": True, **run}, loaded()),
            ({"fresh": True, "state": "succeeded", **run}, _info(last_exit=None)),
            ({"fresh": False, "state": "succeeded", **run}, loaded()),
        ]
        for fresh, info in cases:
            fake = self.run_pending(fresh, info, now=late)
            self.assertNotIn(SLOT, self.state()["pending_verification"], fresh)
            self.assertTrue(any("逾時" in t for t in fake.telegrams), fresh)
            # 未過限期仍然等
            fake = self.run_pending(fresh, info, now=NOW + 7200)
            self.assertIn(SLOT, self.state()["pending_verification"], fresh)

    def test_d_completed_before_started_never_verifies(self):
        bad = {"fresh": True, "state": "succeeded", "started_at": sr._iso(NOW + 500),
               "completed_at": sr._iso(NOW + 400), "run_at": sr._iso(NOW + 400)}
        fake = self.run_pending(bad)
        self.assertFalse(fake.telegrams)
        self.assertIn(SLOT, self.state()["pending_verification"])
        fake = self.run_pending(bad, now=NOW + 57 * 3600)
        self.assertNotIn(SLOT, self.state()["pending_verification"])

    def test_d_verification_uses_manifest_freshness_not_newer_stdout(self):
        ok = {"fresh": True, "fresh_manifest": False, "state": "succeeded", **span(NOW + 1800)}
        fake = self.run_pending(ok)
        self.assertFalse(fake.telegrams)
        ok["fresh_manifest"] = True
        fake = self.run_pending(ok)
        self.assertIn("修正已驗證", fake.telegrams[0])

    def test_e_first_seen_recorded_at_detection_even_if_first_alert_fails(self):
        since_args = []

        class GitFake(FakeSystem):
            def _run(self, cmd, timeout=30):
                self.calls.append(("run", tuple(cmd)))
                if "log" in cmd:
                    since_args.append([c for c in cmd if str(c).startswith("--since=")][0])
                    return 0, "abc1234deadbeef\n"
                return 0, ""
        fake = GitFake(self.tmp, {SLOT: loaded()})
        fake.telegram_result = {"ok": False, "status": "request_failed", "sent_parts": 0}
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, now=NOW).run()
        self.assertEqual(self.state()["incident_first_seen"][SLOT], sr._iso(NOW))
        self.assertNotIn(SLOT, self.state()["notified"].get(self.today_of(NOW), []))
        fake.telegram_result = {"ok": True, "status": "sent", "sent_parts": 1}
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(self.state()["incident_first_seen"][SLOT], sr._iso(NOW))   # 重試成功唔改起點
        self.assertEqual(since_args[-1], f"--since={sr._iso(NOW)}")


class Round5Tests(Round3Tests):
    """Sol round 5 覆核 FIX 項。"""

    def test_a_diagnosis_bundle_uses_manifest_chosen_by_health_check(self):
        mpath = str(self.tmp / "m-failed.json")
        other = str(self.tmp / "m-later.json")
        t0 = NOW - 600
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        fake.outputs = (NOW, other)                       # 舊做法會按 mtime 揀呢個
        fake.jsons = {mpath: {"started_at": sr._iso(t0), "completed_at": sr._iso(t0 + 60)},
                      other: {"started_at": sr._iso(t0 + 300), "completed_at": sr._iso(t0 + 360)}}
        fake.tails = {mpath: "{}", other: "{}"}
        self.fresh[SLOT] = {"fresh": True, "state": "failed", "manifest_path": mpath,
                            "started_at": sr._iso(t0), "completed_at": sr._iso(t0 + 60)}
        rep = self.make(fake).run()
        bundle = json.loads(Path(rep.unknown[0]["bundle"]).read_text())
        self.assertEqual(bundle["manifest"]["path"], mpath)
        self.assertEqual(bundle["manifest"]["started_at"], sr._iso(t0))
        self.assertEqual(bundle["manifest"]["completed_at"], sr._iso(t0 + 60))

    def test_c1_manifest_streak_is_authoritative_alternating_success_blocked(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        for n in range(8):
            self.fresh[SLOT] = {"fresh": True, "state": "blocked", "skipped_locked": True, "lock_streak": 1,
                                "run_at": sr._iso(NOW + n * 1800)}
            rep = self.make(fake, now=NOW + n * 1800 + 60).run()
            self.assertFalse(rep.unknown, n)

    def test_c1_cumulative_resets_when_non_blocked_observed(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        seq = ["blocked"] * 3 + ["succeeded"] + ["blocked"] * 3
        for n, st in enumerate(seq):
            self.fresh[SLOT] = {"fresh": True, "state": st, "skipped_locked": st == "blocked",
                                "lock_streak": 0, "run_at": sr._iso(NOW + n * 1800)}
            rep = self.make(fake, now=NOW + n * 1800 + 60).run()
            self.assertFalse(rep.unknown, n)

    def test_d_locked_run_never_fails_or_verifies_even_at_fifth_skip(self):
        for extra in ({"skipped_locked": False, "lock_blocked": True},      # HKJC 第 5 次：skipped_locked 已關
                      {"skipped_locked": True, "lock_blocked": True}):
            fake = self.run_pending({"fresh": True, "state": "blocked", **extra, **span(NOW + 1800)})
            self.assertFalse(fake.telegrams, extra)
            self.assertIn(SLOT, self.state()["pending_verification"], extra)
            self.assertNotIn("fix1234567", (self.state().get("rejected_commits") or {}).get(SLOT, []))

    def test_e_recurrence_after_verified_does_not_reuse_old_notified_day(self):
        since_args = []

        class GitFake(FakeSystem):
            def _run(self, cmd, timeout=30):
                self.calls.append(("run", tuple(cmd)))
                if "log" in cmd:
                    since_args.append([c for c in cmd if str(c).startswith("--since=")][0])
                    return 0, "oldsha1234\n"
                return 0, ""
        old_day = self.today_of(NOW - 3 * 86400)
        (self.control / "self_repair_state.json").write_text(json.dumps(
            {"first_seen_migrated": True, "notified": {old_day: [SLOT]}}))
        fake = GitFake(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, now=NOW).run()
        self.assertEqual(self.state()["incident_first_seen"][SLOT], sr._iso(NOW))
        self.assertNotIn(SLOT, self.state()["pending_verification"])
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(since_args[-1], f"--since={sr._iso(NOW)}")

    def test_e_legacy_state_backfills_once(self):
        old_day = self.today_of(NOW - 3 * 86400)
        (self.control / "self_repair_state.json").write_text(json.dumps({"notified": {old_day: [SLOT]}}))
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, now=NOW).run()
        self.assertEqual(self.state()["incident_first_seen"][SLOT], f"{old_day}T00:00:00")
        self.assertTrue(self.state()["first_seen_migrated"])

    def test_round6_unknown_state_with_failed_exit_preserves_incident_and_fingerprint(self):
        original = sr._iso(NOW - 3600)
        (self.control / "self_repair_state.json").write_text(json.dumps({
            "incident_first_seen": {SLOT: original}, "llm_by_label": {SLOT: ["fp"]},
            "llm_fingerprints": {"fp": NOW - 60}}))
        fake = FakeSystem(self.tmp, {SLOT: _info(last_exit=75)})
        self.fresh[SLOT] = {"fresh": True, "fresh_manifest": False, "state": None}
        report = self.make(fake).run()
        self.assertTrue(any(u["label"] == SLOT for u in report.unknown))
        self.assertEqual(self.state()["incident_first_seen"][SLOT], original)
        self.assertIn("fp", self.state()["llm_fingerprints"])

    def test_round6_pending_fifth_hkjc_lock_alerts_without_rejecting_fix(self):
        self.seed_pending()
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "blocked", "lock_blocked": True,
                            "skipped_locked": False, "lock_streak": 5, **span(NOW + 1800)}
        report = self.make(fake, now=NOW + 3600).run()
        self.assertTrue(any(u["label"] == SLOT and "連續 5" in u["reason"] for u in report.unknown))
        self.assertTrue(fake.telegrams)
        self.assertIn(SLOT, self.state()["pending_verification"])
        self.assertNotIn("fix1234567", self.state()["rejected_commits"].get(SLOT, []))

    def test_round7_pending_success_resets_unshared_lock_streak(self):
        self.seed_pending()
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        for n, state in enumerate(['blocked', 'blocked', 'succeeded', 'blocked', 'blocked', 'blocked']):
            self.fresh[SLOT] = {'fresh': True, 'state': state, 'skipped_locked': state == 'blocked',
                                'run_at': sr._iso(NOW + n * 100)}
            report = self.make(fake, now=NOW + n * 100).run()
        self.assertFalse(any('連續 5' in u['reason'] for u in report.unknown))
        self.assertEqual(self.state()['lock_streak'][SLOT]['n'], 3)

    def test_round7_pending_unmatched_manifest_cannot_verify(self):
        fake = self.run_pending({'fresh': True, 'fresh_manifest': True, 'state': 'succeeded',
                                 'current_run_evidence': False, **span(NOW + 1800)})
        self.assertIn(SLOT, self.state()['pending_verification'])
        self.assertFalse(any('已驗證' in msg for msg in fake.telegrams))

    def test_round7_starvation_alert_not_suppressed_by_previous_incident(self):
        self.seed_pending()
        state = self.state()
        state['notified'] = {self.today_of(NOW): [SLOT]}
        (self.control / 'self_repair_state.json').write_text(json.dumps(state))
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {'fresh': True, 'state': 'blocked', 'lock_blocked': True,
                            'lock_streak': 5, **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        self.assertTrue(any('連續 5' in msg for msg in fake.telegrams))
        self.assertIn(SLOT, self.state()['pending_verification'])

    def test_round7_historical_manifest_keeps_current_error_in_bundle(self):
        fake = FakeSystem(self.tmp, {SLOT: _info(last_exit=1)})
        err = str(self.tmp / 'err.log')
        manifest = str(self.tmp / 'old.json')
        fake.plists[SLOT].write_bytes(plistlib.dumps({'StandardErrorPath': err}))
        fake.jsons[manifest] = {'started_at': sr._iso(NOW - 86400), 'completed_at': sr._iso(NOW - 86300)}
        fake.tails[err] = f'{sr._iso(NOW)} OSError: current failure'
        self.fresh[SLOT] = {'fresh': True, 'state': 'succeeded', 'current_run_evidence': False,
                            'manifest_path': manifest}
        report = self.make(fake).run()
        bundle = json.loads(Path(report.unknown[0]['bundle']).read_text())
        self.assertTrue(bundle['manifest']['historical'])
        self.assertEqual(bundle['cause']['state'], 'unknown')
        self.assertEqual(bundle['cause']['error'], 'OSError')
        self.assertIn('current failure', bundle['stderr_tail'])

    def test_historical_manifest_errors_do_not_override_current_fingerprint(self):
        for current in ('OSError', 'TimeoutError'):
            fake = FakeSystem(self.tmp, {SLOT: _info(last_exit=1)})
            err, manifest = (str(self.tmp / n) for n in ('err.log', 'old.json'))
            fake.plists[SLOT].write_bytes(plistlib.dumps({'StandardErrorPath': err}))
            fake.jsons[manifest] = {'completed_at': sr._iso(NOW - 100), 'errors': ['FileNotFoundError: old'],
                                    'error': 'FileNotFoundError: old'}
            fake.tails[err] = f'{sr._iso(NOW)} {current}: current'
            self.fresh[SLOT] = {'fresh': True, 'state': 'succeeded', 'current_run_evidence': False,
                                'manifest_path': manifest}
            report = self.make(fake).run()
            bundle = json.loads(Path(report.unknown[0]['bundle']).read_text())
            self.assertEqual(bundle['cause']['error'], current)

    def test_historical_bundle_fingerprint_excludes_old_stdout_error(self):
        fake = FakeSystem(self.tmp, {SLOT: _info(last_exit=1)})
        err, out, manifest = (str(self.tmp / n) for n in ('err.log', 'out.log', 'old.json'))
        fake.plists[SLOT].write_bytes(plistlib.dumps({'StandardErrorPath': err, 'StandardOutPath': out}))
        fake.jsons[manifest] = {'started_at': sr._iso(NOW - 86400), 'completed_at': sr._iso(NOW - 86300)}
        fake.tails[err] = f'{sr._iso(NOW)} OSError: current failure'
        fake.tails[out] = f'{sr._iso(NOW - 86400)} ValueError: old failure'
        self.fresh[SLOT] = {'fresh': True, 'state': 'succeeded', 'current_run_evidence': False,
                            'manifest_path': manifest}
        report = self.make(fake).run()
        bundle = json.loads(Path(report.unknown[0]['bundle']).read_text())
        self.assertEqual(bundle['cause']['error'], 'OSError')
        self.assertNotIn('ValueError', bundle['stdout_tail'])

    def test_tennis_night_bundle_uses_status_file_and_only_that_runs_log(self):
        """夜班失敗：共用 log 之後有第二班寫過，診斷包都要攞到真錯誤同嗰次 run 自己嘅輸出。"""
        from unittest.mock import patch
        label = 'tennis-wong-choi.night'
        status, log, out = (self.tmp / n for n in ('tennis_night_status.json', 'tennis_daily_schedule.log', 'out.log'))
        log.write_text(f'[{sr._iso(NOW - 3600)}] Starting NIGHT 23:00 for x.\n[{sr._iso(NOW)}] Starting daily for x.\n')
        out.write_text(f'[{sr._iso(NOW - 90000)}] KeyError: 上一晚\n[{sr._iso(NOW - 3500)}] NIGHT 23:00: sportsbet down\n')
        row = {'state': 'failed', 'started_at': sr._iso(NOW - 3600),
               'completed_at': sr._iso(NOW - 3400), 'exit_code': 1, 'errors': ['RuntimeError: sportsbet down'], 'pid': 1}

        def bundle(name):
            fake = FakeSystem(self.tmp, {label: _info(last_exit=1)})
            fake.plists[label].write_bytes(plistlib.dumps({'StandardOutPath': str(out)}))
            fake.tail, fake.read_json = (lambda *a: sr.System.tail(fake, *a)), (lambda p: sr.System.read_json(fake, p))
            self.fresh[label] = sr.job_freshness.check(label, NOW, self.tmp)
            self.control = self.tmp / name
            self.control.mkdir()
            return json.loads(Path(self.make(fake).run().unknown[0]['bundle']).read_text())
        with patch.dict(sr.job_freshness.REGISTRY, {label: ([str(status), str(log)], 26)}):
            status.write_text(json.dumps(row))
            failed = bundle('failed')
            status.write_text(json.dumps({**row, 'state': 'running', 'completed_at': None, 'errors': [], 'pid': 2 ** 22 + 5}))
            killed = bundle('killed')
        self.assertEqual((failed['cause']['state'], failed['cause']['message']), ('failed', 'RuntimeError: sportsbet down'))
        self.assertEqual(failed['manifest']['path'], str(status))
        self.assertIn('sportsbet down', failed['stdout_tail'])
        self.assertNotIn('上一晚', failed['stdout_tail'])
        self.assertEqual(killed['cause']['state'], 'interrupted')
        self.assertIn('冇完成紀錄', killed['reason'])

    def test_stuck_tennis_night_alerts_once_not_every_half_hour(self):
        """卡死嘅夜班：鐘數每轉都變，但同一件事只發一次；訊息照寫鐘數。"""
        import os
        from unittest.mock import patch
        from shared_wong_choi.research_liveness import probe_process_start_token
        label = 'tennis-wong-choi.night'
        status, log = self.tmp / 'tennis_night_status.json', self.tmp / 'tennis_daily_schedule.log'
        log.write_text(f'[{sr._iso(NOW)}] Starting NIGHT 23:00 for x.\n')
        status.write_text(json.dumps({'state': 'running', 'started_at': sr._iso(NOW), 'completed_at': None, 'errors': [],
                                      'pid': os.getpid(), 'process_start_token': probe_process_start_token(os.getpid())}))
        fake = FakeSystem(self.tmp, {label: _info(running=True)})
        fake.read_json = lambda p: sr.System.read_json(fake, p)
        reasons = []
        with patch.dict(sr.job_freshness.REGISTRY, {label: ([str(status), str(log)], 26)}):
            for hours in (4.1, 4.6, 5.1, 12):
                now = NOW + hours * 3600
                self.fresh[label] = sr.job_freshness.check(label, now, self.tmp)
                item, = self.make(fake, now=now).run().unknown
                reasons.append(item['reason'])
                self.assertEqual(item['cause']['state'], 'interrupted')
        self.assertIn('4.1 個鐘', reasons[0])
        self.assertEqual(len(set(reasons)), 4)
        self.assertEqual(len(fake.telegrams), 1, fake.telegrams)

    def test_tennis_stuck_then_dead_is_one_alert(self):
        label = "tennis-wong-choi.night"
        def fp(message):
            return sr.SelfRepair._alert_details({"label": label, "cause": {"state": "interrupted", "message": message}})[1]
        self.assertEqual(fp("夜班開始咗 5.0 個鐘都冇完成紀錄，當中斷或者卡死"),
                         fp("夜班開始咗但冇完成紀錄，行程已經唔喺度，當中斷"))

    def test_interrupted_night_distinguishes_new_start(self):
        def fp(start, exit_code, error):
            return sr.SelfRepair._alert_details({"label": "tennis-wong-choi.night",
                "reason": "夜班開始咗但冇完成紀錄，行程已經唔喺度，當中斷",
                "cause": {"state": "interrupted", "started_at": start, "exit": exit_code,
                          "error": error, "message": "RankingIdentityHoldError: details"}})[1]
        self.assertEqual(fp("2026-12-29T23:00:00", 0, "RankingIdentityHoldError"),
                         fp("2026-12-29T23:00:00", -9, None))
        self.assertNotEqual(fp("2026-12-29T23:00:00", 0, None),
                            fp("2026-12-30T23:00:00", -9, None))

    def test_tennis_stuck_then_dead_end_to_end_sends_one_alert(self):
        """I275 端到端：夜班卡死發咗一次，之後行程死埋（launchd 唔再跑、退出碼變）唔准多發；
        反例：之後另一班真係失敗（新錯誤）照發。"""
        import os
        import subprocess
        from unittest.mock import patch
        from shared_wong_choi.research_liveness import probe_process_start_token
        label = 'tennis-wong-choi.night'
        status, log = self.tmp / 'tennis_night_status.json', self.tmp / 'tennis_daily_schedule.log'
        log.write_text(f'[{sr._iso(NOW)}] Starting NIGHT 23:00 for x.\n')
        row = {'state': 'running', 'started_at': sr._iso(NOW), 'completed_at': None, 'errors': [],
               'pid': os.getpid(), 'process_start_token': probe_process_start_token(os.getpid())}
        status.write_text(json.dumps(row))
        fake = FakeSystem(self.tmp, {label: _info(running=True)})
        stdout = self.tmp / 'night.stdout.log'
        stdout.write_text(f'[{sr._iso(NOW + 60)}] RankingIdentityHoldError: ranking unavailable\n')
        fake.plists[label].write_bytes(plistlib.dumps({'StandardOutPath': str(stdout)}))
        fake.tail = lambda *a: sr.System.tail(fake, *a)
        fake.read_json = lambda p: sr.System.read_json(fake, p)
        with patch.dict(sr.job_freshness.REGISTRY, {label: ([str(status), str(log)], 26)}):
            def sweep(hours):
                now = NOW + hours * 3600
                self.fresh[label] = sr.job_freshness.check(label, now, self.tmp)
                return self.make(fake, now=now).run()
            sweep(4.1)                                   # 卡死：行程仲喺度，超過四個鐘
            self.assertEqual(len(fake.telegrams), 1, fake.telegrams)
            gone = subprocess.Popen([sys.executable, '-c', 'pass'])
            gone.wait()
            status.write_text(json.dumps({**row, 'pid': gone.pid}))
            fake.info[label] = _info(last_exit=-9)
            item, = sweep(5.0).unknown                   # 死埋：仍然係同一件事
            self.assertEqual(item['cause']['state'], 'interrupted')
            self.assertEqual(len(fake.telegrams), 1, fake.telegrams)
            sweep(6.0)
            self.assertEqual(len(fake.telegrams), 1, fake.telegrams)
            # 反例：之後一班真係失敗（有自己嘅錯誤）—— 新事故，要發
            later = NOW + 20 * 3600
            status.write_text(json.dumps({'state': 'failed', 'started_at': sr._iso(later), 'completed_at': sr._iso(later + 600),
                                          'errors': ['RuntimeError: odds feed down'], 'exit_code': 1,
                                          'pid': gone.pid, 'process_start_token': None}))
            fake.info[label] = _info(last_exit=1)
            sweep(21.0)
            self.assertEqual(len(fake.telegrams), 2, fake.telegrams)

    def test_extreme_date_does_not_crash_self_repair_parser(self):
        from unittest.mock import patch
        class BrokenDate:
            tzinfo = None
            def astimezone(self):
                raise ValueError("year 0 is out of range")
        with patch.object(sr, "datetime") as dt:
            dt.fromisoformat.return_value = BrokenDate()
            self.assertIsNone(sr._parse_iso_ts("0001-01-01T00:00:00"))

    def test_interrupted_alert_is_as_severe_as_failed(self):
        severity = lambda state: sr.SelfRepair._alert_details(      # noqa: E731
            {'label': 'x', 'reason': 'y', 'cause': {'state': state, 'message': 'y'}})[2]
        self.assertEqual(severity('interrupted'), severity('failed'))

    def test_manual_tennis_night_still_running_is_not_an_incident(self):
        """人手喺 launchd 外面跑夜班：狀態檔由真寫檔 code 寫，自動維修要認得行程仲生。"""
        import importlib.util
        from unittest.mock import patch
        label = 'tennis-wong-choi.night'
        root = Path(sr.__file__).resolve().parents[2]
        spec = importlib.util.spec_from_file_location('tennis_schedule_status', root / 'tennis-wong-choi/scripts/tennis_daily_schedule.py')
        night = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(night)
        night.LOG_DIR = self.tmp
        fake = FakeSystem(self.tmp, {label: _info(last_exit=0)})
        fake.read_json = lambda p: sr.System.read_json(fake, p)
        fake.pid_alive, fake.process_start_token = (lambda pid: sr.System.pid_alive(fake, pid)), (lambda pid: sr.System.process_start_token(fake, pid))
        fake.file_in_use = lambda p: False
        reports = []

        def running(today, slot):
            status = self.tmp / night.NIGHT_STATUS_NAME
            with patch.dict(sr.job_freshness.REGISTRY, {label: ([str(status), str(self.tmp / 'tennis_daily_schedule.log')], 26)}):
                import time
                now = time.time()
                self.fresh[label] = sr.job_freshness.check(label, now, self.tmp)
            self.assertEqual(self.fresh[label]['state'], 'running')
            with patch.object(sr.self_repair_triage, 'boot_time', lambda: 1.0):
                reports.append(self.make(fake).run())
            return 0
        with patch.object(night, 'night', running):
            self.assertEqual(night.main(['--night', '23:00', '--today', '2026-11-06']), 0)
        self.assertEqual(reports[0].unknown, [])
        self.assertTrue(any('pid_alive' in row['reason'] for row in reports[0].skipped))

    def test_nba_control_result_clears_incident_and_verifies_pending(self):
        import os
        label = 'nba-wong-choi.production'
        manifest, out = self.tmp / 'attempt-1.json', self.tmp / 'production.log'
        identity = {'domain': 'nba', 'mode': 'pregame', 'target_date': '2026-11-30',
                    'scheduled_slot': '21:00', 'state': 'succeeded'}
        key = 'wc:nba:run:2026-11-30:pregame:21%3A00'
        manifest.write_text(json.dumps({**identity, 'attempt': 1, 'idempotency_key': key,
                                        'run_id': key + ':attempt-1', **span(NOW + 1800)}))
        out.write_text(json.dumps({'schema_version': 'wong-choi-control-result/v1',
                                   **identity, 'artifacts': [str(manifest)]}) + '\n')
        os.utime(manifest, (NOW + 1860, NOW + 1860))
        os.utime(out, (NOW + 1860.001, NOW + 1860.001))
        old = job_freshness.REGISTRY.get(label)
        job_freshness.REGISTRY[label] = ([str(manifest), str(out)], 28)
        self.addCleanup(lambda: job_freshness.REGISTRY.__setitem__(label, old) if old else job_freshness.REGISTRY.pop(label, None))
        fresh = job_freshness.check(label, NOW + 3600, self.tmp)
        self.assertTrue(fresh['current_run_evidence'])
        self.assertEqual(job_freshness.classify(label, 0, NOW + 3600, self.tmp)[0], 'ok')
        fake = FakeSystem(self.tmp, {label: _info(last_exit=0)})
        self.fresh[label] = fresh
        (self.control / 'self_repair_state.json').write_text(json.dumps({'incident_first_seen': {label: sr._iso(NOW)}}))
        self.make(fake, now=NOW + 3600).run()
        self.assertNotIn(label, self.state()['incident_first_seen'])
        self.seed_pending(label)
        self.make(fake, now=NOW + 3600).run()
        self.assertNotIn(label, self.state()['pending_verification'])
        self.assertTrue(any('已驗證' in msg for msg in fake.telegrams))

        # 舊完成結果唔可以配另一個身份；只寫新 stderr 嘅啟動失敗亦唔可以自癒。
        body = json.loads(out.read_text())
        body['target_date'] = '2026-11-29'
        out.write_text(json.dumps(body))
        os.utime(out, (NOW + 1860.001, NOW + 1860.001))
        self.assertFalse(job_freshness.check(label, NOW + 3600, self.tmp)['current_run_evidence'])
        body['target_date'] = identity['target_date']
        out.write_text(json.dumps(body))
        os.utime(out, (NOW + 1860.001, NOW + 1860.001))
        err = self.tmp / 'err.log'
        err.write_text('OSError: startup failed')
        os.utime(err, (NOW + 2000, NOW + 2000))
        (self.tmp / f'com.antigravity.{label}.plist').write_bytes(plistlib.dumps({'StandardErrorPath': str(err)}))
        self.assertFalse(job_freshness.check(label, NOW + 3600, self.tmp)['current_run_evidence'])

    def test_round6_old_healthy_manifest_cannot_clear_current_failed_exit(self):
        original = sr._iso(NOW - 3600)
        (self.control / "self_repair_state.json").write_text(json.dumps({
            "incident_first_seen": {SLOT: original}}))
        fake = FakeSystem(self.tmp, {SLOT: _info(last_exit=75)})
        self.fresh[SLOT] = {"fresh": True, "fresh_manifest": True, "state": "succeeded",
                            "current_run_evidence": False}
        report = self.make(fake).run()
        self.assertTrue(any(u["label"] == SLOT for u in report.unknown))
        self.assertEqual(self.state()["incident_first_seen"][SLOT], original)

    def test_round6_empty_existing_first_seen_is_not_legacy(self):
        old_day = self.today_of(NOW - 86400)
        (self.control / "self_repair_state.json").write_text(json.dumps({
            "incident_first_seen": {}, "notified": {old_day: [SLOT]}}))
        class GitFake(FakeSystem):
            def _run(self, cmd, timeout=30):
                return (0, "oldsha1234\n") if "log" in cmd else (0, "")
        fake = GitFake(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed"}
        self.make(fake, now=NOW).run()
        self.assertEqual(self.state()["incident_first_seen"][SLOT], sr._iso(NOW))
        self.assertNotIn(SLOT, self.state()["pending_verification"])
        self.assertTrue(fake.telegrams)

    def test_diagnostic_manifest_preserves_early_errors(self):
        data = {"errors": ["auth failed"], "cloudflare_deployment": {"status": "failed"},
                "retries": 3, "zz_large": list(range(500))}
        text = sr.diagnostic_manifest_text(data)
        self.assertIn("auth failed", text)
        self.assertIn("cloudflare_deployment", text)
        self.assertIn("retries", text)
        if "zz_large" in text:
            self.assertLess(text.index("auth failed"), text.index("zz_large"))
        self.assertLess(len(text.splitlines()), 220)

    def test_diagnostic_manifest_preserves_colab_singular_error_fields(self):
        data = {"error": "job: ValueError: bad", "problem": "queue stuck", "colab_db_error": "OSError: db",
                "reported": [f"id{i}" for i in range(200)]}
        text = sr.diagnostic_manifest_text(data)
        for needle in ("ValueError: bad", "queue stuck", "OSError: db"):
            self.assertIn(needle, text)
        self.assertEqual(sr.error_class(json.dumps(data["error"])), "ValueError")




class StaleWorktreeTests(unittest.TestCase):
    def test_only_old_self_repair_dirs_removed_and_dry_run_untouched(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            root = tmp / "repo" / ".claude" / "worktrees"
            old, new, other = root / "self-repair-a-20261201", root / "self-repair-b-20261208", root / "keep-me"
            for p in (old, new, other):
                p.mkdir(parents=True)
            os.utime(old, (NOW - 3 * 86400, NOW - 3 * 86400))
            os.utime(other, (NOW - 9 * 86400, NOW - 9 * 86400))
            os.utime(new, (NOW - 3600, NOW - 3600))
            control = tmp / "control"
            fake = FakeSystem(tmp, {})
            fake.worktree_unremovable = lambda wt: None
            sr.SelfRepair(fake, dry_run=True, now=NOW, control=control, worktree_root=root).check_stale_worktrees()
            self.assertFalse([c for c in fake.calls if c[0] == "run"])
            sr.SelfRepair(fake, dry_run=False, now=NOW, control=control, worktree_root=root).check_stale_worktrees()
            runs = [c[1] for c in fake.calls if c[0] == "run"]
            self.assertEqual(len(runs), 1)
            self.assertEqual(runs[0][-1], str(old))

    def test_test_control_root_never_scans_real_repo(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            r = sr.SelfRepair(FakeSystem(Path(tmp), {}), dry_run=False, now=NOW, control=Path(tmp) / "c")
            self.assertIsNone(r.worktree_root)

    def test_locked_or_branch_worktree_is_kept(self):
        import fcntl, tempfile
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            root = tmp / "repo" / ".claude" / "worktrees"
            busy, branch = root / "self-repair-busy-1", root / "self-repair-branch-1"
            for p in (busy, branch):
                p.mkdir(parents=True)
                os.utime(p, (NOW - 5 * 86400, NOW - 5 * 86400))
            fake = FakeSystem(tmp, {})
            fake.worktree_unremovable = lambda wt: "not_detached" if wt == branch else None
            import self_repair_triage as triage
            with triage.worktree_lock_path(busy).open("a") as held:
                fcntl.flock(held.fileno(), fcntl.LOCK_EX)
                r = sr.SelfRepair(fake, dry_run=False, now=NOW, control=tmp / "c", worktree_root=root)
                r.check_stale_worktrees()
            self.assertFalse([c for c in fake.calls if c[0] == "run"])
            self.assertTrue(any("not_detached" in n for n in r.report.notes))


class E1FollowupTests(unittest.TestCase):
    """Sol 覆核 4b5b388b 三個跟進細項：引號後綴、含空格暫存路徑、舊成功重試不重覆告警。"""
    setUp = SelfRepairTests.setUp
    tearDown = SelfRepairTests.tearDown
    freshness = SelfRepairTests.freshness
    make = SelfRepairTests.make

    def seed_pending(self, label=SLOT, **over):
        state_path = self.control / "self_repair_state.json"
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
        pinfo = {"since": sr._iso(NOW), "commit": "fix1234567", "deployed_at": sr._iso(NOW)}
        pinfo.update(over)
        state.setdefault("pending_verification", {})[label] = pinfo
        state_path.write_text(json.dumps(state))

    def test_e1_quoted_hyphen_id_suffix_normalized_without_overmasking(self):
        fp = lambda msg, label="x": sr.SelfRepair._alert_details(  # noqa: E731
            {"label": label, "reason": msg, "cause": {"message": msg}}
        )[1]
        self.assertEqual(fp('foo-123456"'), fp('foo-987654"'))
        self.assertEqual(fp('missing "/tmp/foo-123456"'), fp('missing "/tmp/foo-987654"'))
        self.assertEqual(fp("missing '/tmp/dir/foo-123456'"), fp("missing '/tmp/dir/foo-987654'"))
        self.assertEqual(fp('missing /tmp/foo-123456"'), fp('missing /tmp/foo-987654"'))
        # 唔好過度遮：有意義嘅 exit code、短編號、暫存目錄入面嘅正式檔名數字、唔同檔名前綴照留
        self.assertNotEqual(fp('missing "/tmp/foo-123456.json"'), fp('missing "/tmp/foo-987654.json"'))
        self.assertNotEqual(fp("exit code -1"), fp("exit code -2"))
        self.assertNotEqual(fp("rc=-15"), fp("rc=-9"))
        self.assertNotEqual(fp("exit code 1"), fp("exit code 2"))
        self.assertNotEqual(fp("missing /tmp/x/Race-1"), fp("missing /tmp/x/Race-2"))
        self.assertNotEqual(fp('missing "/tmp/foo-123456"'), fp('missing "/tmp/bar-123456"'))

    def test_e1_spaced_paths_and_temp_filenames_normalized_and_writable(self):
        fp = lambda msg, label="x": sr.SelfRepair._alert_details(  # noqa: E731
            {"label": label, "reason": msg, "cause": {"message": msg}}
        )[1]
        self.assertEqual(
            fp("missing '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/exp 1/tmpab cd12'"),
            fp("missing '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/exp 2/tmpzz yy99'"),
        )
        self.assertEqual(
            fp("missing /Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/exp 1/tmpab cd12"),
            fp("missing /Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/exp 2/tmpzz yy99"),
        )
        self.assertEqual(
            fp("missing /Volumes/Kelvin Hardisk 1/work/tmpab cd12"),
            fp("missing /Volumes/Kelvin Hardisk 1/work/tmpzz yy99"),
        )
        self.assertEqual(
            fp("missing '/tmp/my dir/out.json'"),
            fp("missing '/tmp/other dir/out.json'"),
        )
        self.assertEqual(
            fp("missing /tmp/my dir/tmpab12cd34 failed"),
            fp("missing /tmp/other dir/tmpzz98yy76 failed"),
        )
        self.assertNotEqual(
            fp("missing '/Volumes/Kelvin Hardisk 1/data/Racecard.md'"),
            fp("missing '/Volumes/Kelvin Hardisk 1/data/Results.md'"),
        )
        self.assertNotEqual(
            fp("missing '/tmp/my dir/my file 1.json'"),
            fp("missing '/tmp/my dir/my file 2.json'"),
        )
        self.assertNotEqual(
            fp("missing /tmp/x/Race1 (1/2)"),
            fp("missing /tmp/x/Race2 (1/2)"),
        )
        spaced_file = self.tmp / "Kelvin Hardisk 1" / "tmpab cd12" / "alert state.json"
        sr.atomic_write(spaced_file, {"ok": True})
        self.assertEqual(json.loads(spaced_file.read_text(encoding="utf-8")), {"ok": True})

    def test_e1_old_ok_retry_does_not_double_notify_recovery(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.assertEqual(len(fake.telegrams), 1)

        # 修正驗證成功，但 Telegram 暫時失敗 → ok 留喺 outbox
        self.seed_pending()
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()

        # 下一輪 outbox 重試再失敗時，resolved 唔可以搶先發「已恢復」導致下輪多報一次
        sent_before = len(fake.telegrams)
        results = iter([{"ok": False, "status": "network_error"}, {"ok": True, "status": "sent"}])
        orig_send = fake.send_telegram

        def flaky_send(text):
            fake.telegrams.append(text)
            return next(results, {"ok": True, "status": "sent"})

        fake.send_telegram = flaky_send
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), sent_before + 1)
        self.assertFalse(any("已恢復" in t for t in fake.telegrams))

        # Telegram 恢復：只發一次「修正已驗證」，清走 alert_state，唔再補發「已恢復」
        fake.send_telegram = orig_send
        fake.telegram_result = {"ok": True, "status": "sent"}
        before_ok = len(fake.telegrams)
        self.make(fake, now=NOW + 7200).run()
        self.assertEqual(len(fake.telegrams), before_ok + 1)
        self.assertIn("修正已驗證", fake.telegrams[-1])
        self.assertFalse(any("已恢復" in t for t in fake.telegrams))
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})

        # 再下一輪仍然健康：唔再報
        self.make(fake, now=NOW + 9000).run()
        self.assertEqual(len(fake.telegrams), before_ok + 1)

        # 直到再次失敗先重新報
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 10000)}
        self.make(fake, now=NOW + 10800).run()
        self.assertEqual(len(fake.telegrams), before_ok + 2)
        self.assertIn("唔識自己修", fake.telegrams[-1])

    def test_e1_old_ok_retry_clears_alert_after_last_seen_drift_on_recovery(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.seed_pending()
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        # outbox 未送出期間再見過一次失敗 → alert_state.last_seen 更新咗
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 4000)}
        self.make(fake, now=NOW + 4500).run()
        # 之後恢復＋Telegram 正常：只發一次「修正已驗證」，唔會同輪補發「已恢復」
        fake.telegram_result = {"ok": True, "status": "sent"}
        before = len(fake.telegrams)
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 5000)}
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), before + 1)
        self.assertIn("修正已驗證", fake.telegrams[-1])
        self.assertFalse(any("已恢復" in t for t in fake.telegrams))
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})
        # 再下一輪唔會重報
        self.make(fake, now=NOW + 7200).run()
        self.assertEqual(len(fake.telegrams), before + 1)

    def test_e1_old_fail_retry_after_recovery_does_not_reopen_alert(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.seed_pending()
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        fake.telegram_result = {"ok": True, "status": "sent"}
        before = len(fake.telegrams)
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 4000)}
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), before + 1)
        self.assertIn("修正無效", fake.telegrams[-1])
        self.assertFalse(any("已恢復" in t for t in fake.telegrams))
        alert_file = self.control / "self_repair/alert_state.json"
        if alert_file.exists():
            self.assertEqual(json.loads(alert_file.read_text()), {})

    def test_e1_unquoted_spaced_tmp_filename_and_formal_filename_digits(self):
        fp = lambda msg, label="x": sr.SelfRepair._alert_details(  # noqa: E731
            {"label": label, "reason": msg, "cause": {"message": msg}}
        )[1]
        # 無引號含空格暫存檔名（包括 6+ 字元前段如 tmpab12cd34 ef56）要完全遮走
        self.assertEqual(
            fp("missing /tmp/tmpab12cd34 ef56"),
            fp("missing /tmp/tmpzz98yy76 cd12"),
        )
        self.assertEqual(
            fp("missing /tmp/my dir/tmpab12cd34 ef56 failed"),
            fp("missing /tmp/other dir/tmpzz98yy76 cd12 failed"),
        )
        self.assertNotEqual(
            fp("missing /tmp/my dir/tmpab12cd34 ef56 failed"),
            fp("missing /tmp/my dir/tmpab12cd34 ef56 timeout"),
        )
        self.assertEqual(
            fp("missing /Volumes/Kelvin Hardisk 1/work/tmpab12cd34 ef56"),
            fp("missing /Volumes/Kelvin Hardisk 1/work/tmpzz98yy76 cd12"),
        )
        self.assertEqual(
            fp("cannot open tmpab12cd34 ef56 failed"),
            fp("cannot open tmpzz98yy76 cd12 failed"),
        )
        # 正式檔名入面嘅數字要保留，唔可以撞同一指紋
        self.assertNotEqual(fp("Race-123456.json"), fp("Race-987654.json"))
        self.assertNotEqual(
            fp("FileNotFoundError: /Users/a/data/Race-123456.json"),
            fp("FileNotFoundError: /Users/a/data/Race-987654.json"),
        )
        self.assertNotEqual(
            fp('missing "/Volumes/Kelvin Hardisk 1/data/Race-123456.json"'),
            fp('missing "/Volumes/Kelvin Hardisk 1/data/Race-987654.json"'),
        )
        self.assertNotEqual(fp("missing Race-123456-v2.json"), fp("missing Race-987654-v2.json"))

    def test_e1_same_cause_recurrence_while_ok_undelivered_alerts_new_incident(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.assertEqual(len(fake.telegrams), 1)

        # 修正驗證通過，但 Telegram 暫時失敗 → 事故去重狀態已清，恢復訊息留喺 outbox
        self.seed_pending()
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
        self.make(fake, now=NOW + 3600).run()
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual([e["kind"] for e in st["verification_outbox"]], ["ok"])

        # 下一輪 Telegram 恢復兼同因復發：必須開新事故並照報新故障，唔可以只發舊「修正已驗證」
        fake.telegram_result = {"ok": True, "status": "sent"}
        before = len(fake.telegrams)
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 5000)}
        self.make(fake, now=NOW + 5400).run()
        sent = fake.telegrams[before:]
        self.assertEqual(len(sent), 2)
        self.assertTrue(any("修正已驗證" in t and "已再復發" in t for t in sent))
        self.assertTrue(any("唔識自己修" in t for t in sent))
        alert_state = json.loads((self.control / "self_repair/alert_state.json").read_text())
        self.assertIn(SLOT, alert_state)
        self.assertEqual(alert_state[SLOT]["first_seen"], NOW + 5400)
        self.assertEqual(alert_state[SLOT]["last_sent"], NOW + 5400)
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual(st["verification_outbox"], [])
        self.assertEqual(st["incident_first_seen"][SLOT], sr._iso(NOW + 5400))

        # 再下一輪同一新事故繼續失敗 → 正常去重唔重報
        self.make(fake, now=NOW + 7200).run()
        self.assertEqual(len(fake.telegrams), before + 2)

    def test_e1_same_cause_recurrence_while_recovery_undelivered_alerts_new_incident(self):
        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.assertEqual(len(fake.telegrams), 1)

        # 普通恢復但 Telegram 暫時失敗 → alert_state 已清，recovery_outbox 記低待送恢復
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1200)}
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual(st["recovery_outbox"], [SLOT])

        # 下一輪 Telegram 恢復兼同因復發：照報新故障並將過期「已恢復」標過期，唔會吞新故障
        fake.telegram_result = {"ok": True, "status": "sent"}
        before = len(fake.telegrams)
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 3000)}
        self.make(fake, now=NOW + 3600).run()
        sent = fake.telegrams[before:]
        self.assertEqual(len(sent), 1)
        self.assertIn("唔識自己修", sent[0])
        self.assertNotIn("已恢復", sent[0])
        alert_state = json.loads((self.control / "self_repair/alert_state.json").read_text())
        self.assertEqual(alert_state[SLOT]["first_seen"], NOW + 3600)
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual(st["recovery_outbox"], [])

        # 若恢復後冇復發，Telegram 正常返之後會補發一次「已恢復」
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 4800)}
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})
        fake.telegram_result = {"ok": True, "status": "sent"}
        before_rec = len(fake.telegrams)
        self.make(fake, now=NOW + 7200).run()
        self.assertEqual(len(fake.telegrams), before_rec + 1)
        self.assertIn("已恢復", fake.telegrams[-1])
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual(st["recovery_outbox"], [])

    def test_e1_recovery_crash_after_outbox_write_replays_once(self):
        class Crash(BaseException):
            pass

        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1200)}
        repair = self.make(fake, now=NOW + 1800)

        with mock.patch.object(repair, "_clear_alert_state", side_effect=Crash("crash")):
            with self.assertRaisesRegex(Crash, "crash"):
                repair.run()
        state = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual(state["recovery_outbox"], [SLOT])
        self.assertIn(SLOT, json.loads((self.control / "self_repair/alert_state.json").read_text()))

        before = len(fake.telegrams)
        self.make(fake, now=NOW + 1801).run()
        self.make(fake, now=NOW + 1802).run()
        recovered = [msg for msg in fake.telegrams[before:] if "已恢復" in msg]
        self.assertEqual(len(recovered), 1)
        self.assertEqual(json.loads((self.control / "self_repair_state.json").read_text())["recovery_outbox"], [])
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})

    def test_e1_tmp_dir_formal_filename_digits_not_masked(self):
        fp = lambda msg, label="x": sr.SelfRepair._alert_details(  # noqa: E731
            {"label": label, "reason": msg, "cause": {"message": msg}}
        )[1]
        # 暫存目錄入面嘅正式檔名唔可以遮數字（包括 6 位同 8 位以上數字）
        self.assertNotEqual(fp("/tmp/Race-123456.json"), fp("/tmp/Race-987654.json"))
        self.assertNotEqual(fp('missing "/tmp/Race-123456.json"'), fp('missing "/tmp/Race-987654.json"'))
        self.assertNotEqual(fp("missing /tmp/Race-20261210.json"), fp("missing /tmp/Race-20261211.json"))
        self.assertNotEqual(
            fp("missing /private/tmp/tmpabc123/Race-123456.json"),
            fp("missing /private/tmp/tmpabc123/Race-987654.json"),
        )
        self.assertNotEqual(
            fp("missing /Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/exp 1/Race-123456.json"),
            fp("missing /Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/exp 1/Race-987654.json"),
        )
        # 同一正式檔名喺唔同隨機暫存子目錄照歸一；tmpXXXX 類隨機檔名照遮
        self.assertEqual(
            fp("missing /private/tmp/tmpabc123/Race-123456.json"),
            fp("missing /private/tmp/tmpzz9999/Race-123456.json"),
        )
        self.assertEqual(fp("missing /tmp/tmpab12cd34.json"), fp("missing /tmp/tmpzz98yy76.json"))
        self.assertEqual(fp("missing /tmp/tmpa1b2c3d4"), fp("missing /tmp/tmpz9y8x7w6"))

    def test_e1_verification_ok_mid_crash_does_not_swallow_recurrence(self):
        class CrashBetweenWrites(BaseException):
            pass

        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.assertEqual(len(fake.telegrams), 1)
        self.seed_pending()

        # 模擬驗證成功寫完第一份檔之後、第二份檔之前中途停機（crash）
        orig_atomic_write = sr.atomic_write
        writes = []

        def crash_on_second_write(path, data):
            name = Path(path).name
            if name == "alert_state.json" or writes:
                writes.append(name)
            if len(writes) == 2:
                raise CrashBetweenWrites("simulated crash between alert_state and state writes")
            orig_atomic_write(path, data)

        sr.atomic_write = crash_on_second_write
        try:
            self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
            with self.assertRaises(CrashBetweenWrites):
                self.make(fake, now=NOW + 3600).run()
        finally:
            sr.atomic_write = orig_atomic_write

        # 必須先清 alert_state.json，後寫 self_repair_state.json；中途停機唔會留住舊告警去重狀態
        self.assertEqual(writes, ["alert_state.json", "self_repair_state.json"])
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})
        st_after_crash = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertIn(SLOT, st_after_crash["pending_verification"])
        self.assertEqual(st_after_crash.get("verification_outbox", []), [])

        # 重啟後若同因復發：驗證判無效並照報故障，唔會被舊去重狀態吞掉
        before = len(fake.telegrams)
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 5000)}
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), before + 1)
        self.assertIn("修正無效", fake.telegrams[-1])
        alert_state = json.loads((self.control / "self_repair/alert_state.json").read_text())
        self.assertIn(SLOT, alert_state)
        self.assertEqual(alert_state[SLOT]["first_seen"], NOW + 5400)

    def test_e1_verification_ok_mid_crash_then_healthy_then_recurrence_alerts(self):
        class CrashBetweenWrites(BaseException):
            pass

        fake = FakeSystem(self.tmp, {SLOT: loaded()})
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.seed_pending()

        orig_atomic_write = sr.atomic_write
        writes = []

        def crash_on_second_write(path, data):
            writes.append(Path(path).name)
            if len(writes) == 2:
                raise CrashBetweenWrites("simulated crash")
            orig_atomic_write(path, data)

        sr.atomic_write = crash_on_second_write
        try:
            self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1800)}
            with self.assertRaises(CrashBetweenWrites):
                self.make(fake, now=NOW + 3600).run()
        finally:
            sr.atomic_write = orig_atomic_write

        # 重啟時仍然健康：完成驗證並發「修正已驗證」
        before = len(fake.telegrams)
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), before + 1)
        self.assertIn("修正已驗證", fake.telegrams[-1])
        self.assertEqual(json.loads((self.control / "self_repair/alert_state.json").read_text()), {})

        # 之後同因復發：正常開新事故告警
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 7000)}
        self.make(fake, now=NOW + 7200).run()
        self.assertEqual(len(fake.telegrams), before + 2)
        self.assertIn("唔識自己修", fake.telegrams[-1])

    def test_e1_undelivered_recovery_voided_when_recurrence_moves_to_pending(self):
        fix_sha = []

        class GitFake(FakeSystem):
            def _run(self, cmd, timeout=30):
                self.calls.append(("run", tuple(cmd)))
                if "log" in cmd:
                    return (0, f"{fix_sha[0]}\n") if fix_sha else (0, "")
                return 0, ""

            def commit_deployed(self, sha):
                return False

        fake = GitFake(self.tmp, {SLOT: loaded()})
        # 1. 初次失敗並成功告警
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW - 120)}
        self.make(fake, now=NOW).run()
        self.assertEqual(len(fake.telegrams), 1)

        # 2. 普通恢復，但 Telegram 暫時失敗 → recovery_outbox 留住未送達恢復
        fake.telegram_result = {"ok": False, "status": "network_error"}
        self.fresh[SLOT] = {"fresh": True, "state": "succeeded", **span(NOW + 1200)}
        self.make(fake, now=NOW + 1800).run()
        self.assertEqual(json.loads((self.control / "self_repair_state.json").read_text())["recovery_outbox"], [SLOT])

        # 3. 同因復發，期間 Telegram 仍然失敗 → 舊未送達恢復即時作廢
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 3000)}
        self.make(fake, now=NOW + 3600).run()
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertEqual(st["recovery_outbox"], [])
        self.assertIn(SLOT, st["incident_first_seen"])

        # 4. 下一輪仍在故障但搵到修正 commit → 轉入 pending_verification（移出 unknown），
        #    即使 Telegram 恢復亦唔可以補發舊「已恢復」
        fix_sha.append("fix9876543")
        fake.telegram_result = {"ok": True, "status": "sent"}
        before = len(fake.telegrams)
        self.fresh[SLOT] = {"fresh": True, "state": "failed", **span(NOW + 4800)}
        self.make(fake, now=NOW + 5400).run()
        self.assertEqual(len(fake.telegrams), before)
        self.assertFalse(any("已恢復" in t for t in fake.telegrams[before:]))
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertIn(SLOT, st["pending_verification"])
        self.assertEqual(st["recovery_outbox"], [])

        # 5. 就算 state 殘留舊 recovery_outbox 兼同輪直接轉入 pending，都一樣作廢唔補發
        st["pending_verification"].pop(SLOT, None)
        st["recovery_outbox"] = [SLOT]
        (self.control / "self_repair_state.json").write_text(json.dumps(st))
        before_direct = len(fake.telegrams)
        self.make(fake, now=NOW + 7200).run()
        self.assertEqual(len(fake.telegrams), before_direct)
        self.assertFalse(any("已恢復" in t for t in fake.telegrams[before_direct:]))
        st = json.loads((self.control / "self_repair_state.json").read_text())
        self.assertIn(SLOT, st["pending_verification"])
        self.assertEqual(st["recovery_outbox"], [])


if __name__ == "__main__":
    unittest.main()


def test_alert_fingerprint_keeps_stable_filenames_and_ignores_disk_amount():
    from self_repair import SelfRepair
    fp = lambda msg, label="x": SelfRepair._alert_details({"label": label, "reason": msg, "cause": {"message": msg}})[1]
    assert fp("FileNotFoundError: /Users/a/data/Racecard.md") != fp("FileNotFoundError: /Users/a/data/Results.md")
    assert fp("tmp /private/tmp/tmpabc123/out.json missing") == fp("tmp /private/tmp/tmpzz9999/out.json missing")
    assert fp("碟淨 4.2 GB；安全清理今日已跑過", "disk") == fp("碟淨 3.1 GB；安全清理今日已跑過", "disk")


def test_alert_fingerprint_r4_edges():
    from self_repair import SelfRepair
    fp = lambda msg, label="x": SelfRepair._alert_details({"label": label, "reason": msg, "cause": {"message": msg}})[1]
    assert fp("missing /tmp/x1/Racecard") != fp("missing /tmp/x2/Results")
    assert fp("missing /tmp/tmpa1b2c3d4") == fp("missing /tmp/tmpz9y8x7w6")
    assert fp("missing /tmp/x/Race1") != fp("missing /tmp/x/Race2")
    assert fp("quota 10 GB exceeded", "job") != fp("quota 20 GB exceeded", "job")


def test_ledger_append_after_partial_line_starts_on_new_line(tmp_path):
    """Astra r4：磁碟滿留低半行，補寫唔可以接落殘行。"""
    import json as _json
    import self_repair as sr
    obj = sr.SelfRepair.__new__(sr.SelfRepair)
    obj.control = tmp_path
    path = tmp_path / "self_repair_incidents.jsonl"
    path.write_bytes(b'{"event_id": "a", "event": "act')   # 半行
    obj._write_ledger_record({"event_id": "b", "event": "resolved"})
    lines = path.read_text().splitlines()
    assert _json.loads(lines[-1]) == {"event_id": "b", "event": "resolved"}
    assert len(lines) == 2


def test_saved_candidate_is_checked_from_live_sweep(tmp_path):
    from datetime import timedelta
    shared = Path(__file__).resolve().parents[2] / 'skills/shared_wong_choi'
    sys.path.insert(0, str(shared))
    import self_repair_worker as worker
    control = tmp_path / 'control'
    root = control / 'self_repair'
    saved = datetime.fromtimestamp(NOW, timezone.utc) - timedelta(hours=1)
    cause = {'label': TICK, 'state': 'failed', 'exit': 1, 'error': 'ValueError'}
    fp = worker.fingerprint({'cause': cause})
    incident = '2026-12-15-' + fp[:20]
    worker.atomic_json(root / 'ready' / (incident + '.json'),
                       {'incident_id': incident, 'fingerprint': fp, 'label': TICK, 'status': 'ready'})
    worker.mark_saved(incident, 'a' * 40, saved, control=control)
    system = FakeSystem(tmp_path, {})
    system.jsons['packet'] = {'cause': cause, 'at': datetime.fromtimestamp(NOW, timezone.utc).isoformat()}
    repair = sr.SelfRepair(system, dry_run=False, now=NOW, control=control, freshness=lambda *args: {})
    repair.report.unknown.append({'label': TICK, 'bundle': 'packet'})
    repair.check_saved_candidates()
    record = json.loads((root / 'ready' / (incident + '.json')).read_text())
    assert record['status'] == 'regressed' and record['regression_notified']
    repair.check_saved_candidates()
    assert len(system.telegrams) == 1


def test_tennis_interrupted_exit_changes_do_not_repeat_alert():
    label = 'tennis-wong-choi.night'
    def fp(message, exit_code):
        return sr.SelfRepair._alert_details({'label': label, 'cause': {'state': 'interrupted', 'message': message, 'exit': exit_code}})[1]
    assert fp('夜班開始咗 5.0 個鐘都冇完成紀錄，當中斷或者卡死', 0) == fp('夜班開始咗但冇完成紀錄，行程已經唔喺度，當中斷', 1) == fp('夜班開始咗但冇完成紀錄，行程已經唔喺度，當中斷', None)
