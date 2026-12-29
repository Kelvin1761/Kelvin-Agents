"""自動維修第二層（Hydrogen 診斷 → Python 核證據 → 分流 Opus）。唔會真叫 AI。"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))

import self_repair_triage as T  # noqa: E402


def test_running_evidence_checks_pid_and_reboot_before_pid(tmp_path):
    from datetime import datetime
    from types import SimpleNamespace
    started = datetime.fromisoformat("2026-12-15T00:25:16+11:00").timestamp()
    calls = []
    system = SimpleNamespace(pid_alive=lambda pid: calls.append(pid) or True,
                             process_start_token=lambda pid: "start-1",
                             file_in_use=lambda path: False)
    manifest = {"state": "running", "started_at": "2026-12-15T00:25:16+11:00", "pid": 123, "process_start_token": "start-1"}
    assert T.running_evidence(manifest, tmp_path, system, started - 60) == "pid_alive"
    assert calls == [123]
    calls.clear()
    assert T.running_evidence(manifest, tmp_path, system, started + 60) == "interrupted_by_reboot"
    assert not calls  # a recycled PID after a reboot cannot keep the old run alive
    system.process_start_token = lambda pid: "old-process"
    assert T.running_evidence(manifest, tmp_path, system, started - 60) == "unknown"
    assert T.running_evidence(manifest, tmp_path, system, None) == "unknown"


def test_legacy_manual_run_uses_exact_identity_lock(tmp_path):
    import hashlib
    from types import SimpleNamespace
    key = "wc:au:run:2026-12-14:evening:22%3A00"
    lock = tmp_path / "locks" / (hashlib.sha256(key.encode()).hexdigest() + ".lock")
    system = SimpleNamespace(file_in_use=lambda path: path == lock)
    data = {"state": "running", "started_at": "2026-12-14T13:25:16+00:00",
            "idempotency_key": key}
    assert T.running_evidence(data, tmp_path, system, None) == "identity_lock_in_use"
    assert T.running_evidence(dict(data, idempotency_key="different"), tmp_path, system, None) == "unknown"
    assert T.running_evidence(dict(data, completed_at="2026-12-14T14:00:00+00:00"), tmp_path, system, None) == "unknown"


def test_boot_time_requires_valid_sysctl_output():
    from types import SimpleNamespace
    assert T.boot_time(lambda *a, **k: SimpleNamespace(returncode=0, stdout="{ sec = 1760000000, usec = 0 }")) == 1760000000
    assert T.boot_time(lambda *a, **k: SimpleNamespace(returncode=1, stdout="{ sec = 1760000000 }")) is None
    assert T.boot_time(lambda *a, **k: SimpleNamespace(returncode=0, stdout="invalid")) is None


def _wt(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.py").write_text("\n".join(f"line {i}" for i in range(10)), encoding="utf-8")
    return tmp_path


def test_evidence_must_point_at_real_lines(tmp_path):
    wt = _wt(tmp_path)
    ok, bad = T.check_evidence(["a/x.py:3 — 呢度", "a/x.py:99 — 行號超出", "nope.py:1", "冇路徑", "../../etc/passwd:1"], wt)
    assert ok == ["a/x.py:3 — 呢度"] and len(bad) == 4


def test_routing():
    good = {"fix_size": "small", "confidence": "high", "escalate": False, "fix_draft": "改 x"}
    assert T.route(good, ["a/x.py:3"]) == "opus_review"
    assert T.route(good, []) == "opus_handle"                                   # 證據對唔上
    assert T.route(good, ["a/x.py:3"], ["made/up.py:9"]) == "opus_handle"       # 有一條假證據都唔得
    assert T.route(dict(good, confidence="medium"), ["e"]) == "opus_handle"
    assert T.route(dict(good, fix_size="large"), ["e"]) == "opus_handle"
    assert T.route(dict(good, escalate=True), ["e"]) == "opus_handle"
    assert T.route(dict(good, fix_draft=""), ["e"]) == "opus_handle"
    assert T.route(None, []) == "opus_handle"


def test_main_writes_outputs_without_telegram(tmp_path, monkeypatch):
    (tmp_path / "wt").mkdir()
    wt = _wt(tmp_path / "wt")
    bundle = tmp_path / "self_repair/day/job.json"
    bundle.parent.mkdir(parents=True)
    bundle.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(T, "ask_ai", lambda *a, **k: ({"cause": "鎖撞", "evidence": ["a/x.py:2"], "confidence": "high",
                                                      "fix_size": "small", "fix_draft": "加等鎖", "escalate": False}, "", "Hydrogen"))
    assert T.main(["--bundle", str(bundle), "--label", "x.job", "--worktree", str(wt), "--no-telegram"]) == 0
    tri = json.loads(bundle.with_suffix(".triage.json").read_text())
    assert tri["decision"] == "opus_review" and tri["checked_by"] == "Hydrogen"
    md = bundle.with_suffix(".diagnosis.md").read_text()
    assert "鎖撞" in md and "未套用" in md
    inbox = tmp_path / "self_repair/opus_inbox.jsonl"
    row = json.loads(inbox.read_text())
    assert row["status"] == "open" and row["cause"] == "鎖撞"


def test_opus_inbox_boundary_retry_and_closed_items(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    monkeypatch.syspath_prepend(str(HERE.parents[2] / 'skills'))
    from shared_wong_choi import opus_inbox

    start = datetime(2026, 12, 28, tzinfo=timezone.utc)
    path = tmp_path / 'self_repair/opus_inbox.jsonl'
    for ident in ('job-a', 'job-a', 'job-b'):
        opus_inbox.put(tmp_path, ident, ident, '故障', '/fixture/diagnosis.md', start)
    calls = []
    def send(line):
        calls.append(line)
        return len(calls) > 1
    opus_inbox.follow_up(tmp_path, start + timedelta(hours=24, seconds=-1), send, resolved={'job-b'})
    assert not calls
    for hour in (24, 24, 25, 72):
        opus_inbox.follow_up(tmp_path, start + timedelta(hours=hour), send)
    assert len(calls) == 2 and calls[0] == calls[1] and 'job-a' in calls[0] and '\n' not in calls[0]
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    assert [(r['id'], r['status']) for r in rows] == [('job-a', 'open'), ('job-b', 'resolved')]
    assert rows[0]['reminded_at'] and 'reminded_at' not in rows[1]


def test_processed_opus_item_after_long_pause_is_not_reminded(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    monkeypatch.syspath_prepend(str(HERE.parents[2] / 'skills'))
    from shared_wong_choi import opus_inbox
    at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    opus_inbox.put(tmp_path, 'work', 'job-a', '故障', '/fixture/diagnosis.md', at)
    done = tmp_path / 'self_repair/no_fix/2026-12-01-job-a.json'
    done.parent.mkdir()
    done.write_text(json.dumps({'incident_id': done.stem, 'status': 'no_fix', 'opus_id': 'work'}))
    calls = []
    opus_inbox.follow_up(tmp_path, at + timedelta(days=12), lambda line: calls.append(line) or True)
    assert not calls
    assert json.loads((tmp_path / 'self_repair/opus_inbox.jsonl').read_text())['status'] == 'resolved'


def test_corrupt_inbox_line_does_not_break_follow_up(tmp_path, monkeypatch):
    # 覆核乙：壞行唔 raise、唔改寫檔案；下次 put 會將壞行抄去 .corrupt。
    from datetime import datetime, timedelta, timezone
    monkeypatch.syspath_prepend(str(HERE.parents[2] / 'skills'))
    from shared_wong_choi import opus_inbox
    at = datetime(2026, 12, 1, tzinfo=timezone.utc)
    opus_inbox.put(tmp_path, 'job-a', 'job-a', '故障', '/fixture/diagnosis.md', at)
    path = tmp_path / 'self_repair/opus_inbox.jsonl'
    path.write_text(path.read_text() + '{bad\n')
    before = path.read_bytes()
    calls = []
    opus_inbox.follow_up(tmp_path, at + timedelta(days=2), lambda line: calls.append(line) or True)
    assert not calls and path.read_bytes() == before


def test_luna_fallback_uses_codex_provider(monkeypatch, tmp_path):
    calls = []

    class P:
        returncode, stdout, stderr = 1, "", "fail"
    monkeypatch.setattr(T.subprocess, "run", lambda cmd, **k: calls.append(cmd) or P())
    b = tmp_path / "b.json"
    b.write_text("{}")
    T.ask_ai("x", b, tmp_path)
    assert calls[1][calls[1].index("--provider") + 1] == "codex" and "--provider" not in calls[0]


def test_known_cases_and_latest_section():
    import self_repair as sr
    au = {"state": "partial", "operations": [{"detail": {"steps": [{"detail": "下一次排程會接住做"}]}}]}
    assert T.known_cause(au)[0] == "benign"
    log = "== 2026-11-29 04:00:00 offsite backup\nzstd: command not found\n== 2026-12-04 04:00:00 offsite backup\ngoogleapi: Error 403 storageQuotaExceeded"
    current = sr.last_log_section(log)
    assert "zstd" not in current
    assert T.known_cause(None, current)[0] == "kelvin"
    assert "zstd" in T.known_cause(None, "zstd: command not found")[1]


def test_terminated_calendar_and_repeated_slots(tmp_path):
    import plistlib
    from datetime import datetime
    plist = tmp_path / "job.plist"
    plist.write_bytes(plistlib.dumps({"StartCalendarInterval": {"Hour": 18, "Minute": 0}}))
    current = {"started_at": "2026-12-03T18:00:00+11:00", "target_date": "2026-12-03", "scheduled_slot": "18:00", "errors": ["SchedulerTerminated: scheduler received SIGTERM"]}
    now = datetime.fromisoformat("2026-12-04T09:53:00+11:00").timestamp()
    # Match the host timezone regardless of the test runner's timezone.
    local_hour = datetime.fromtimestamp(datetime.fromisoformat("2026-12-04T18:00:00+11:00").timestamp()).hour
    plist.write_bytes(plistlib.dumps({"StartCalendarInterval": {"Hour": local_hour, "Minute": 0}}))
    assert T.termination_benign(current, plist, [str(tmp_path / "*.json")], now, 28)
    old = dict(current, started_at="2026-12-02T18:00:00+11:00", target_date="2026-12-02")
    (tmp_path / "old.json").write_text(json.dumps(old))
    assert not T.termination_benign(current, plist, [str(tmp_path / "*.json")], now, 28)


def test_terra_fallback_is_read_only(monkeypatch, tmp_path):
    import codex_delegate
    calls = []
    class P:
        returncode, stdout, stderr = 1, "", "unavailable"
    monkeypatch.setattr(T.subprocess, "run", lambda cmd, **kwargs: calls.append(cmd) or P())
    bundle = tmp_path / "bundle.json"
    bundle.write_text("{}")
    T.ask_ai("test", bundle, tmp_path)
    assert "analyze" in calls[1]
    assert codex_delegate.ROLES["analyze"][2] == "read-only"
    assert calls[1][calls[1].index("--provider") + 1] == "codex"
    assert calls[1][calls[1].index("--effort") + 1] == "low"
    assert "quick" in calls[2] and calls[2][calls[2].index("--provider") + 1] == "codex"


def test_later_success_any_mode(tmp_path):
    partial = {"domain": "au", "completed_at": "2026-12-03T01:17:04+00:00"}
    path = tmp_path / "au/2026-12-03/evening/18%3A00/attempt-1.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"domain": "au", "state": "succeeded", "completed_at": "2026-12-03T08:00:00+00:00"}))
    assert not T.later_success(partial, tmp_path)
    path.write_text(json.dumps({"domain": "au", "state": "failed", "completed_at": "2026-12-03T08:00:00+00:00"}))
    assert not T.later_success(partial, tmp_path)


def test_codex_grunt_sandbox_is_read_only(tmp_path):
    import codex_delegate
    command = codex_delegate.build_command("grunt", tmp_path, tmp_path / "out", model="terra", read_only=True)
    assert command[command.index("-s") + 1] == "read-only"
    assert "--add-dir" not in command


def test_offsite_records_success_and_failure(tmp_path, monkeypatch):
    import offsite_backup as ob
    import pytest
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    monkeypatch.setattr(ob, "backend_for", lambda _: object())
    class Lock:
        def close(self):
            pass
    monkeypatch.setattr(ob, "_lock", lambda: Lock())
    monkeypatch.setattr(ob, "_run_locked", lambda *args: {"failed_groups": []})
    ob.cmd_run(cfg={"backend": "local"})
    def fail(*args):
        raise ob.BackupError("storageQuotaExceeded")
    monkeypatch.setattr(ob, "_run_locked", fail)
    with pytest.raises(ob.BackupError):
        ob.cmd_run(cfg={"backend": "local"})
    records = sorted(tmp_path.glob("runs/central/*/offsite-backup/attempt-*.json"))
    assert len(records) == 2
    success, failure = [json.loads(path.read_text()) for path in records]
    assert success["status"] == "ok" and success["completed_at"] and isinstance(success["pid"], int)
    assert failure["status"] == "failed" and failure["error_class"] == "storageQuotaExceeded"


def test_verify_pending_does_not_treat_terminated_run_as_benign_verified(tmp_path):
    from datetime import datetime
    import self_repair as sr

    label = "tennis-wong-choi.daily"
    manifest = tmp_path / "attempt-1.json"
    manifest.write_text(json.dumps({
        "started_at": "2026-12-03T18:00:00+11:00",
        "completed_at": "2026-12-03T18:05:00+11:00",
        "target_date": "2026-12-03",
        "scheduled_slot": "18:00",
        "errors": ["SchedulerTerminated: scheduler received SIGTERM"],
    }), encoding="utf-8")
    now = datetime.fromisoformat("2026-12-04T09:53:00+11:00").timestamp()

    class StubSys:
        def installed_plists(self):
            return {}

        def read_json(self, path):
            return json.loads(Path(path).read_text(encoding="utf-8"))

        def commit_deployed(self, _commit):
            return True

        def _run(self, *_args, **_kwargs):
            return (0, "")

    repair = sr.SelfRepair(system=StubSys(), dry_run=True, now=now, control=tmp_path)
    repair.state["pending_verification"][label] = {
        "commit": "abcdef1234567",
        "since": "2026-12-03T10:00:00+11:00",
        "deployed_at": "2026-12-03T17:00:00+11:00",
    }
    repair._pending_probe[label] = (
        "running",
        {"running": False, "last_exit": 1},
        {
            "state": "failed",
            "fresh": True,
            "fresh_manifest": True,
            "current_run_evidence": True,
            "manifest_path": str(manifest),
            "started_at": "2026-12-03T18:00:00+11:00",
            "completed_at": "2026-12-03T18:05:00+11:00",
            "max_age_hours": 28,
        },
    )
    repair.check_verifications()
    assert any(ev.get("kind") == "fail" for ev in repair.state.get("verification_outbox") or [])


def test_publication_rejected_not_benign_and_mode_isolated(tmp_path):
    au_rejected = {
        "state": "partial",
        "domain": "au",
        "mode": "morning",
        "completed_at": "2026-12-03T01:17:04+00:00",
        "operations": [{"detail": {"steps": [{"reasons": ["publication_rejected"], "detail": "下一次排程會接住做"}]}}],
    }
    assert T.known_cause(au_rejected) is None
    path = tmp_path / "au/2026-12-03/evening/22%3A00/attempt-1.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"domain": "au", "mode": "evening", "state": "succeeded", "completed_at": "2026-12-03T08:00:00+00:00"}))
    au_morning_partial = {"domain": "au", "mode": "morning", "completed_at": "2026-12-03T01:17:04+00:00"}
    assert not T.later_success(au_morning_partial, tmp_path)
    assert not T.later_success(au_rejected, tmp_path)


def test_running_state_with_nonzero_exit_not_healed(monkeypatch):
    import job_freshness as jf
    monkeypatch.setattr(jf, "check", lambda *_args: {
        "label": "central-wong-choi.offsite-backup",
        "registered": True,
        "fresh": True,
        "age_hours": 0.5,
        "max_age_hours": 30,
        "state": "running",
        "current_run_evidence": True,
        "benign": None,
        "skipped_locked": False,
        "pending_first_run": False,
    })
    level, msg = jf.classify("central-wong-choi.offsite-backup", 2)
    assert level == "warn" and "冇 run 狀態可以證明已自癒" in msg


def test_last_log_section_ignores_old_header_before_completed_at():
    import self_repair as sr
    log = "== 2026-11-29 04:00:00 offsite backup\ngoogleapi: Error 403 storageQuotaExceeded\n"
    manifest = {"completed_at": "2026-12-04T04:00:00+11:00"}
    section = sr.last_log_section(log, manifest)
    assert "storageQuotaExceeded" not in section
    # Historical manifest missing completed_at also must not replay an old section.
    assert "storageQuotaExceeded" not in sr.last_log_section(log, {"started_at": "2026-11-29T04:00:00+11:00"})


def test_later_success_handles_running_null_and_blocks_cross_day(tmp_path):
    running = tmp_path / "au/2026-12-03/morning/10%3A00/attempt-1.json"
    running.parent.mkdir(parents=True)
    running.write_text(json.dumps({"domain": "au", "mode": "morning", "state": "running", "completed_at": None}))
    next_day = tmp_path / "au/2026-12-04/morning/10%3A00/attempt-1.json"
    next_day.parent.mkdir(parents=True)
    next_day.write_text(json.dumps({
        "domain": "au",
        "mode": "morning",
        "state": "succeeded",
        "completed_at": "2026-12-04T00:00:00+00:00",
    }))
    partial = {
        "domain": "au",
        "mode": "morning",
        "idempotency_key": "wc:au:run:2026-12-03:morning:10%3A00",
        "completed_at": "2026-12-03T01:17:04+00:00",
    }
    assert not T.later_success(partial, tmp_path)


def test_self_repair_does_not_resolve_sigkill_running_leftover(tmp_path, monkeypatch):
    import job_freshness as jf
    import self_repair as sr

    label = "central-wong-choi.offsite-backup"
    plist = tmp_path / f"{sr.PREFIX}{label}.plist"
    plist.write_bytes(b"bplist")
    manifest = tmp_path / "backup.json"
    manifest.write_text(json.dumps({"started_at": "2026-12-04T04:00:00+11:00", "completed_at": None}), encoding="utf-8")

    class StubSys:
        def installed_plists(self):
            return {label: plist}

        def disabled_labels(self):
            return set()

        def paused_labels(self):
            return set()

        def ignore_labels(self):
            return set()

        def file_in_use(self, _p):
            return False

        def launchctl_print(self, _lbl):
            return ("loaded", {"loaded": True, "running": False, "last_exit": 137})

        def newest_output(self, _globs):
            return (0.0, str(manifest))

        def read_json(self, path):
            return json.loads(Path(path).read_text(encoding="utf-8"))

        def tail(self, *_args):
            return ""

        def mtime(self, *_args):
            return None

    repair = sr.SelfRepair(system=StubSys(), dry_run=True, now=1_700_000_000.0, control=tmp_path)
    repair.state["incident_first_seen"][label] = "2026-12-04T04:05:00+11:00"
    monkeypatch.setattr(repair, "freshness", lambda *_a: {
        "state": "running",
        "fresh": True,
        "current_run_evidence": True,
        "manifest_path": str(manifest),
        "started_at": "2026-12-04T04:00:00+11:00",
        "completed_at": None,
    })
    repair.check_jobs()
    assert label in repair.state["incident_first_seen"]
    assert any(u["label"] == label for u in repair.report.unknown)


def test_historical_unknown_ignores_old_quota_when_manifest_missing_completed_at(tmp_path):
    import self_repair as sr

    label = "central-wong-choi.offsite-backup"
    plist = tmp_path / f"{sr.PREFIX}{label}.plist"
    err = tmp_path / "offsite.err.log"
    err.write_text("== 2026-11-29 04:00:00 offsite backup\ngoogleapi: Error 403 storageQuotaExceeded\n", encoding="utf-8")
    manifest = tmp_path / "backup.json"
    manifest.write_text(json.dumps({"started_at": "2026-11-29T04:00:00+11:00", "completed_at": None}), encoding="utf-8")
    import plistlib
    plist.write_bytes(plistlib.dumps({"StandardErrorPath": str(err)}))

    class StubSys:
        def newest_output(self, _globs):
            return (0.0, str(manifest))

        def read_json(self, path):
            return json.loads(Path(path).read_text(encoding="utf-8"))

        def tail(self, p, *_args):
            return Path(p).read_text(encoding="utf-8") if Path(p).exists() else ""

        def mtime(self, *_args):
            return None

    repair = sr.SelfRepair(system=StubSys(), dry_run=True, now=1_700_000_000.0, control=tmp_path)
    repair._unknown(
        label, plist, {"running": False, "last_exit": 1},
        {"state": "stale", "fresh": False, "current_run_evidence": False, "manifest_path": str(manifest)},
        "輸出過期",
    )
    assert repair.report.unknown[-1]["bucket"] == "opus"


def test_sigkill_without_last_exit_does_not_resolve_running_leftover(tmp_path, monkeypatch):
    import self_repair as sr

    parsed = sr.parse_launchctl_print("state = waiting\nlast terminating signal = Killed: 9\n")
    assert parsed["last_exit"] is None and parsed["last_signal"] == "Killed: 9" and not parsed["running"]

    label = "central-wong-choi.offsite-backup"
    plist = tmp_path / f"{sr.PREFIX}{label}.plist"
    plist.write_bytes(b"bplist")
    manifest = tmp_path / "backup.json"
    manifest.write_text(json.dumps({"started_at": "2026-12-04T04:00:00+11:00", "completed_at": None}), encoding="utf-8")

    class StubSys:
        def installed_plists(self):
            return {label: plist}

        def disabled_labels(self):
            return set()

        def paused_labels(self):
            return set()

        def ignore_labels(self):
            return set()

        def file_in_use(self, _p):
            return False

        def launchctl_print(self, _lbl):
            return ("loaded", parsed)

        def newest_output(self, _globs):
            return (0.0, str(manifest))

        def read_json(self, path):
            return json.loads(Path(path).read_text(encoding="utf-8"))

        def tail(self, *_args):
            return ""

        def mtime(self, *_args):
            return None

    repair = sr.SelfRepair(system=StubSys(), dry_run=True, now=1_700_000_000.0, control=tmp_path)
    repair.state["incident_first_seen"][label] = "2026-12-04T04:05:00+11:00"
    monkeypatch.setattr(repair, "freshness", lambda *_a: {
        "state": "running",
        "fresh": True,
        "current_run_evidence": True,
        "manifest_path": str(manifest),
        "started_at": "2026-12-04T04:00:00+11:00",
        "completed_at": None,
    })
    repair.check_jobs()
    assert label in repair.state["incident_first_seen"]
    assert any(u["label"] == label for u in repair.report.unknown)


def test_later_success_uses_manifest_path_day_for_midnight_crossing(tmp_path):
    partial_path = tmp_path / "au/2026-12-03/evening/23%3A55/attempt-1.json"
    partial_path.parent.mkdir(parents=True)
    partial = {
        "domain": "au",
        "mode": "evening",
        "state": "partial",
        "completed_at": "2026-12-04T00:05:00+00:00",
    }
    partial_path.write_text(json.dumps(partial))
    next_day = tmp_path / "au/2026-12-04/evening/22%3A00/attempt-1.json"
    next_day.parent.mkdir(parents=True)
    next_day.write_text(json.dumps({
        "domain": "au",
        "mode": "evening",
        "state": "succeeded",
        "completed_at": "2026-12-04T12:00:00+00:00",
    }))
    assert not T.later_success(partial, tmp_path, manifest_path=partial_path)
    same_day = tmp_path / "au/2026-12-03/evening/catchup/attempt-1.json"
    same_day.parent.mkdir(parents=True)
    same_day.write_text(json.dumps({
        "domain": "au",
        "mode": "evening",
        "state": "succeeded",
        "completed_at": "2026-12-04T01:00:00+00:00",
    }))
    assert T.later_success(partial, tmp_path, manifest_path=partial_path)


def test_historical_unknown_preserves_rclone_slash_timestamp_for_quota(tmp_path):
    import plistlib
    import self_repair as sr

    label = "central-wong-choi.offsite-backup"
    plist = tmp_path / f"{sr.PREFIX}{label}.plist"
    err = tmp_path / "offsite.err.log"
    err_body = (
        "2026/12/04 02:50:00 ERROR : stale earlier error\n"
        "2026/12/04 04:01:02 ERROR : archive.tar.zst: Failed to copy: googleapi: Error 403: storageQuotaExceeded\n"
        "2026/12/04 04:01:05 ERROR : Attempt 3/3 failed with 1 errors\n"
    )
    err.write_text(err_body, encoding="utf-8")
    start_iso = sr.datetime(2026, 12, 4, 2, 0, 0).astimezone().isoformat()
    completed_iso = sr.datetime(2026, 12, 4, 3, 0, 0).astimezone().isoformat()
    manifest = tmp_path / "backup.json"
    manifest.write_text(json.dumps({"started_at": start_iso, "completed_at": completed_iso}), encoding="utf-8")
    plist.write_bytes(plistlib.dumps({"StandardErrorPath": str(err)}))

    section = sr.last_log_section(
        err_body, {"completed_at": completed_iso}
    )
    assert "storageQuotaExceeded" in section
    assert "Attempt 3/3 failed" in section
    assert "stale earlier error" not in section

    class StubSys:
        def newest_output(self, _globs):
            return (0.0, str(manifest))

        def read_json(self, path):
            return json.loads(Path(path).read_text(encoding="utf-8"))

        def tail(self, p, *_args):
            return Path(p).read_text(encoding="utf-8") if Path(p).exists() else ""

        def mtime(self, *_args):
            return None

    repair = sr.SelfRepair(system=StubSys(), dry_run=True, now=1_700_000_000.0, control=tmp_path)
    repair._unknown(
        label, plist, {"running": False, "last_exit": 1},
        {"state": "stale", "fresh": False, "current_run_evidence": False, "manifest_path": str(manifest)},
        "輸出過期",
    )
    assert repair.report.unknown[-1]["bucket"] == "kelvin"


def test_historical_pure_log_job_uses_approx_end_cutoff_for_quota(tmp_path):
    import plistlib
    import self_repair as sr

    label = "central-wong-choi.pure-log-job"
    plist = tmp_path / f"{sr.PREFIX}{label}.plist"
    err = tmp_path / "pure.err.log"
    log_out = tmp_path / "pure.log"
    approx_dt = sr.datetime(2026, 12, 4, 3, 0, 0).astimezone()
    approx_ts = approx_dt.timestamp()
    log_out.write_text("ok\n", encoding="utf-8")
    err.write_text(
        "2026/12/04 02:50:00 ERROR : old stale line\n"
        "2026/12/04 04:01:02 ERROR : upload failed: googleapi: Error 403: storageQuotaExceeded\n"
        "2026/12/04 04:01:05 ERROR : Attempt 3/3 failed with 1 errors\n",
        encoding="utf-8",
    )
    plist.write_bytes(plistlib.dumps({"StandardErrorPath": str(err)}))

    class StubSys:
        def newest_output(self, _globs):
            return (approx_ts, str(log_out))

        def tail(self, p, *_args):
            return Path(p).read_text(encoding="utf-8") if Path(p).exists() else ""

        def mtime(self, *_args):
            return None

    repair = sr.SelfRepair(system=StubSys(), dry_run=True, now=1_700_000_000.0, control=tmp_path)
    repair._unknown(
        label, plist, {"running": False, "last_exit": 1},
        {"state": "stale", "fresh": False, "current_run_evidence": False},
        "輸出過期",
    )
    assert repair.report.unknown[-1]["bucket"] == "kelvin"


def test_triage_order_stops_on_success(monkeypatch, tmp_path):
    import codex_delegate
    from types import SimpleNamespace
    calls = []
    monkeypatch.setattr(codex_delegate, 'automation_order', lambda xs: ['agy_sonnet', 'hydrogen'] + [x for x in xs if x not in ('agy_sonnet', 'hydrogen')])
    def run(cmd, **kwargs):
        calls.append(cmd[3])
        Path(cmd[cmd.index('--out') + 1]).write_text('{"cause":"ok"}')
        return SimpleNamespace(returncode=0, stdout='', stderr='')
    monkeypatch.setattr(T.subprocess, 'run', run)
    bundle = tmp_path / 'bundle'; bundle.write_text('{}')
    data, err, who = T.ask_ai('x', bundle, tmp_path)
    assert data['cause'] == 'ok' and not err and who == 'agy_sonnet' and calls == ['agy_sonnet']


class RemovableWorktreeTest(unittest.TestCase):
    def _repo(self, tmp):
        import subprocess
        repo = Path(tmp) / "repo"
        repo.mkdir()
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
        run = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, env=env)
        run("init", "-q"); (repo / "f").write_text("x"); run("add", "f"); run("commit", "-qm", "x")
        return repo, run

    def test_wrong_path_rejected(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            other = Path(tmp) / "repo" / ".claude" / "worktrees" / "someone-else"
            other.mkdir(parents=True)
            self.assertEqual(T.removable_self_repair_worktree(other), "not_self_repair_path")

    def test_detached_without_owner_record_kept(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            repo, run = self._repo(tmp)
            wt = repo / ".claude" / "worktrees" / "self-repair-job-1"
            run("worktree", "add", "-q", "--detach", str(wt), "HEAD")
            self.assertEqual(T.removable_self_repair_worktree(wt), "no_matching_owner_record")
            T.worktree_owner_path(wt).write_text("{}")
            self.assertEqual(T.removable_self_repair_worktree(wt), "no_matching_owner_record")
            T.write_owner_record(wt, "job", 0)
            self.assertIsNone(T.removable_self_repair_worktree(wt))
            # 舊紀錄留低、同一路徑重開新樹（git 可能重用同一個管理目錄名）→ 冇 token，唔刪
            run("worktree", "remove", "--force", str(wt))
            run("worktree", "add", "-q", "--detach", str(wt), "HEAD")
            self.assertEqual(T.removable_self_repair_worktree(wt), "no_matching_owner_record")

    def test_branch_worktree_kept_even_with_owner_record(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            repo, run = self._repo(tmp)
            wt = repo / ".claude" / "worktrees" / "self-repair-someone"
            run("worktree", "add", "-q", "-b", "work", str(wt), "HEAD")
            T.write_owner_record(wt, "job", 0)
            self.assertEqual(T.removable_self_repair_worktree(wt), "not_detached")


def test_main_skips_when_worktree_parent_missing(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(T, "ask_ai", lambda *a, **k: called.append(1) or (None, "", ""))
    bundle = tmp_path / "job.json"
    bundle.write_text("{}", encoding="utf-8")
    wt = tmp_path / "gone" / "self-repair-x"
    assert T.main(["--bundle", str(bundle), "--label", "x.job", "--worktree", str(wt), "--no-telegram"]) == 2
    assert not called


def test_new_attempt_lock_precedes_reboot_and_old_pid_cannot_mask_failure(tmp_path):
    from datetime import datetime
    from types import SimpleNamespace
    started = datetime.fromisoformat('2026-12-15T00:25:16+11:00').timestamp()
    manifest = {'state': 'running', 'started_at': '2026-12-15T00:25:16+11:00',
                'idempotency_key': 'wc:au:run', 'pid': 123, 'process_start_token': 'new'}
    system = SimpleNamespace(file_in_use=lambda path: True, pid_alive=lambda pid: True,
                             process_start_token=lambda pid: 'old')
    assert T.running_evidence(manifest, tmp_path, system, started + 60) == 'identity_lock_in_use'
    system.file_in_use = lambda path: False
    assert T.running_evidence(manifest, tmp_path, system, started + 60) == 'interrupted_by_reboot'
    assert T.running_evidence(manifest, tmp_path, system, started - 60) == 'unknown'
    del manifest['process_start_token']
    assert T.running_evidence(manifest, tmp_path, system, started - 60) == 'unknown'


def test_running_job_with_previous_exit_and_unmatched_stderr_is_not_alarmed(tmp_path, monkeypatch):
    import self_repair as sr

    label = "central-wong-choi.offsite-backup"
    plist = tmp_path / f"{sr.PREFIX}{label}.plist"
    plist.write_bytes(b"bplist")
    manifest = tmp_path / "attempt-1.json"
    manifest.write_text(json.dumps({
        "state": "running",
        "status": "running",
        "started_at": "2026-12-23T04:00:05+11:00",
        "pid": 88068,
    }), encoding="utf-8")

    class StubSys:
        def __init__(self, running: bool):
            self.running = running

        def installed_plists(self):
            return {label: plist}

        def disabled_labels(self):
            return set()

        def paused_labels(self):
            return set()

        def ignore_labels(self):
            return set()

        def file_in_use(self, _p):
            return False

        def launchctl_print(self, _lbl):
            return ("loaded", {
                "loaded": True,
                "state": "running" if self.running else "not running",
                "pid": 88066 if self.running else None,
                "last_exit": 2,
                "last_signal": None,
                "running": self.running,
            })

        def newest_output(self, _globs):
            return (0.0, str(manifest))

        def read_json(self, path):
            return json.loads(Path(path).read_text(encoding="utf-8"))

        def tail(self, *_args):
            return ""

        def mtime(self, *_args):
            return None

    fresh = {
        "label": label,
        "state": "running",
        "fresh": True,
        "fresh_manifest": True,
        "current_run_evidence": False,
        "manifest_path": str(manifest),
        "started_at": "2026-12-23T04:00:05+11:00",
        "completed_at": None,
    }
    repair = sr.SelfRepair(system=StubSys(running=True), dry_run=True, now=1_700_000_000.0, control=tmp_path)
    repair.state["incident_first_seen"][label] = "2026-12-22T04:05:00+11:00"
    monkeypatch.setattr(repair, "freshness", lambda *_a: fresh)
    repair.check_jobs()
    assert repair.report.unknown == []
    assert any(s["label"] == label and "進行中" in s["reason"] and "退出碼 2" in s["reason"] for s in repair.report.skipped)
    assert label in repair.state["incident_first_seen"]

    stopped = sr.SelfRepair(system=StubSys(running=False), dry_run=True, now=1_700_000_000.0, control=tmp_path)
    monkeypatch.setattr(stopped, "freshness", lambda *_a: fresh)
    stopped.check_jobs()
    assert any(u["label"] == label for u in stopped.report.unknown)

    # 同一轉跑到過咗期限 = 卡死，要報；舊輸出過期而新一轉啱啱開始就照等
    for state, expected in (("running", True), ("succeeded", False)):
        late = sr.SelfRepair(system=StubSys(running=True), dry_run=True, now=1_700_000_000.0, control=tmp_path)
        monkeypatch.setattr(late, "freshness", lambda *_a, s=state: {**fresh, "fresh": False, "state": s, "age_hours": 31, "max_age_hours": 30})
        late.check_jobs()
        assert any(u["label"] == label for u in late.report.unknown) is expected


def test_later_success_requires_scope_and_matching_slot(tmp_path):
    p = tmp_path / 'au/2026-12-03/evening/slot/attempt-1.json'
    p.parent.mkdir(parents=True)
    success = {'domain': 'au', 'mode': 'evening', 'target_date': '2026-12-03', 'scheduled_slot': '19:00', 'state': 'succeeded', 'completed_at': '2026-12-03T02:00:00+00:00'}
    p.write_text(json.dumps(success))
    partial = dict(success, state='partial', completed_at='2026-12-03T01:00:00+00:00')
    assert T.later_success(partial, tmp_path)
    assert not T.later_success(dict(partial, scheduled_slot='18:00'), tmp_path)
    assert not T.later_success({k:v for k,v in partial.items() if k != 'mode'}, tmp_path)
    assert not T.later_success({k:v for k,v in partial.items() if k != 'target_date'}, tmp_path)
    assert not T.later_success(dict(partial, target_date='2026-12-04'), tmp_path)
    assert T.later_success(partial, tmp_path)  # rechecking is stable


def test_manifest_timestamp_alone_is_not_race_day():
    assert T._manifest_day({'completed_at': '2026-12-03T23:30:00Z'}) is None
    assert T._manifest_day({'target_date': '2026-12-03', 'completed_at': '2026-12-04T01:00:00Z'}) == '2026-12-03'
