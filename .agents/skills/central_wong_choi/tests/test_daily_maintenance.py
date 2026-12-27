from __future__ import annotations

import json
import plistlib
import sys
import subprocess
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = PACKAGE_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from central_daily_maintenance import run_maintenance  # noqa: E402
from shared_wong_choi.artifact_archive import artifact_digest  # noqa: E402
from shared_wong_choi.contracts import Domain  # noqa: E402
from shared_wong_choi.research_review_clock import plan_reviews  # noqa: E402


def test_daily_maintenance_logs_and_notifies_success(tmp_path: Path) -> None:
    sent = []

    def backup(*args, **kwargs):
        return {
            "status": "pass",
            "row_counts": {"bets": 3, "settlements": 2, "audit_log": 4},
            "warm": {"status": "copied_verified"},
            "cold": {"status": "deferred"},
            "sql": {"sha256": "abc123456789ffff"},
        }

    def notify(message: str, **kwargs):
        sent.append((message, kwargs))
        return {"ok": True, "status": "sent"}

    result = run_maintenance(
        tmp_path / "repo",
        tmp_path / "state",
        warm_root=tmp_path / "warm",
        cold_root=None,
        clock=datetime(2026, 8, 28, 1, tzinfo=timezone.utc),
        backup_fn=backup,
        notify_fn=notify,
    )

    assert result["status"] == "succeeded"
    assert Path(result["run_log"]).is_file()
    assert "bets 3" in sent[0][0]
    assert sent[0][1]["audience"] == "primary"


def test_daily_maintenance_skips_verified_same_sydney_day(tmp_path: Path) -> None:
    state = tmp_path / "state"
    snapshot = state / "dashboard_d1" / "snapshots" / "20260828T010000Z"
    snapshot.mkdir(parents=True)
    (snapshot / "manifest.json").write_text(json.dumps({
        "snapshot_at": "2026-08-28T01:00:00+00:00",
        "database": "wongchoi-ledger",
        "sql": {},
        "restore": {"status": "pass", "row_counts": {}},
    }), encoding="utf-8")
    destination = tmp_path / "warm-copy"
    destination.mkdir()
    digest = artifact_digest(destination)
    records = state / "storage" / "catalog" / "records"
    records.mkdir(parents=True)
    (records / "record.json").write_text(json.dumps({
        "artifact_id": "wc-artifact:test",
        "source": str(snapshot),
        "destination": str(destination),
        "source_digest": digest,
        "destination_digest": digest,
    }), encoding="utf-8")

    result = run_maintenance(
        tmp_path / "repo",
        state,
        warm_root=tmp_path / "warm",
        cold_root=None,
        clock=datetime(2026, 8, 28, 4, tzinfo=timezone.utc),
        backup_fn=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must skip")),
        notify=False,
    )

    assert result["status"] == "dormant"
    assert result["reason"] == "today_already_verified"


def test_daily_maintenance_treats_external_tcc_as_deferred_not_failed(
    tmp_path: Path,
) -> None:
    sent = []

    def backup(*_args, **_kwargs):
        return {
            "status": "deferred",
            "row_counts": {"bets": 3},
            "warm": {"status": "deferred", "reason": "Operation not permitted"},
            "cold": {"status": "deferred"},
            "sql": {"sha256": "abc"},
        }

    result = run_maintenance(
        tmp_path / "repo",
        tmp_path / "state",
        warm_root=tmp_path / "external",
        cold_root=None,
        clock=datetime(2026, 8, 28, 2, tzinfo=timezone.utc),
        backup_fn=backup,
        notify_fn=lambda message, **_kwargs: sent.append(message) or {"ok": True},
    )

    assert result["status"] == "deferred"
    assert "本機驗證完成" in sent[0]
    assert "Operation not permitted" in sent[0]


def test_daily_maintenance_notification_failure_preserves_backup_result(
    tmp_path: Path,
) -> None:
    result = run_maintenance(
        tmp_path / "repo",
        tmp_path / "state",
        warm_root=tmp_path / "warm",
        cold_root=None,
        clock=datetime(2026, 8, 28, 3, tzinfo=timezone.utc),
        backup_fn=lambda *_args, **_kwargs: {
            "status": "pass",
            "warm": {"status": "copied_verified"},
            "cold": {"status": "deferred"},
            "row_counts": {},
            "sql": {"sha256": "abc"},
        },
        notify_fn=lambda *_args, **_kwargs: (_ for _ in ()).throw(
            RuntimeError("telegram offline")
        ),
    )

    assert result["status"] == "succeeded"
    assert result["telegram"]["status"] == "failed"
    assert "telegram offline" in result["telegram"]["error"]


def test_daily_maintenance_unexpected_exception_still_logs_and_alerts(
    tmp_path: Path,
) -> None:
    # 2026-12-26 審計 #5：DashboardBackupError 以外嘅例外（例如 snapshots 目錄
    # mkdir 撞 PermissionError）都要留 failed 憑證同發失敗通知。
    sent = []

    def backup(*_args, **_kwargs):
        raise PermissionError("snapshots not writable")

    result = run_maintenance(
        tmp_path / "repo",
        tmp_path / "state",
        warm_root=tmp_path / "warm",
        cold_root=None,
        clock=datetime(2026, 8, 28, 1, tzinfo=timezone.utc),
        backup_fn=backup,
        notify_fn=lambda message, **_kwargs: sent.append(message) or {"ok": True},
    )

    assert result["status"] == "failed"
    assert "PermissionError: snapshots not writable" in result["error"]
    saved = json.loads(Path(result["run_log"]).read_text(encoding="utf-8"))
    assert saved["status"] == "failed"
    assert sent and sent[0].startswith("❌")


def test_launchd_template_is_daily_and_uses_production_wrapper() -> None:
    template = (PACKAGE_ROOT / "launchd" / "com.antigravity.central-wong-choi.durability.plist.template").read_text(encoding="utf-8")
    wrapper = (PACKAGE_ROOT / "scripts" / "run_central_daily_maintenance.sh").read_text(encoding="utf-8")

    schedule = plistlib.loads(template.encode("utf-8"))["StartCalendarInterval"]
    assert schedule == [{"Hour": 3, "Minute": 20}, {"Hour": 5, "Minute": 20}]
    assert "run_central_daily_maintenance.sh" in template
    assert "WC_PRIMARY_REPO_ROOT" in wrapper
    assert "WC_COLD_MIRROR_ROOT" in wrapper


def test_research_review_wrapper_binds_actual_four_locks(tmp_path: Path) -> None:
    capture = tmp_path / "capture.py"
    capture.write_text("import json,sys; print(json.dumps(sys.argv[1:]))")
    # Use a tiny interpreter stand-in, so the wrapper is executed without
    # initialization, touching production state or needing WARM mounted.
    interpreter = tmp_path / "python-stub"
    interpreter.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{capture}" "$@"\n')
    interpreter.chmod(0o700)
    repo = tmp_path / "repo with space"
    repo.mkdir()
    env = dict(os.environ, WC_PRIMARY_REPO_ROOT=str(repo),
               WC_RESEARCH_PYTHON_BIN=str(interpreter),
               WONGCHOI_AU_DATA_ROOT=str(tmp_path / "au"),
               TENNIS_LOG_DIR=str(tmp_path / "tennis logs"))
    completed = subprocess.run(
        ["/bin/zsh", str(SCRIPTS / "run_central_research_review.sh"), "--status"],
        env=env, capture_output=True, text=True, check=True,
    )
    args = json.loads(completed.stdout)
    locks = [args[index + 1] for index, arg in enumerate(args) if arg == "--production-lock"]
    assert locks == [
        str(tmp_path / "au" / ".au_daily_schedule.lock"),
        str(repo / ".agents/skills/hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.lock"),
        str(repo / ".agents/skills/nba/nba_daily_auto/state/nba_daily_schedule.lock"),
        str(tmp_path / "tennis logs" / "tennis_daily_schedule.lock"),
    ]
    assert args[-1] == "--status"


def test_research_review_template_has_daily_schedule_and_fixed_tennis_paths() -> None:
    path = PACKAGE_ROOT / "launchd" / "com.antigravity.central-wong-choi.research-review.plist.template"
    payload = plistlib.loads(path.read_bytes())
    assert payload["StartCalendarInterval"] == [
        {"Hour": 7, "Minute": 10},
        {"Weekday": 1, "Hour": 9, "Minute": 0},
    ]
    assert payload["EnvironmentVariables"]["TENNIS_LOG_DIR"] == "__TENNIS_LOG_DIR__"
    assert payload["ProgramArguments"][0] == "/bin/zsh"
    assert "RunAtLoad" not in payload


@pytest.mark.parametrize("due_utc", [
    "2026-10-04T22:00:00+00:00",
    "2027-04-04T23:00:00+00:00",
])
def test_research_schedule_wakes_at_frozen_weekly_monthly_clock(due_utc: str) -> None:
    due = datetime.fromisoformat(due_utc)
    local_due = due.astimezone(ZoneInfo("Australia/Sydney"))
    path = PACKAGE_ROOT / "launchd" / "com.antigravity.central-wong-choi.research-review.plist.template"
    schedule = plistlib.loads(path.read_bytes())["StartCalendarInterval"]
    slots = schedule if isinstance(schedule, list) else [schedule]
    assert any(
        entry["Hour"] == local_due.hour
        and entry["Minute"] == local_due.minute
        and entry.get("Weekday", local_due.isoweekday()) == local_due.isoweekday()
        for entry in slots
    ), "daily 07:10 alone defers Monday 09:00 reviews until Tuesday"

    options = dict(
        domain=Domain.AU,
        window_start=local_due.replace(hour=7, minute=10),
        ruler_released_at=due - timedelta(days=10),
        ruler_digest="a" * 64,
    )
    assert not plan_reviews(**options, now=due - timedelta(seconds=1))["requests"]
    plan = plan_reviews(**options, now=due)
    assert {item["kind"] for item in plan["requests"]} == {"weekly", "monthly"}
    assert {item["due_at"] for item in plan["requests"]} == {due.isoformat()}
    assert plan["model_promotion_allowed"] is False
    acknowledged = frozenset(item["request_id"] for item in plan["requests"])
    assert not plan_reviews(**options, now=due, completed_request_ids=acknowledged)["requests"]
