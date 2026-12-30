from __future__ import annotations

import hashlib
import json
import os
import pytest
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import hkjc_daily_schedule as schedule  # noqa: E402


def test_stats_rebuild_after_reflector_already_synced(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(schedule.RESULTS_DB_SCRIPTS))
    import hkjc_results_db as db
    root = tmp_path / 'db'
    target = root / 'hkjc results 2026 27' / '2026-12-26' / 'full_day_results.json'
    target.parent.mkdir(parents=True)
    target.write_text('{"1": {}}')
    monkeypatch.setattr(db, 'get_results_database_root', lambda: root)
    monkeypatch.setattr(db, 'sync_meeting_results', lambda _: {'status': 'already_present', 'copied': 0})
    calls = []
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **k: (calls.append(1) or 0, ''))
    monkeypatch.setattr(schedule, 'mirror_results_database', lambda _: {})
    schedule.store_meeting_results(tmp_path)
    assert calls == [1]
    schedule.store_meeting_results(tmp_path)
    assert calls == [1]
    target.write_text('{"1": {}, "2": {}}')
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **k: (calls.append(1) or 1, 'failed'))
    assert schedule.store_meeting_results(tmp_path)['stats']['exit'] == 1
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **k: (calls.append(1) or 0, ''))
    schedule.store_meeting_results(tmp_path)
    assert calls == [1, 1, 1]


def test_health_status_distinguishes_evidence_from_policy_neutral(tmp_path: Path) -> None:
    report = {
        "platform": "hkjc",
        "status": "ok",
        "summary": {
            "races": 9,
            "horses": 108,
            "errors": 0,
            "warnings": 0,
            "average_coverage_pct": 98.65,
            "coverage_metric": "applicable_pre_race_evidence",
            "policy_neutral_features": ["track_going_score"],
        },
    }
    (tmp_path / "Data_Health.json").write_text(json.dumps(report), encoding="utf-8")

    line = schedule.health_status(tmp_path)

    assert "evidence coverage 98.7%" in line
    assert "policy-neutral 場地適性" in line


def test_health_status_marks_old_report_as_legacy_coverage(tmp_path: Path) -> None:
    report = {
        "platform": "hkjc",
        "status": "ok",
        "summary": {
            "races": 9,
            "horses": 108,
            "errors": 0,
            "warnings": 0,
            "average_coverage_pct": 90.43,
        },
    }
    (tmp_path / "Data_Health.json").write_text(json.dumps(report), encoding="utf-8")

    assert "legacy coverage 90.4%" in schedule.health_status(tmp_path)


def test_discovery_deduplicates_and_ignores_past_meetings() -> None:
    page = """
    <a href="?racedate=2026/08/19&amp;Racecourse=HV&amp;RaceNo=1">past</a>
    <a href="?racedate=2026/09/06&amp;Racecourse=ST&amp;RaceNo=1">next</a>
    <a href="?racedate=2026/09/06&Racecourse=ST&RaceNo=2">duplicate</a>
    <a href="?racedate=2026/09/09&Racecourse=HV&RaceNo=1">later</a>
    """
    meetings = schedule.discover_meetings(page, today=date(2026, 8, 20))
    assert [(row["date"], row["venue"]) for row in meetings] == [
        ("2026-09-06", "ShaTin"),
        ("2026-09-09", "HappyValley"),
    ]


CONFIRMED = {"ok": True, "status": "sent", "sent_parts": 1, "total_parts": 1, "sent_targets": 1}
WATCH_MEETING = {"date": "2026-09-06", "venue": "ShaTin", "course": "ST", "url": "fixture"}


@pytest.fixture
def k221_transport(tmp_path, monkeypatch):
    """真 notify_once＋假傳輸（狀態檔放 tmp）；replies 逐次決定結果，用完一律確認送達。"""
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    sent, replies = [], []

    def send(text, **kw):
        sent.append(text)
        return replies.pop(0) if replies else dict(CONFIRMED)
    monkeypatch.setattr(schedule.racing_telegram, "send_message", send)
    return sent, replies


def _watch_twice(tmp_path):
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    assert schedule.run_watch(state, state_path, meeting=WATCH_MEETING) == 0
    assert schedule.run_watch(state, state_path, meeting=WATCH_MEETING) == 0
    return state


def test_watch_notifies_once(tmp_path: Path, k221_transport) -> None:
    sent, _ = k221_transport
    state = _watch_twice(tmp_path)
    assert len(sent) == 1
    # racecard_available 仍然寫：data_health_daily 靠佢認賽日
    assert state["notifications"]["racecard_available"] == "2026-09-06|ShaTin"


def test_watch_unsent_is_retried(tmp_path: Path, k221_transport) -> None:
    # 確定未送出（被拒／停用）→ 唔當已發，下一輪補
    sent, replies = k221_transport
    replies.append({"ok": False, "status": "rejected"})
    _watch_twice(tmp_path)
    assert len(sent) == 2


def test_watch_pending_is_not_resent(tmp_path: Path, k221_transport) -> None:
    sent, replies = k221_transport
    replies.append({"ok": False, "status": "partial_failure", "sent_parts": 1, "total_parts": 2})
    _watch_twice(tmp_path)
    assert len(sent) == 1
    assert schedule.racing_telegram.notice_status("hkjc-racecard:2026-09-06|ShaTin") == "pending"


def test_watch_legacy_marker_counts_as_sent(tmp_path: Path, k221_transport) -> None:
    sent, _ = k221_transport
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    state["notifications"]["racecard_available"] = "2026-09-06|ShaTin"
    assert schedule.run_watch(state, state_path, meeting=WATCH_MEETING) == 0
    assert sent == []


def _foreign_meeting(tmp_path):
    folder = tmp_path / "meeting"
    folder.mkdir()
    (folder / "Race_1_Logic.json").write_text(json.dumps(
        {"horses": {"3": {"horse_name": "外隊馬", "import_category": "VIS"}}}), encoding="utf-8")
    return folder


@pytest.mark.parametrize("first, expected_sends, final", [
    (dict(CONFIRMED), 1, "sent"),
    ({"ok": True, "status": "disabled", "sent_parts": 0}, 2, "sent"),        # 未送出 → 補
    ({"ok": False, "status": "request_failed", "error": "timed out"}, 1, "pending"),  # 不明 → 唔重發
])
def test_foreign_reminder_three_states(tmp_path, k221_transport, first, expected_sends, final) -> None:
    sent, replies = k221_transport
    replies.append(first)
    folder = _foreign_meeting(tmp_path)
    state = {"meetings": {}}
    for _ in range(2):
        schedule.remind_foreign_horses(state, tmp_path / "state.json", "2026-09-06|ShaTin", folder)
    assert len(sent) == expected_sends
    assert schedule.racing_telegram.notice_status("hkjc-foreign-horses:2026-09-06|ShaTin") == final
    assert "foreign_reminded" not in state["meetings"].get("2026-09-06|ShaTin", {})   # 自己嘅標記已刪


def test_foreign_reminder_legacy_marker_counts_as_sent(tmp_path, k221_transport) -> None:
    sent, _ = k221_transport
    state = {"meetings": {"2026-09-06|ShaTin": {"foreign_reminded": True}}}
    schedule.remind_foreign_horses(state, tmp_path / "state.json", "2026-09-06|ShaTin", _foreign_meeting(tmp_path))
    assert sent == []
    assert schedule.racing_telegram.notice_status("hkjc-foreign-horses:2026-09-06|ShaTin") == "sent"


@pytest.mark.parametrize("mode", ["postrace", "watch"])
def test_blocked_fixed_schedule_creates_marker(tmp_path, monkeypatch, mode):
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(schedule, "hk_today", lambda: date(2026, 12, 23))
    monkeypatch.setattr(schedule, "_acquire_lock", lambda *args: None)
    monkeypatch.setattr(schedule, "LOCK_WAIT_SECONDS", 0)
    monkeypatch.setattr(schedule, "notify", lambda *args, **kwargs: pytest.fail("unexpected notification"))
    assert schedule.main(["--mode", mode, "--state-file", str(state_path)]) == schedule.EXIT_OK
    assert len(schedule._fixed_pending(state_path, date(2026, 12, 23))[mode]) == 1


def test_fixed_catchup_deduplicates_retries_and_expires(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    today = date(2026, 12, 23)
    monkeypatch.setattr(schedule, "hk_today", lambda: today)
    for day in (date(2026, 12, 20), today, today):
        schedule._mark_fixed_pending(state_path, "postrace", day)
    schedule._mark_fixed_pending(state_path, "watch", today)
    calls = []
    monkeypatch.setattr(schedule, "run_postrace", lambda *a: calls.append("postrace") or schedule.EXIT_TEMPORARY)
    monkeypatch.setattr(schedule, "run_watch", lambda *a: calls.append("watch") or schedule.EXIT_OK)
    schedule._catch_up_fixed({}, state_path)          # 一樣失敗唔可以擋住另一樣
    assert calls == ["postrace", "watch"]
    assert len(schedule._fixed_pending(state_path, today)["postrace"]) == 2
    monkeypatch.setattr(schedule, "run_postrace", lambda *a: calls.append("postrace") or schedule.EXIT_OK)
    schedule._catch_up_fixed({}, state_path)
    assert calls == ["postrace", "watch", "postrace"]
    schedule._catch_up_fixed({}, state_path)
    assert calls == ["postrace", "watch", "postrace"]


@pytest.mark.parametrize("broken", ["code", "raise"])
def test_failed_catchup_never_blocks_recovery(tmp_path, monkeypatch, broken):
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(schedule, "hk_today", lambda: date(2026, 12, 23))
    monkeypatch.setattr(schedule, "LOCK_WAIT_SECONDS", 0)
    schedule._mark_fixed_pending(state_path, "postrace", date(2026, 12, 23))
    def postrace(*args):
        if broken == "raise":
            raise RuntimeError("source down")
        return schedule.EXIT_TEMPORARY
    ran = []
    monkeypatch.setattr(schedule, "run_postrace", postrace)
    monkeypatch.setattr(schedule, "run_recovery", lambda *a: ran.append(True) or schedule.EXIT_OK)
    assert schedule.main(["--mode", "recovery", "--state-file", str(state_path)]) == schedule.EXIT_OK
    assert ran and len(schedule._fixed_pending(state_path, date(2026, 12, 23))["postrace"]) == 1
    assert schedule._CONTROL_OUTCOME["status"] == "partial"


def test_catchup_exception_in_one_mode_still_runs_the_other(tmp_path, monkeypatch):
    state_path, today = tmp_path / "state.json", date(2026, 12, 23)
    monkeypatch.setattr(schedule, "hk_today", lambda: today)
    for mode in ("postrace", "watch"):
        schedule._mark_fixed_pending(state_path, mode, today)
    ran = []
    monkeypatch.setattr(schedule, "run_postrace", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    monkeypatch.setattr(schedule, "run_watch", lambda *a: ran.append(True) or schedule.EXIT_OK)
    assert schedule._catch_up_fixed({}, state_path) == ["postrace"]
    left = schedule._fixed_pending(state_path, today)
    assert ran and len(left["postrace"]) == 1 and not left["watch"]


def test_fixed_catchup_preserves_new_marker_created_during_work(tmp_path, monkeypatch):
    state_path = tmp_path / "state.json"
    today = date(2026, 12, 23)
    monkeypatch.setattr(schedule, "hk_today", lambda: today)
    schedule._mark_fixed_pending(state_path, "watch", today)
    def run(*args):
        schedule._mark_fixed_pending(state_path, "watch", today)
        return schedule.EXIT_OK
    monkeypatch.setattr(schedule, "run_watch", run)
    schedule._catch_up_fixed({}, state_path)
    assert len(schedule._fixed_pending(state_path, today)["watch"]) == 1


def test_prediction_snapshot_is_immutable_and_deduplicated(tmp_path: Path) -> None:
    meeting = tmp_path / "2026-09-06_ShaTin"
    meeting.mkdir()
    logic = meeting / "Race_1_Logic.json"
    logic.write_text('{"horses": {}}', encoding="utf-8")
    at = datetime(2026, 9, 5, 8, 0, tzinfo=timezone.utc)
    first = schedule.create_prediction_snapshot(meeting, at=at)
    second = schedule.create_prediction_snapshot(
        meeting, at=datetime(2026, 9, 5, 9, 0, tzinfo=timezone.utc)
    )
    assert second == first
    assert json.loads((first / "manifest.json").read_text())["immutable_prediction_snapshot"] is True

    logic.write_text('{"horses": {"1": {}}}', encoding="utf-8")
    third = schedule.create_prediction_snapshot(
        meeting, at=datetime(2026, 9, 5, 10, 0, tzinfo=timezone.utc)
    )
    assert third != first
    assert (first / "Race_1_Logic.json").read_text() == '{"horses": {}}'



def _official_races(meeting, numbers):
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({
        'meeting_date': meeting.name[:10], 'expected_races': len(numbers),
        'races': [{'race': n} for n in numbers]}))


def test_snapshot_seals_racecard_start_times_and_manifest(tmp_path: Path) -> None:
    meeting = tmp_path / "2026-12-08_HappyValley"
    meeting.mkdir()
    card = meeting / "12-08 Race 1 排位表.md"
    raw = "場次: 第1場\n日期: 2026-12-08\n地點: 跑馬地\n時間: 18:35\n".encode()
    card.write_bytes(raw)
    (meeting / "12-08 Race 2 排位表.md").write_text("場次: 第2場\n日期: 2026-12-08\n地點: 跑馬地\n時間: 待定\n")
    (meeting / "Race_3_Logic.json").write_text("{}")
    _official_races(meeting, [1, 2, 3])
    at = datetime(2026, 12, 8, 8, 0, tzinfo=timezone.utc)
    snapshot = schedule.create_prediction_snapshot(meeting, at=at)
    sealed_bytes = (snapshot / "Race_Start_Times.sealed.json").read_bytes()
    sealed = json.loads(sealed_bytes)
    assert sealed == {"decision_at": "2026-12-08T08:00:00+00:00",
                      "source": {"1": {"name": card.name, "sha256": hashlib.sha256(raw).hexdigest()}},
                      "races": {"1": "2026-12-08T10:35:00+00:00"}, "missing": ["2", "3"]}
    manifest = json.loads((snapshot / "manifest.json").read_text())
    entry = next(item for item in manifest["files"] if item["name"] == "Race_Start_Times.sealed.json")
    assert entry["sha256"] == hashlib.sha256(sealed_bytes).hexdigest()


def test_snapshot_start_times_unavailable_does_not_block(tmp_path: Path) -> None:
    meeting = tmp_path / "2026-12-08_HappyValley"
    meeting.mkdir()
    (meeting / "Race_1_Logic.json").write_text("{}")
    snapshot = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert json.loads((snapshot / "Race_Start_Times.sealed.json").read_text())["status"] == "unavailable"


def test_snapshot_uses_meeting_date_when_sydney_is_after_midnight(tmp_path: Path) -> None:
    meeting = tmp_path / "2026-12-08_HappyValley"
    meeting.mkdir()
    (meeting / "12-08 Race 1 排位表.md").write_text("場次: 第1場\n日期: 2026-12-08\n地點: 跑馬地\n開跑時間：23:30\n")
    _official_races(meeting, [1])
    at = datetime(2026, 12, 9, 0, 15, tzinfo=ZoneInfo("Australia/Sydney"))
    assert at.astimezone(ZoneInfo("Asia/Hong_Kong")).date() == date(2026, 12, 8)
    snapshot = schedule.create_prediction_snapshot(meeting, at=at)
    sealed = json.loads((snapshot / "Race_Start_Times.sealed.json").read_text())
    assert sealed["races"] == {"1": "2026-12-08T15:30:00+00:00"}
    assert sealed["decision_at"] == "2026-12-08T13:15:00+00:00"

def test_candidate_gate_creates_pr_without_merge(tmp_path: Path) -> None:
    body = tmp_path / "body.md"
    body.write_text("candidate", encoding="utf-8")
    gate = tmp_path / "gate.json"
    gate.write_text(
        json.dumps(
            {
                "status": "passed",
                "branch": "codex/hkjc-candidate",
                "title": "HKJC candidate",
                "body_file": str(body),
                "performance_summary": "paired improvement",
            }
        ),
        encoding="utf-8",
    )
    with mock.patch.object(
        schedule,
        "run_cmd",
        return_value=(0, "https://github.com/example/repo/pull/123"),
    ) as run:
        status, url = schedule.process_candidate_gate(gate)
    assert status == "created"
    assert url and url.endswith("/123")
    command = run.call_args.args[0]
    assert command[:3] == ["gh", "pr", "create"]
    assert "merge" not in command
    persisted = json.loads(gate.read_text())
    assert persisted["merge_requires_user_approval"] is True


def test_candidate_gate_does_nothing_without_explicit_pass(tmp_path: Path) -> None:
    gate = tmp_path / "gate.json"
    gate.write_text('{"status":"continue_observing"}', encoding="utf-8")
    with mock.patch.object(schedule, "run_cmd") as run:
        status, url = schedule.process_candidate_gate(gate)
    assert (status, url) == ("continue_observing", None)
    run.assert_not_called()


def test_pending_postrace_excludes_current_day_and_completed(tmp_path: Path) -> None:
    pending = tmp_path / "2026-09-06_ShaTin"
    pending.mkdir()
    (pending / "Race_1_Logic.json").write_text("{}", encoding="utf-8")
    complete = tmp_path / "2026-09-09_HappyValley"
    complete.mkdir()
    (complete / "Race_1_Logic.json").write_text("{}", encoding="utf-8")
    (complete / "HKJC_Reflection_Report.md").write_text("done", encoding="utf-8")
    current = tmp_path / "2026-09-13_ShaTin"
    current.mkdir()
    (current / "Race_1_Logic.json").write_text("{}", encoding="utf-8")
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        assert schedule.pending_postrace_meetings(today=date(2026, 9, 13)) == [pending]


def test_local_primary_meeting_is_mirrored_best_effort(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    mirror = tmp_path / "mirror"
    meeting = primary / "2026-09-06_ShaTin"
    meeting.mkdir(parents=True)
    (meeting / "Data_Health.json").write_text('{"status":"ok"}', encoding="utf-8")
    with (
        mock.patch.object(schedule, "HK_RACING", primary),
        mock.patch.object(schedule, "HK_RACING_MIRROR", mirror),
    ):
        result = schedule.mirror_meeting(meeting)
    assert result == {"status": "ok", "copied": 1, "failed": 0}
    assert (mirror / meeting.name / "Data_Health.json").read_text() == '{"status":"ok"}'


def test_log_is_redirectable_for_tests(tmp_path: Path) -> None:
    with mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}):
        schedule.log("fixture")
    assert "fixture" in (tmp_path / "hkjc_daily_schedule.log").read_text()


def test_notify_forwards_content_audience() -> None:
    with mock.patch.object(
        schedule, "send_message", return_value={"ok": True, "status": "sent", "sent_parts": 1}
    ) as sender:
        assert schedule.notify("analysis done", audience="content") is True
    sender.assert_called_once_with("analysis done", audience="content")


def test_notify_requires_delivery() -> None:
    for result, expected in [({"ok": True, "status": "disabled", "sent_parts": 0}, False),
                             ({"ok": False, "status": "partial_failure", "sent_parts": 1}, True),
                             ({"ok": True, "status": "dry_run", "sent_parts": 1}, False)]:
        with mock.patch.object(schedule, "send_message", return_value=result):
            assert schedule.notify("test") is expected


def test_previous_calendar_month_handles_year_boundary() -> None:
    assert schedule.previous_calendar_month(date(2027, 1, 10)) == (
        date(2026, 12, 1),
        date(2026, 12, 31),
    )


def test_monthly_review_reminder_sends_prompt_once(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(
            schedule,
            "now_local",
            return_value=datetime(2026, 9, 7, 9, 0, tzinfo=timezone.utc),
        ),
        mock.patch.object(schedule, "notify", return_value=True) as notify,
    ):
        assert schedule.run_monthly_review_reminder(state, state_path) == 0
        assert schedule.run_monthly_review_reminder(state, state_path) == 0
    notify.assert_called_once()
    message = notify.call_args.args[0]
    assert "2026-08-01 至 2026-08-31" in message
    assert "AU Wong Choi 同 HKJC Wong Choi" in message
    assert "約15分鐘" in message
    assert state["last_monthly_review_reminder"] == "2026-08-01|2026-08-31"


def test_temporary_prerace_failure_arms_self_recovery(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    meeting = {
        "date": "2026-09-06",
        "venue": "ShaTin",
        "course": "ST",
        "url": "fixture",
    }
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(schedule, "HK_RACING", tmp_path),
        mock.patch.object(
            schedule,
            "now_local",
            return_value=datetime(2026, 9, 5, 23, 30, tzinfo=timezone.utc),
        ),
        mock.patch.object(schedule, "hk_today", return_value=date(2026, 9, 5)),
        mock.patch.object(schedule, "run_cmd", return_value=(75, "formguide not ready")),
        mock.patch.object(schedule, "notify") as notify,
    ):
        assert schedule.run_prerace(state, state_path, meeting=meeting) == 75

    record = state["meetings"]["2026-09-06|ShaTin"]
    assert record["recovery_pending"] is True
    assert record["failure_streak"] == 1
    assert "formguide not ready" in record["last_failure_excerpt"]
    notify.assert_called_once()


def test_prerace_writes_evidence_before_dashboard_deploy(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    meeting = {
        "date": "2026-09-06",
        "venue": "ShaTin",
        "course": "ST",
        "url": "fixture",
    }
    meeting_dir = tmp_path / "2026-09-06_ShaTin"
    meeting_dir.mkdir()
    snapshot = meeting_dir / "Prediction_Snapshots" / "one"
    snapshot.mkdir(parents=True)
    evidence_written = False

    def evidence(**_kwargs):
        nonlocal evidence_written
        evidence_written = True
        return {"prediction_id": "wc:hkjc:prediction:test"}

    def run(command, **_kwargs):
        if command == [str(schedule.DASHBOARD_DEPLOY)]:
            assert evidence_written is True
            return 0, "deployed"
        # The scheduler now builds its own dashboard snapshot before deploying
        # (fetch the live projection, then merge this meeting). Without that,
        # `deploy.sh` republishes the live projection unchanged and no HKJC
        # meeting ever reaches the board.
        if any("fetch_live_snapshot.py" in str(part) for part in command):
            Path(command[command.index("--output") + 1]).write_text(
                "{}", encoding="utf-8")
            return 0, "fetched"
        if any("generate_static.py" in str(part) for part in command):
            Path(command[command.index("--output-json") + 1]).write_text(
                "{}", encoding="utf-8")
            return 0, "merged"
        assert "--skip-cloudflare-deploy" in command
        return 0, "scored"

    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(schedule, "HK_RACING", tmp_path),
        mock.patch.object(schedule, "meeting_dir_for", return_value=meeting_dir),
        mock.patch.object(schedule, "create_prediction_snapshot", return_value=snapshot),
        mock.patch.object(
            schedule, "now_local",
            return_value=datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc),
        ),
        mock.patch.object(schedule, "hk_today", return_value=date(2026, 9, 5)),
        mock.patch.object(
            schedule, "record_prediction_decision_if_configured", side_effect=evidence
        ),
        mock.patch.object(schedule, "run_cmd", side_effect=run),
        mock.patch.object(
            schedule,
            "mirror_meeting",
            return_value={"status": "ok", "copied": 1, "failed": 0},
        ),
        mock.patch.object(schedule, "notify"),
    ):
        assert schedule.run_prerace(
            state, state_path, meeting=meeting, force=True
        ) == schedule.EXIT_OK
    assert evidence_written is True
    receipts = list((meeting_dir / "Prediction_Deployments").glob("*.json"))
    assert [json.loads(path.read_bytes())["snapshot"] for path in receipts] == [str(snapshot.relative_to(meeting_dir))]
    assert state["meetings"]["2026-09-06|ShaTin"]["latest_evidence"][
        "prediction_id"
    ].endswith(":test")


def test_recovery_is_dormant_without_pending_state(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(schedule, "run_prerace") as prerace,
    ):
        assert schedule.run_recovery(state, state_path) == 0
    prerace.assert_not_called()


def test_recovery_retries_pending_meeting(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    state["meetings"]["2026-09-06|ShaTin"] = {"recovery_pending": True}
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(
            schedule,
            "now_local",
            return_value=datetime(2026, 9, 5, 23, 30, tzinfo=timezone.utc),
        ),
        mock.patch.object(schedule, "hk_today", return_value=date(2026, 9, 5)),
        mock.patch.object(schedule, "run_prerace", return_value=0) as prerace,
    ):
        assert schedule.run_recovery(state, state_path) == 0
    assert prerace.call_args.kwargs["meeting"]["url"].endswith(
        "racedate=2026/09/06&Racecourse=ST&RaceNo=1"
    )


def test_manual_force_bypasses_only_the_lead_day_window(tmp_path: Path) -> None:
    meeting = {
        "date": "2026-09-06",
        "venue": "ShaTin",
        "course": "ST",
        "url": "fixture",
    }
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(schedule, "HK_RACING", tmp_path),
        mock.patch.object(
            schedule,
            "now_local",
            return_value=datetime(2026, 8, 25, 9, 0, tzinfo=timezone.utc),
        ),
        mock.patch.object(schedule, "hk_today", return_value=date(2026, 8, 25)),
        mock.patch.object(schedule, "run_cmd", return_value=(75, "not ready")) as run,
        mock.patch.object(schedule, "notify"),
    ):
        state_path = tmp_path / "state.json"
        state = schedule.load_state(state_path)
        assert schedule.run_prerace(state, state_path, meeting=meeting) == 0
        run.assert_not_called()
        assert schedule.run_prerace(
            state, state_path, meeting=meeting, force=True
        ) == schedule.EXIT_TEMPORARY
        run.assert_called_once()


def test_dashboard_refresh_failure_is_persisted_and_retried(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    meeting = tmp_path / "2026-09-06_ShaTin"
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(schedule, "run_cmd", return_value=(1, "deploy failed")),
    ):
        assert schedule.refresh_dashboard_after_results(
            state, state_path, meeting_dirs=[meeting]
        ) is False
    assert state["pending_dashboard_refresh"]["meeting_dirs"] == [str(meeting)]

    with (
        mock.patch.object(schedule, "run_cmd", return_value=(0, "deployed")),
        # A missing live snapshot now skips deployment (deploy-race guard), so
        # the retry needs a built snapshot to reach the deploy call.
        mock.patch.object(schedule, "build_dashboard_snapshot",
                          return_value=tmp_path / "snapshot.json"),
    ):
        assert schedule.refresh_dashboard_after_results(
            state, state_path, meeting_dirs=[meeting]
        ) is True
    assert "pending_dashboard_refresh" not in state
    assert state["last_postrace_dashboard_refresh"]


def test_startup_catches_up_both_sides(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(schedule, "run_prerace", return_value=0) as prerace,
        mock.patch.object(schedule, "run_postrace", return_value=0) as postrace,
    ):
        assert schedule.run_startup(state, state_path) == 0
    prerace.assert_called_once_with(state, state_path)
    postrace.assert_called_once_with(state, state_path)


def test_cli_accepts_startup_and_force() -> None:
    args = schedule.parse_args(["--mode", "startup", "--force"])
    assert args.mode == "startup"
    assert args.force is True


def test_control_json_reports_dormant_without_future_racecard(
    tmp_path: Path, capsys
) -> None:
    state_path = tmp_path / "state.json"
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(schedule, "discover_next_meeting", return_value=None),
        mock.patch.object(schedule, "notify"),
    ):
        code = schedule.main(
            [
                "--mode",
                "watch",
                "--state-file",
                str(state_path),
                "--control-json",
            ]
        )
    assert code == schedule.EXIT_OK
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert payload.pop("lock")["acquired"] is True     # 等鎖計時（I220），秒數每次唔同
    assert payload == {
        "exit_code": 0,
        "mode": "watch",
        "reason": "no_future_racecard",
        "status": "dormant",
    }


def test_control_json_reports_temporary_discovery_failure(
    tmp_path: Path, capsys
) -> None:
    state_path = tmp_path / "state.json"
    with (
        mock.patch.dict(os.environ, {"WC_HKJC_SCHED_LOG_DIR": str(tmp_path)}),
        mock.patch.object(
            schedule, "discover_next_meeting", side_effect=RuntimeError("source down")
        ),
        mock.patch.object(schedule, "notify"),
    ):
        code = schedule.main(
            [
                "--mode",
                "prerace",
                "--state-file",
                str(state_path),
                "--control-json",
            ]
        )
    assert code == schedule.EXIT_TEMPORARY
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert payload["status"] == "partial"
    assert payload["exit_code"] == schedule.EXIT_TEMPORARY


def test_weekly_learning_lines_report_queue_and_rail_progress(tmp_path):
    import json as _json

    (tmp_path / "HKJC_Attribution_Ledger.jsonl").write_text(
        _json.dumps({"meeting": "2026-10-08_HappyValley", "kind": "missed", "main": ["race_shape"]}) + "\n",
        encoding="utf-8")
    (tmp_path / "HKJC_Rail_Bias_Ledger.jsonl").write_text(
        _json.dumps({"meeting": "2026-10-07_HappyValley", "venue": "跑馬地", "rail": "C+3",
                     "inside_bias": -0.1, "front_bias": None}) + "\n", encoding="utf-8")
    lines = schedule.learning_lines(tmp_path)
    assert any("漏馬主因" in line and "1 匹" in line for line in lines)
    assert any("跑馬地 1/60" in line for line in lines)


def test_weekly_learning_lines_without_ledgers_is_empty(tmp_path):
    # 配備 forward 進度已經搬去 hkjc_forward_tracker（見 tests/test_forward_tracker.py）
    assert schedule.learning_lines(tmp_path) == []


def test_prerace_does_not_extract_after_all_pools_closed(tmp_path, monkeypatch):
    meeting = {'date': '2026-10-25', 'venue': 'ShaTin', 'course': 'ST', 'url': 'fixture'}
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 10, 25, 23, 30))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 10, 25))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **k: tmp_path)
    monkeypatch.setattr(schedule, 'capture_prerace_odds', lambda *a: {'status': 'closed'})
    monkeypatch.setattr(schedule, 'collect_speedpro_best_effort', lambda *a: None)
    with mock.patch.object(schedule, 'run_cmd') as command:
        assert schedule.run_prerace({}, tmp_path / 'state.json', meeting=meeting) == schedule.EXIT_OK
    command.assert_not_called()
    assert schedule._CONTROL_OUTCOME['status'] == 'dormant'
    assert schedule._CONTROL_OUTCOME['reason'] == 'meeting_pools_closed'


def test_lineup_does_not_scan_or_force_rerun_after_all_pools_closed(tmp_path, monkeypatch):
    meeting = {'date': '2026-10-25', 'venue': 'ShaTin', 'course': 'ST', 'url': 'fixture'}
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 10, 25, 23, 30))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 10, 25))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **k: tmp_path)
    monkeypatch.setattr(schedule, 'capture_prerace_odds', lambda *a: {'status': 'closed'})
    monkeypatch.setattr(schedule, 'collect_speedpro_best_effort', lambda *a: None)
    monkeypatch.syspath_prepend(str(schedule.EXTRACTOR_SCRIPTS))
    import scan_lineup
    with mock.patch.object(scan_lineup, 'scan_race') as scan:
        assert schedule.run_lineup({}, tmp_path / 'state.json', meeting=meeting) == schedule.EXIT_OK
    scan.assert_not_called()
    assert schedule._CONTROL_OUTCOME['reason'] == 'meeting_pools_closed'


def test_pit_sections_update_never_spawns_under_pytest(monkeypatch):
    """2026-11-15：發佈 gate 跑測試時真係開咗段速表背景更新（抓 HKJC、重寫外置碟同本機表）。"""
    import subprocess as _sp
    calls = []
    monkeypatch.setattr(_sp, "Popen", lambda *a, **k: calls.append(a))
    monkeypatch.setattr(schedule.subprocess, "Popen", lambda *a, **k: calls.append(a))
    schedule.update_pit_sections_async()
    assert calls == []


def test_weekly_tracker_notifies_and_publishes_once_after_pairing(tmp_path, monkeypatch):
    from dataclasses import replace
    tracker = schedule.forward_tracker
    test = replace(next(t for t in tracker.FORWARD_TESTS if t.key == "group_model_shadow"), minimum=1, decided="")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    monkeypatch.setattr(schedule, "HK_RACING", tmp_path)
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    sent = []
    monkeypatch.setattr(schedule, "notify", lambda message: sent.append(message) or True)
    def judge(state, **kwargs):
        state.setdefault(tracker.STATE_KEY, {}).setdefault("paired", {})[test.key] = 1
        return []
    monkeypatch.setattr(tracker, "judge_ready", judge)
    state = {}
    state_path = tmp_path / "state.json"
    schedule.forward_tracker_section(state, state_path)
    schedule.forward_tracker_remind(state, state_path)
    assert len(sent) == 1 and "Claude 手動評估" in sent[0]
    assert json.loads(state_path.read_text())[tracker.STATE_KEY]["paired_ready_notified"][test.key]
    row = json.loads((tmp_path / "board" / "hkjc.json").read_text())["tests"][0]
    assert (row["count"], row["status"]) == (1, "ready")


def test_sealed_rejects_mismatched_identity_and_duplicate_cards(tmp_path):
    meeting = tmp_path / '2026-12-08_HappyValley'
    meeting.mkdir()
    card = meeting / '12-08 Race 1 排位表.md'
    for body in ('場次: 第2場\n日期: 2026-12-08\n地點: 跑馬地\n',
                 '場次: 第1場\n日期: 2026-12-09\n地點: 跑馬地\n',
                 '場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n'):
        card.write_text(body + '時間: 18:35\n')
        assert json.loads(schedule._sealed_race_start_times(meeting, datetime.now(timezone.utc)))['status'] == 'unavailable'
    card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 跑馬地\n時間: 18:35\n')
    (meeting / 'copy Race 1 排位表.md').write_text(card.read_text())
    assert json.loads(schedule._sealed_race_start_times(meeting, datetime.now(timezone.utc)))['status'] == 'unavailable'


def test_timetable_rejects_two_times_and_reuses_unchanged_seal(tmp_path):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    card = meeting / '12-08 Race 1 排位表.md'
    card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    first = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 1, tzinfo=timezone.utc))
    second = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 2, tzinfo=timezone.utc))
    assert first == second
    card.write_text(card.read_text() + '開跑時間: 15:00\n')
    assert json.loads(schedule._sealed_race_start_times(meeting, datetime.now(timezone.utc)))['status'] == 'unavailable'


def test_missing_first_race_and_malformed_duplicate_time(tmp_path):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    card = meeting / '12-08 Race 2 排位表.md'
    card.write_text('場次: 第2場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    _official_races(meeting, [1, 2])
    result = json.loads(schedule._sealed_race_start_times(meeting, datetime.now(timezone.utc)))
    assert result['missing'] == ['1']
    card.write_text(card.read_text() + '開跑時間: 待定\n')
    assert json.loads(schedule._sealed_race_start_times(meeting, datetime.now(timezone.utc)))['status'] == 'unavailable'


def test_snapshot_clock_only_reused_for_identical_inputs(tmp_path):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    (meeting / '12-08 Race 1 排位表.md').write_text('場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    _official_races(meeting, [1])
    logic = meeting / 'Race_1_Logic.json'; logic.write_text('{}')
    first = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 12, tzinfo=ZoneInfo('Australia/Sydney')))
    second = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 2, tzinfo=timezone.utc))
    assert second == first
    logic.write_text('{"updated": true}')
    third = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 3, tzinfo=timezone.utc))
    assert third != first
    assert json.loads((third / 'Race_Start_Times.sealed.json').read_text())['decision_at'] == '2026-12-08T03:00:00+00:00'


def test_timetable_missing_official_final_and_cross_line_clock(tmp_path):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    _official_races(meeting, [1, 2])
    card = meeting / '12-08 Race 1 排位表.md'
    card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    result = json.loads(schedule._sealed_race_start_times(meeting, datetime.now(timezone.utc)))
    assert result['missing'] == ['2']
    card.write_text(card.read_text().replace('時間: 14:00', '時間:\n14:00'))
    assert json.loads(schedule._sealed_race_start_times(meeting, datetime.now(timezone.utc)))['status'] == 'unavailable'


def test_snapshot_mtime_change_gets_new_clock(tmp_path):
    import os
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    _official_races(meeting, [1])
    card = meeting / '12-08 Race 1 排位表.md'
    card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    first = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 1, tzinfo=timezone.utc))
    st = card.stat(); os.utime(card, ns=(st.st_atime_ns, st.st_mtime_ns + 1000000000))
    second = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 2, tzinfo=timezone.utc))
    assert first != second
    assert json.loads((second / 'Race_Start_Times.sealed.json').read_text())['decision_at'] == '2026-12-08T02:00:00+00:00'


def test_snapshot_mtime_change_after_precheck_gets_new_clock(tmp_path, monkeypatch):
    import os
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    _official_races(meeting, [1])
    card = meeting / '12-08 Race 1 排位表.md'
    card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    first = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 1, tzinfo=timezone.utc))
    original = schedule._source_record
    def changed(path):
        result = original(path)
        st = path.stat(); os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1000000000))
        return result
    monkeypatch.setattr(schedule, '_source_record', changed)
    second = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 2, tzinfo=timezone.utc))
    assert second != first
    assert json.loads((second / 'Race_Start_Times.sealed.json').read_text())['decision_at'] == '2026-12-08T02:00:00+00:00'


def test_snapshot_rejects_card_replaced_after_timetable(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-08_HappyValley'
    meeting.mkdir()
    card = meeting / '12-08 Race 1 排位表.md'
    card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 跑馬地\n時間: 18:35\n')
    _official_races(meeting, [1])
    original = schedule.create_immutable_snapshot
    def replace_before_capture(*args, **kwargs):
        card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 跑馬地\n時間: 19:35\n')
        return original(*args, **kwargs)
    monkeypatch.setattr(schedule, 'create_immutable_snapshot', replace_before_capture)
    snapshot = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 8, tzinfo=timezone.utc))
    assert json.loads((snapshot / 'Race_Start_Times.sealed.json').read_text()) == {
        'status': 'unavailable', 'reason': 'racecard_changed'}
    assert (snapshot / card.name).read_bytes() == card.read_bytes()


def test_snapshot_source_read_is_bounded(tmp_path, monkeypatch):
    path = tmp_path / 'card'
    path.write_bytes(b'12345')
    assert schedule._bounded_card_read(path, 5) == b'12345'
    with pytest.raises(ValueError):
        schedule._bounded_card_read(path, 4)


def test_bounded_snapshot_reader_rejects_symlink_and_fifo(tmp_path):
    import os
    target = tmp_path / 'target'
    target.write_bytes(b'{}')
    link = tmp_path / 'link'
    link.symlink_to(target)
    fifo = tmp_path / 'fifo'
    os.mkfifo(fifo)
    for path in (link, fifo):
        with pytest.raises((OSError, ValueError)):
            schedule._bounded_card_read(path)


def test_optional_readiness_oversize_does_not_block_snapshot(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    (meeting / 'Race_1_Logic.json').write_text('{}')
    (meeting / 'Extraction_Readiness.json').write_bytes(b'x' * 100)
    original = schedule._bounded_card_read
    def read(path, limit=schedule.MAX_SOURCE_BYTES):
        return original(path, 10 if path.name == 'Extraction_Readiness.json' else limit)
    monkeypatch.setattr(schedule, '_bounded_card_read', read)
    snapshot = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert json.loads((snapshot / 'Race_Start_Times.sealed.json').read_text())['status'] == 'unavailable'
    assert not (snapshot / 'Extraction_Readiness.json').exists()


def test_optional_readiness_replacement_uses_captured_copy(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    (meeting / '12-08 Race 1 排位表.md').write_text('場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    _official_races(meeting, [1])
    readiness = meeting / 'Extraction_Readiness.json'
    original_bytes = readiness.read_bytes()
    original = schedule.create_immutable_snapshot
    def replace(*args, **kwargs):
        readiness.write_text('changed')
        return original(*args, **kwargs)
    monkeypatch.setattr(schedule, 'create_immutable_snapshot', replace)
    snapshot = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert (snapshot / 'Extraction_Readiness.json').read_bytes() == original_bytes
    assert '1' in json.loads((snapshot / 'Race_Start_Times.sealed.json').read_text())['races']


@pytest.mark.parametrize("races", [[1, 3], [1, 15], [1, 1000000000], [1, 1]])
def test_invalid_readiness_inventory_does_not_block_snapshot(tmp_path, races):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    (meeting / '12-08 Race 1 排位表.md').write_text(
        '場次: 第1場\n日期: 2026-12-08\n地點: 沙田\n時間: 14:00\n')
    _official_races(meeting, races)
    snapshot = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert json.loads((snapshot / 'Race_Start_Times.sealed.json').read_text())['status'] == 'unavailable'


@pytest.mark.parametrize('stage', ['preload', 'metadata', 'copy'])
def test_snapshot_retries_refresh_during_capture(tmp_path, monkeypatch, stage):
    import shared_wong_choi.immutable_snapshot as snapshots
    meeting = tmp_path / '2026-12-08_HappyValley'
    meeting.mkdir()
    card = meeting / '12-08 Race 1 排位表.md'
    card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 跑馬地\n時間: 18:35\n')
    _official_races(meeting, [1])
    target, name = (schedule, '_bounded_card_read') if stage == 'preload' else (
        snapshots, '_source_record' if stage == 'metadata' else '_copy_bound_source')
    original = getattr(target, name)
    calls = []
    def refresh_once(*args, **kwargs):
        if not calls:
            calls.append(True)
            card.write_text('場次: 第1場\n日期: 2026-12-08\n地點: 跑馬地\n時間: 19:35\n')
            raise RuntimeError('snapshot source changed during refresh') if stage != 'preload' else ValueError('file changed during read')
        return original(*args, **kwargs)
    monkeypatch.setattr(target, name, refresh_once)
    snapshot = schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, 8, tzinfo=timezone.utc))
    sealed = json.loads((snapshot / 'Race_Start_Times.sealed.json').read_text())
    import hashlib
    assert sealed['source']['1']['sha256'] == hashlib.sha256((snapshot / card.name).read_bytes()).hexdigest()
    assert (snapshot / card.name).read_bytes() == card.read_bytes()


def test_readiness_bypasses_normal_scan_and_is_read_once(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-08_ShaTin'; meeting.mkdir()
    (meeting / 'Race_1_Logic.json').write_text('{}')
    (meeting / 'Extraction_Readiness.json').write_text('{}')
    scanned = []
    original_scan = schedule.is_materialized_file
    def scan(path):
        scanned.append(path.name)
        return original_scan(path)
    reads = []
    original_read = schedule._bounded_card_read
    def read(path, *args):
        if path.name == 'Extraction_Readiness.json':
            reads.append(path)
        return original_read(path, *args)
    monkeypatch.setattr(schedule, 'is_materialized_file', scan)
    monkeypatch.setattr(schedule, '_bounded_card_read', read)
    schedule.create_prediction_snapshot(meeting, at=datetime(2026, 12, 8, tzinfo=timezone.utc))
    assert 'Extraction_Readiness.json' not in scanned
    assert len(reads) == 1


def test_failed_recovery_waits_and_runs_only_once(tmp_path, monkeypatch):
    state_path = tmp_path / 'state.json'
    state = {'meetings': {'2026-09-06|ShaTin': {
        'recovery_pending': True, 'failed_recovery_due_ts': 1200}}}
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 9, 5, tzinfo=timezone.utc))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 5))
    monkeypatch.setattr(schedule.time, 'time', lambda: 1199)
    def failed_run(*args, **kwargs):
        record = state['meetings']['2026-09-06|ShaTin']
        record.update(failed_recovery_attempted=True, recovery_pending=False)
        return 1
    run = mock.Mock(side_effect=failed_run)
    monkeypatch.setattr(schedule, 'run_prerace', run)
    assert schedule.run_recovery(state, state_path) == 0
    run.assert_not_called()
    monkeypatch.setattr(schedule.time, 'time', lambda: 1200)
    assert schedule.run_recovery(state, state_path) == 1
    assert state['meetings']['2026-09-06|ShaTin']['failed_recovery_attempted'] is True
    assert schedule.run_recovery(state, state_path) == 0
    assert run.call_count == 1


def test_failed_prerace_arms_one_delayed_recovery(tmp_path, monkeypatch):
    state = schedule.load_state(tmp_path / 'state.json')
    meeting = {'date': '2026-09-06', 'venue': 'ShaTin', 'course': 'ST', 'url': 'fixture'}
    monkeypatch.setattr(schedule, 'HK_RACING', tmp_path)
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 9, 5, tzinfo=timezone.utc))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 5))
    monkeypatch.setattr(schedule.time, 'time', lambda: 1000)
    monkeypatch.setattr(schedule, 'run_cmd', lambda *args, **kwargs: (1, 'extract_failed'))
    monkeypatch.setattr(schedule, 'notify', lambda *args, **kwargs: None)
    assert schedule.run_prerace(state, tmp_path / 'state.json', meeting=meeting, collect_speedpro=False) == 1
    record = state['meetings']['2026-09-06|ShaTin']
    assert record['recovery_pending'] and record['failed_recovery_due_ts'] == 2200
    record['failed_recovery_attempted'] = True
    assert schedule.run_prerace(state, tmp_path / 'state.json', meeting=meeting, collect_speedpro=False) == 1
    assert not record['recovery_pending']


@pytest.mark.parametrize("step", ["snapshot", "evidence", "gate", "deploy"])
def test_post_pipeline_failure_registers_recovery(tmp_path, monkeypatch, step):
    state = schedule.load_state(tmp_path / 'state.json')
    meeting = {'date': '2026-09-06', 'venue': 'ShaTin', 'url': 'fixture'}
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 9, 5, tzinfo=timezone.utc))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 5))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **k: tmp_path)
    monkeypatch.setattr(schedule, 'capture_prerace_odds', lambda *a: {})
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **k: (0, 'ok'))
    monkeypatch.setattr(schedule, 'notify', lambda *a, **k: None)
    def fail(*a, **k):
        raise ValueError('test failure')
    monkeypatch.setattr(schedule, 'create_prediction_snapshot', fail if step == 'snapshot' else lambda *a, **k: tmp_path)
    monkeypatch.setattr(schedule, 'record_prediction_decision_if_configured', fail if step == 'evidence' else lambda **k: {})
    monkeypatch.setattr(schedule, 'check_data_contract', lambda *a: ['dead'] if step == 'gate' else [])
    monkeypatch.setattr(schedule, 'publish_dashboard_meetings', lambda *a, **kw: (1, 'failed'))
    assert schedule.run_prerace(state, tmp_path / 'state.json', meeting=meeting, collect_speedpro=False) == (75 if step == 'deploy' else 1)
    assert state['meetings']['2026-09-06|ShaTin']['recovery_pending']


def test_recovery_is_fair_and_temporary_failure_rearms(tmp_path, monkeypatch):
    state = {'meetings': {key: {'recovery_pending': True, 'failed_recovery_due_ts': 1, 'last_prerace_exit': 1} for key in ('2026-09-06|ShaTin', '2026-09-07|HappyValley')}}
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 9, 5, tzinfo=timezone.utc))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 5))
    monkeypatch.setattr(schedule.time, 'time', lambda: 100)
    seen = []
    def run(state, path, *, meeting, recovery):
        key = f"{meeting['date']}|{meeting['venue']}"
        seen.append(key)
        state['meetings'][key]['failed_recovery_attempted'] = True
        schedule._record_prerace_failure(state, path, meeting, tmp_path, 75, 'temporary')
        return 75
    monkeypatch.setattr(schedule, 'run_prerace', run)
    schedule.run_recovery(state, tmp_path / 'state.json')
    assert state['meetings'][seen[0]]['recovery_pending']
    schedule.run_recovery(state, tmp_path / 'state.json')
    assert seen == ['2026-09-06|ShaTin', '2026-09-07|HappyValley']



def test_interrupted_recovery_retries_after_marker_expires(tmp_path, monkeypatch):
    key = '2026-09-06|ShaTin'
    record = {'recovery_pending': True, 'last_prerace_exit': 1}
    state = {'meetings': {key: record}}
    clock = [10000]
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 9, 5, tzinfo=timezone.utc))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 5))
    monkeypatch.setattr(schedule.time, 'time', lambda: clock[0])
    monkeypatch.setattr(schedule, 'run_prerace', mock.Mock(side_effect=KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        schedule.run_recovery(state, tmp_path / 'state.json')
    assert record['recovery_pending'] and not record.get('failed_recovery_attempted')
    monkeypatch.setattr(schedule, 'run_prerace', mock.Mock(return_value=1))
    assert schedule.run_recovery(state, tmp_path / 'state.json') == 0
    clock[0] += 7201
    assert schedule.run_recovery(state, tmp_path / 'state.json') == 1
    assert record['failed_recovery_attempted'] and not record['recovery_pending']


def test_prerace_exception_registers_recovery(tmp_path, monkeypatch):
    meeting = {'date': '2026-09-06', 'venue': 'ShaTin'}
    state = {'meetings': {}}
    monkeypatch.setattr(schedule, '_run_prerace_impl', mock.Mock(side_effect=TimeoutError('publication lock')))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **k: tmp_path)
    with pytest.raises(TimeoutError):
        schedule.run_prerace(state, tmp_path / 'state.json', meeting=meeting)
    assert state['meetings']['2026-09-06|ShaTin']['recovery_pending']


def test_recovery_discards_past_hk_meeting(tmp_path, monkeypatch):
    state = {'meetings': {'2026-09-06|ShaTin': {'recovery_pending': True}}}
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 7))
    assert schedule.run_recovery(state, tmp_path / 'state.json') == 0
    assert not state['meetings']['2026-09-06|ShaTin']['recovery_pending']


def test_recovery_exception_settles_one_shot(tmp_path, monkeypatch):
    # Sol r3：普通例外唔可以跳過一次性結算（否則標記過期後會再跑）；KeyboardInterrupt 照舊當中斷。
    key = '2026-09-06|ShaTin'
    record = {'recovery_pending': True, 'last_prerace_exit': 1}
    state = {'meetings': {key: record}}
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 9, 5, tzinfo=timezone.utc))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 9, 5))
    monkeypatch.setattr(schedule.time, 'time', lambda: 10000)
    monkeypatch.setattr(schedule, 'run_prerace', mock.Mock(side_effect=RuntimeError('boom')))
    with pytest.raises(RuntimeError):
        schedule.run_recovery(state, tmp_path / 'state.json')
    assert record['failed_recovery_attempted'] and not record['recovery_pending']
    assert 'recovery_in_progress_ts' not in record


def test_prerace_exception_registers_recovery_when_dir_ambiguous(tmp_path, monkeypatch):
    meeting = {'date': '2026-09-06', 'venue': 'ShaTin'}
    state = {'meetings': {}}
    monkeypatch.setattr(schedule, '_run_prerace_impl', mock.Mock(side_effect=TimeoutError('publication lock')))
    monkeypatch.setattr(schedule, 'meeting_dir_for', mock.Mock(side_effect=RuntimeError('ambiguous meeting dir')))
    with pytest.raises(TimeoutError):
        schedule.run_prerace(state, tmp_path / 'state.json', meeting=meeting)
    assert state['meetings']['2026-09-06|ShaTin']['recovery_pending']


def test_prerace_and_recovery_use_hk_date_after_sydney_midnight(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'now_local', lambda: datetime(2026, 12, 13, 0, 30))
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 12, 12))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **k: tmp_path)
    monkeypatch.setattr(schedule, 'capture_prerace_odds', lambda *a: {'status': 'closed'})
    state = {'meetings': {'2026-12-12|ShaTin': {'recovery_pending': True}}}
    with mock.patch.object(schedule, 'run_prerace', wraps=schedule.run_prerace) as run:
        assert schedule.run_recovery(state, tmp_path / 'state.json') == schedule.EXIT_OK
        run.assert_called_once()
    assert schedule._CONTROL_OUTCOME['reason'] == 'meeting_pools_closed'


def test_l200c_shadow_freezes_snapshot_without_modifying_it(tmp_path, monkeypatch):
    import hkjc_shadow_monitor

    meeting = tmp_path / '2026-12-16_ShaTin'
    snapshot = meeting / 'Prediction_Snapshots' / 'one'
    snapshot.mkdir(parents=True)
    horses = {
        str(n): {'horse_code': f'A00{n}', '_data': {'hk_history': [{'date': '2026-12-10'}]}}
        for n in (1, 2)
    }
    raw = json.dumps({'horses': horses}).encode()
    (snapshot / 'Race_1_Logic.json').write_bytes(raw)
    manifest = {'immutable_prediction_snapshot': True, 'files': [
        {'name': 'Race_1_Logic.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}
    (snapshot / 'manifest.json').write_text(json.dumps(manifest))
    table = tmp_path / 'table.json'
    table.write_text(json.dumps({'horses': {'A001': [{'date': '2026-12-10', 'c': .5}]}}))
    before = datetime(2026, 12, 16, 4, tzinfo=timezone.utc)
    monkeypatch.setattr(hkjc_shadow_monitor, '_first_post_time', lambda _: datetime(2026, 12, 16, 5, tzinfo=timezone.utc))
    target = schedule.write_l200c_shadow(meeting, snapshot, table_path=table, at=before)
    original = target.read_bytes()
    values = json.loads(original)['races']['1']
    assert values['1']['has_value'] and values['1']['source_date'] == '2026-12-10'
    assert not values['2']['has_value'] and values['2']['l200c_delta'] == 0
    table.write_text(json.dumps({'horses': {}}))
    schedule.write_l200c_shadow(meeting, snapshot, table_path=table, at=before)
    assert target.read_bytes() == original
    assert (snapshot / 'Race_1_Logic.json').read_bytes() == raw
    with pytest.raises(ValueError):
        schedule.write_l200c_shadow(meeting, snapshot, table_path=table, at=datetime(2026, 12, 16, 6, tzinfo=timezone.utc))


def test_benter_step_is_non_blocking(tmp_path, monkeypatch):
    import hkjc_benter_stage2 as stage
    messages = []
    monkeypatch.setattr(schedule, 'log', messages.append)
    def fail(*args, **kwargs):
        raise ValueError('missing evidence')
    monkeypatch.setattr(stage, 'run_for_meeting', fail)
    schedule.step_benter_stage2([tmp_path / '2026-12-16_HappyValley'])
    assert any('WARN' in message and 'missing evidence' in message for message in messages)


def test_benter_retry_independent_of_postrace_and_per_meeting_failure(tmp_path, monkeypatch):
    import hkjc_benter_stage2 as stage
    monkeypatch.setattr(schedule, 'HK_RACING', tmp_path)
    for day in ('2026-12-01', '2026-12-03', '2026-12-15', '2026-12-16'):
        meeting = tmp_path / f'{day}_HappyValley'
        meeting.mkdir()
        (meeting / '全日賽果.json').write_text('{}')
    calls = []
    def run(meeting, **kwargs):
        calls.append(meeting.name)
        if meeting.name.startswith('2026-12-03'):
            raise ValueError('old failure')
        return {'skipped': []}
    monkeypatch.setattr(stage, 'run_for_meeting', run)
    meetings = schedule.benter_retry_meetings(date(2026, 12, 16))
    schedule.step_benter_stage2(meetings)
    assert calls == ['2026-12-03_HappyValley', '2026-12-15_HappyValley', '2026-12-16_HappyValley']


def test_exotic_shadow_step_never_breaks_run(tmp_path, monkeypatch):
    import hkjc_exotic_shadow
    messages = []
    monkeypatch.setattr(schedule, 'log', messages.append)
    def fail(_):
        raise RuntimeError('offline')
    monkeypatch.setattr(hkjc_exotic_shadow, 'run_for_meeting', fail)
    schedule.step_exotic_shadow(tmp_path, 'prerace')
    assert any('offline' in text and '⚠️' in text for text in messages)
    monkeypatch.setattr(hkjc_exotic_shadow, 'run_for_meeting', lambda _: {'status': 'no_verified_snapshot'})
    schedule.step_exotic_shadow(tmp_path, 'postrace')
    assert any('no_verified_snapshot' in text and '⚠️' in text for text in messages)


def test_notify_complete_requires_all_parts():
    cases = [({"ok": False, "status": "partial_failure", "sent_parts": 1, "total_parts": 2}, False),
             ({"ok": True, "status": "sent", "sent_parts": 1, "total_parts": 2}, False),
             ({"ok": True, "status": "sent", "sent_parts": 2, "total_parts": 2}, True),
             ({"ok": True, "status": "sent", "sent_parts": 1}, False)]
    for result, expected in cases:
        with mock.patch.object(schedule, "send_message", return_value=result):
            assert schedule.notify("週報", require_complete=True) is expected


def test_jackpot_disabled_by_default_in_offline_tests(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule.subprocess, 'Popen', lambda *a, **k: pytest.fail('network disabled'))
    assert schedule.observe_jackpots_after_lineup(tmp_path)['detail'] == 'disabled'


def test_jackpot_unavailable_never_changes_lineup_result_or_leaks_detail(tmp_path, monkeypatch):
    import hkjc_jackpot_observation as obs
    import wongchoi_paths
    monkeypatch.setenv('WC_HKJC_ODDS_CAPTURE', '1')
    monkeypatch.setattr(wongchoi_paths, 'control_state_root', lambda: tmp_path / 'ctrl')
    meeting = {'date': '2026-10-25', 'venue':'ShaTin', 'course':'ST','url':'fixture'}
    history = []
    logs = []
    monkeypatch.setattr(schedule, 'hk_today', lambda: date(2026, 10, 25))
    monkeypatch.setattr(schedule, 'meeting_dir_for', lambda *a, **k: tmp_path)
    monkeypatch.setattr(schedule, 'capture_prerace_odds', lambda *a: history.append('odds') or {})
    monkeypatch.setattr(schedule, 'collect_speedpro_best_effort', lambda *a: None)
    monkeypatch.setattr(schedule, 'log', logs.append)
    def fail(folder, root, now):
        history.append((folder, root, now.utcoffset().total_seconds()))
        raise RuntimeError('private-data')
    monkeypatch.setattr(obs, 'observe', fail)
    assert schedule.run_lineup({}, tmp_path / 'state.json', meeting=meeting) == schedule.EXIT_OK
    assert schedule._CONTROL_OUTCOME['reason'] == 'not_analysed_yet'
    assert history == ['odds', (tmp_path, tmp_path / 'ctrl', 0)]
    assert any('jackpot observation failed unavailable' in msg for msg in logs)
    assert 'private-data' not in repr(logs)


def test_intraday_dormant_fast_path_never_skips_active_or_upcoming_windows():
    syd = ZoneInfo(schedule.TIMEZONE)
    # Clearly dormant gap (02:01–11:59 Sydney) with wait staying inside gap
    assert schedule._intraday_must_be_dormant(datetime(2026, 12, 20, 6, 0, tzinfo=syd), 900) is True
    # Wait crosses into ShaTin 12:00 window -> must NOT skip
    assert schedule._intraday_must_be_dormant(datetime(2026, 12, 20, 11, 50, tzinfo=syd), 900) is False
    # Active ShaTin afternoon/evening, HappyValley evening, HappyValley post-midnight
    for hour, minute in ((0, 30), (2, 0), (12, 0), (18, 15), (21, 0), (23, 30)):
        at = datetime(2026, 12, 20, hour, minute, tzinfo=syd)
        assert schedule._intraday_must_be_dormant(at, 900) is False
    # Naive datetime, date crossing, DST crossing, or invalid wait -> must NOT skip
    assert schedule._intraday_must_be_dormant(datetime(2026, 12, 20, 6, 0), 900) is False
    assert schedule._intraday_must_be_dormant(datetime(2026, 12, 20, 23, 55, tzinfo=syd), 900) is False
    assert schedule._intraday_must_be_dormant(datetime(2026, 4, 5, 2, 30, tzinfo=syd, fold=0), 3600) is False
    for bad_wait in (True, -1, 3601, float('nan'), '900'):
        assert schedule._intraday_must_be_dormant(datetime(2026, 12, 20, 6, 0, tzinfo=syd), bad_wait) is False


def test_main_intraday_dormant_fast_path_respects_window_and_explicit_flags(tmp_path, monkeypatch, capsys):
    syd = ZoneInfo(schedule.TIMEZONE)
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(schedule, "LOCK_WAIT_SECONDS", 900)
    monkeypatch.setattr(schedule, "now_local", lambda: datetime(2026, 12, 20, 6, 0, tzinfo=syd))
    monkeypatch.setattr(schedule, "_acquire_lock", lambda *a, **k: pytest.fail("must not touch lock"))
    code = schedule.main(["--mode", "intraday", "--state-file", str(state_path), "--control-json"])
    assert code == schedule.EXIT_OK
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert payload == {"exit_code": 0, "mode": "intraday", "reason": "no_intraday_meeting", "status": "dormant"}
    assert not state_path.with_suffix(".lock").exists()

    # Active race window must proceed to the lock path (never skip)
    called = []
    monkeypatch.setattr(schedule, "now_local", lambda: datetime(2026, 12, 20, 15, 0, tzinfo=syd))
    monkeypatch.setattr(schedule, "_acquire_lock", lambda *a, **k: called.append("lock") or 0.0)
    monkeypatch.setattr(schedule, "run_intraday", lambda *a, **k: schedule.EXIT_OK)
    assert schedule.main(["--mode", "intraday", "--state-file", str(state_path)]) == schedule.EXIT_OK
    assert called == ["lock"]

    # Explicit --force or --meeting-url must bypass dormant fast-path even at 06:00
    monkeypatch.setattr(schedule, "now_local", lambda: datetime(2026, 12, 20, 6, 0, tzinfo=syd))
    called.clear()
    assert schedule.main(["--mode", "intraday", "--force", "--state-file", str(state_path)]) == schedule.EXIT_OK
    assert called == ["lock"]
    called.clear()
    monkeypatch.setattr(schedule, "_meeting_from_url", lambda url: {"date": "2026-12-20", "venue": "ShaTin", "course": "ST", "url": url})
    assert schedule.main(["--mode", "intraday", "--meeting-url", "https://example.invalid", "--state-file", str(state_path)]) == schedule.EXIT_OK
    assert called == ["lock"]


def test_reported_meeting_with_unsettled_evidence_stays_pending(tmp_path, monkeypatch):
    meeting = tmp_path / "2026-12-20_ShaTin"
    meeting.mkdir()
    (meeting / "Race_1_Logic.json").write_text("{}")
    (meeting / "HKJC_Reflection_Report.md").write_text("done")
    monkeypatch.setattr(schedule, "HK_RACING", tmp_path)
    today = date(2026, 12, 23)
    assert schedule.pending_postrace_meetings(today=today, state={"meetings": {}}) == []
    state = {"meetings": {meeting.name: {"settlement_retry": True}}}
    assert schedule.pending_postrace_meetings(today=today, state=state) == [meeting]


def test_marker_io_error_never_blocks_recovery(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, "_fixed_pending", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    monkeypatch.setattr(schedule, "LOCK_WAIT_SECONDS", 0)
    ran = []
    monkeypatch.setattr(schedule, "run_recovery", lambda *a: ran.append(True) or schedule.EXIT_OK)
    schedule.main(["--mode", "recovery", "--state-file", str(tmp_path / "state.json")])
    assert ran and schedule._CONTROL_OUTCOME["status"] == "partial"


def test_dashboard_retry_alerts_once_then_finishes_owed_followup(tmp_path, monkeypatch):
    meeting = tmp_path / "2026-12-20_ShaTin"
    meeting.mkdir()
    state = {"meetings": {}, "postrace_followup": [str(meeting)],
             "pending_dashboard_refresh": {"meeting_dirs": [str(meeting)]}}
    state_path = tmp_path / "state.json"
    sent, delivered, updates = [], [False, True], []
    monkeypatch.setattr(schedule, "HK_RACING", tmp_path)
    monkeypatch.setattr(schedule, "step_benter_stage2", lambda *a: None)
    monkeypatch.setattr(schedule, "benter_retry_meetings", lambda: [])
    monkeypatch.setattr(schedule, "update_pit_sections_async", lambda: updates.append("pit"))
    monkeypatch.setattr(schedule, "update_calibration_shadow_async", lambda: updates.append("cal"))
    monkeypatch.setattr(schedule, "notify", lambda text, **k: sent.append(text) or (delivered.pop(0) if delivered else True))
    monkeypatch.setattr(schedule, "notify_key", lambda key, text, **k: sent.append(text) or "sent")
    monkeypatch.setattr(schedule, "publish_dashboard_meetings", lambda *a: (1, "down"))
    for _ in range(3):          # 第一次發送失敗要再試；成功之後唔再推
        assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    assert len(sent) == 2
    monkeypatch.setattr(schedule, "publish_dashboard_meetings", lambda *a: (0, ""))
    assert schedule.run_postrace(state, state_path) == schedule.EXIT_OK
    assert "覆盤完成" in sent[-1] and updates == ["pit", "cal"]
    assert "postrace_followup" not in state
    # 網站已更新但收尾之前斷咗：只剩欠帳都要補做
    schedule.save_state(state_path, {**state, "postrace_followup": [str(meeting)]})
    assert schedule.run_postrace(schedule.load_state(state_path), state_path) == schedule.EXIT_OK
    assert updates == ["pit", "cal"]
    assert "postrace_followup" not in schedule.load_state(state_path)


def test_watch_state_write_failure_does_not_create_legacy_sent(tmp_path, k221_transport, monkeypatch):
    sent, _ = k221_transport
    original = schedule.racing_telegram._write_notice
    def fail(*args, **kwargs):
        raise PermissionError('test')
    monkeypatch.setattr(schedule.racing_telegram, '_write_notice', fail)
    state_path = tmp_path / 'state.json'
    state = schedule.load_state(state_path)
    schedule.run_watch(state, state_path, meeting=WATCH_MEETING)
    monkeypatch.setattr(schedule.racing_telegram, '_write_notice', original)
    state = schedule.load_state(state_path)
    schedule.run_watch(state, state_path, meeting=WATCH_MEETING)
    assert len(sent) == 1


def test_watch_legacy_marker_survives_failed_migration(tmp_path, k221_transport, monkeypatch):
    """覆核甲 3：舊 racecard_available 等於賽日，首次登記共用通知帳失敗 → 唔可以標已遷移；恢復後都唔重發。"""
    sent, _ = k221_transport
    key = f"{WATCH_MEETING['date']}|{WATCH_MEETING['venue']}"
    state_path = tmp_path / 'state.json'
    state = schedule.load_state(state_path)
    state["notifications"]["racecard_available"] = key          # 舊版通知標記（真實帳本格式）
    schedule.save_state(state_path, state)
    original = schedule.racing_telegram._write_notice
    def fail(*args, **kwargs):
        raise PermissionError('test')
    monkeypatch.setattr(schedule.racing_telegram, '_write_notice', fail)
    schedule.run_watch(schedule.load_state(state_path), state_path, meeting=WATCH_MEETING)
    assert not schedule.load_state(state_path)["notifications"].get("racecard_notice_migrated")
    monkeypatch.setattr(schedule.racing_telegram, '_write_notice', original)
    schedule.run_watch(schedule.load_state(state_path), state_path, meeting=WATCH_MEETING)
    schedule.run_watch(schedule.load_state(state_path), state_path, meeting=WATCH_MEETING)
    assert sent == []
    assert schedule.load_state(state_path)["notifications"]["racecard_notice_migrated"] is True
    assert schedule.racing_telegram.notice_status(f"hkjc-racecard:{key}") == "sent"


def test_watch_legacy_marker_survives_unreadable_notice(tmp_path, k221_transport, monkeypatch):
    sent, _ = k221_transport
    state_path = tmp_path / 'state.json'
    state = schedule.load_state(state_path)
    state['notifications']['racecard_available'] = f"{WATCH_MEETING['date']}|{WATCH_MEETING['venue']}"
    schedule.save_state(state_path, state)
    original = schedule.racing_telegram._read_notice
    monkeypatch.setattr(schedule.racing_telegram, '_read_notice', lambda path: {'state': 'pending', 'status': 'corrupt_state'})
    schedule.run_watch(schedule.load_state(state_path), state_path, meeting=WATCH_MEETING)
    assert not schedule.load_state(state_path)['notifications'].get('racecard_notice_migrated')
    monkeypatch.setattr(schedule.racing_telegram, '_read_notice', original)
    schedule.run_watch(schedule.load_state(state_path), state_path, meeting=WATCH_MEETING)
    assert sent == []


# ── 賽後：結算待辦、入庫重試、影子帳獨立重試 ─────────────────────────
POSTRACE_DAY = "2026-12-20"
POSTRACE_EVENT = f"{POSTRACE_DAY}|ShaTin"


def _postrace_env(tmp_path, monkeypatch, *, store_ok=lambda: True, reflector=None, shadow_code=0):
    """假賽後環境：記低每個子程序／入庫／結算；報告由假覆盤寫。"""
    root = tmp_path / "racing"
    meeting = root / f"{POSTRACE_DAY}_ShaTin"
    meeting.mkdir(parents=True)
    (meeting / "Race_1_Logic.json").write_text("{}")
    calls = {"cmd": [], "store": 0, "settle": [], "notify": []}

    def run_cmd(cmd, **_):
        calls["cmd"].append(Path(cmd[1]).name)
        if Path(cmd[1]) == schedule.REFLECTOR:
            if reflector:
                reflector()
            (meeting / "HKJC_Reflection_Report.md").write_text("done")
        if Path(cmd[1]) in (schedule.SHADOW_MONITOR, schedule.REVERSE_BIAS_SHADOW):
            return shadow_code, "shadow down" if shadow_code else '{"status": "settled"}'
        return 0, ""

    def store(_):
        calls["store"] += 1
        return {"stored": {"status": "ok"} if store_ok() else {"status": "failed", "error": "db down"}}

    monkeypatch.setattr(schedule, "HK_RACING", root)
    monkeypatch.setattr(schedule, "hk_today", lambda: date(2026, 12, 23))
    monkeypatch.setattr(schedule, "run_cmd", run_cmd)
    monkeypatch.setattr(schedule, "store_meeting_results", store)
    monkeypatch.setattr(schedule, "record_settlement_for_event",
                        lambda **kw: calls["settle"].append(kw) or {"status": "created"})
    monkeypatch.setattr(schedule, "capture_postrace_artifacts", lambda *a, **k: ())
    monkeypatch.setattr(schedule, "notify", lambda text, **k: calls["notify"].append(text) or True)
    monkeypatch.setattr(schedule, "notify_key", lambda key, text, **k: calls["notify"].append(text) or "sent")
    for name in ("step_benter_stage2", "mirror_meeting", "step_exotic_shadow", "update_post_review_async",
                 "forward_tracker_remind", "update_pit_sections_async", "update_calibration_shadow_async",
                 "log_incomplete_results"):
        monkeypatch.setattr(schedule, name, lambda *a, **k: {})
    monkeypatch.setattr(schedule, "benter_retry_meetings", lambda: [])
    monkeypatch.setattr(schedule, "refresh_dashboard_after_results", lambda *a, **k: True)
    return meeting, calls


def _deployed_state(meeting, snapshot="snap-A"):
    return {"meetings": {POSTRACE_EVENT: {"latest_snapshot": str(meeting / snapshot),
                                          "latest_evidence": {"decision_id": "wc:hkjc:decision:A"}}},
            "notifications": {}}


def test_postrace_marks_settlement_owed_before_reflector(tmp_path, monkeypatch):
    """報告寫完、證據未入帳之前斷咗：下次照補，唔可以因為有報告就當做完。"""
    def crash():
        (meeting / "HKJC_Reflection_Report.md").write_text("done")
        raise KeyboardInterrupt
    meeting, calls = _postrace_env(tmp_path, monkeypatch, reflector=lambda: crash())
    state_path = tmp_path / "state.json"
    with pytest.raises(KeyboardInterrupt):
        schedule.run_postrace(_deployed_state(meeting), state_path)
    saved = schedule.load_state(state_path)
    assert schedule.pending_postrace_meetings(state=saved) == [meeting]


def test_store_failure_retries_store_only_without_resealing(tmp_path, monkeypatch):
    """證據封咗但入庫失敗：下次只重試入庫，唔重跑覆盤、唔重封（總帳變咗都唔重封）；入庫成功先清。"""
    ok = iter([False, False, True])
    meeting, calls = _postrace_env(tmp_path, monkeypatch, store_ok=lambda: next(ok))
    state_path = tmp_path / "state.json"
    state = _deployed_state(meeting)
    assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    assert state["meetings"][meeting.name]["results_store_pending"] is True
    ledger = state_path.parent / schedule.DEFAULT_SHADOW_LEDGER_NAME
    ledger.write_text("總帳之後變咗")
    assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    assert schedule.run_postrace(state, state_path) == schedule.EXIT_OK
    assert calls["store"] == 3 and len(calls["settle"]) == 1
    assert calls["cmd"].count(schedule.REFLECTOR.name) == 1
    assert "results_store_pending" not in state["meetings"][meeting.name]
    assert schedule.pending_postrace_meetings(state=state) == []


def test_shadow_settlement_retried_independently_then_expires_once(tmp_path, monkeypatch):
    """影子帳結算失敗：十四日窗內獨立重試（唔重跑覆盤、唔重封）；過咗窗停試，只報一次。"""
    meeting, calls = _postrace_env(tmp_path, monkeypatch, shadow_code=1)
    state_path = tmp_path / "state.json"
    state = _deployed_state(meeting)
    assert schedule.run_postrace(state, state_path) == schedule.EXIT_OK
    record = state["meetings"][meeting.name]
    assert record["shadow_monitor"]["status"] == "pending"
    assert record["reverse_bias_shadow"]["status"] == "settlement_pending"
    assert schedule.pending_postrace_meetings(state=state) == []      # 覆盤本身已完成
    calls["cmd"].clear()
    assert schedule.run_postrace(state, state_path) == schedule.EXIT_OK   # 窗內再試，仍然失敗
    assert calls["cmd"] == [schedule.SHADOW_MONITOR.name, schedule.REVERSE_BIAS_SHADOW.name]
    monkeypatch.setattr(schedule, "hk_today", lambda: date(2027, 1, 4))         # 第 15 日
    calls["cmd"].clear()
    for _ in range(2):
        schedule.run_postrace(state, state_path)
    assert calls["cmd"] == [] and len(calls["settle"]) == 1
    expired = [text for text in calls["notify"] if "停止重試" in text]
    assert len(expired) == 1 and meeting.name in expired[0]
    assert record["shadow_monitor"]["status"] == "expired"


def test_shadow_retry_success_marks_settled(tmp_path, monkeypatch):
    meeting, calls = _postrace_env(tmp_path, monkeypatch)
    (meeting / "HKJC_Reflection_Report.md").write_text("done")
    state = {"meetings": {meeting.name: {"shadow_monitor": {"status": "pending"}}}}
    assert schedule.run_postrace(state, tmp_path / "state.json") == schedule.EXIT_OK
    assert calls["cmd"] == [schedule.SHADOW_MONITOR.name]
    assert state["meetings"][meeting.name]["shadow_monitor"]["status"] == "settled"


def test_results_stored_accepts_database_only_status():
    assert schedule._results_stored({"stored": {"status": "no_results"}})
    assert not schedule._results_stored({"stored": {"status": "failed"}})
    assert not schedule._results_stored({})


def test_results_stored_requires_successful_stats():
    assert not schedule._results_stored({'stored': {'status': 'ok'}, 'stats': {'exit': 1}})
    assert not schedule._results_stored({'stored': {'status': 'ok'}, 'stats': {'error': 'disk'}})
    assert schedule._results_stored({'stored': {'status': 'ok'}, 'stats': {'exit': 0}})


def test_store_interruption_resumes_followup_after_success(tmp_path, monkeypatch):
    meeting, calls = _postrace_env(tmp_path, monkeypatch)
    state_path = tmp_path / 'state.json'
    state = _deployed_state(meeting)
    monkeypatch.setattr(schedule, 'store_meeting_results', lambda _: (_ for _ in ()).throw(KeyboardInterrupt()))
    with pytest.raises(KeyboardInterrupt):
        schedule.run_postrace(state, state_path)
    saved = schedule.load_state(state_path)
    assert str(meeting) in saved['postrace_followup']
    assert not calls['notify']
    steps = []
    monkeypatch.setattr(schedule, 'store_meeting_results', lambda _: {'stored': {'status': 'ok'}})
    monkeypatch.setattr(schedule, 'update_pit_sections_async', lambda: steps.append('sections'))
    assert schedule.run_postrace(saved, state_path) == schedule.EXIT_OK
    assert steps == ['sections'] and len(calls['notify']) == 1
    assert schedule.run_postrace(saved, state_path) == schedule.EXIT_OK
    assert len(calls['notify']) == 1


def test_reverse_bias_no_results_remains_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'run_cmd', lambda *a, **k: (0, '{"status": "no_results"}'))
    record = {}
    assert not schedule._settle_shadow('reverse_bias_shadow', tmp_path, tmp_path / 'state.json', record)
    assert record['reverse_bias_shadow']['status'] == 'settlement_pending'


def test_postrace_recovers_review_and_dashboard_after_store_interruption(tmp_path, monkeypatch):
    meeting, calls = _postrace_env(tmp_path, monkeypatch)
    state_path = tmp_path / 'state.json'
    updates = []
    monkeypatch.setattr(schedule, 'update_post_review_async', lambda paths: (_ for _ in ()).throw(KeyboardInterrupt()))
    monkeypatch.setattr(schedule, 'refresh_dashboard_after_results', lambda *a, **k: updates.append('dashboard') or True)
    with pytest.raises(KeyboardInterrupt):
        schedule.run_postrace(_deployed_state(meeting), state_path)
    monkeypatch.setattr(schedule, 'update_post_review_async', lambda paths: updates.append('review'))
    schedule.run_postrace(schedule.load_state(state_path), state_path)
    assert updates == ['review', 'dashboard']


def test_postrace_notification_not_repeated_after_interruption(tmp_path, monkeypatch, k221_transport):
    notify_key = schedule.notify_key
    meeting, calls = _postrace_env(tmp_path, monkeypatch)
    sent, _ = k221_transport
    monkeypatch.setattr(schedule, 'notify_key', notify_key)
    original_save = schedule.save_state
    def interrupt_after_notice(path, state):
        if state.get('postrace_followup') == []:
            raise KeyboardInterrupt()
        return original_save(path, state)
    monkeypatch.setattr(schedule, 'save_state', interrupt_after_notice)
    state_path = tmp_path / 'state.json'
    with pytest.raises(KeyboardInterrupt):
        schedule.run_postrace(_deployed_state(meeting), state_path)
    monkeypatch.setattr(schedule, 'save_state', original_save)
    schedule.run_postrace(schedule.load_state(state_path), state_path)
    assert len(sent) == 1


def test_shadow_expiry_uses_per_meeting_deduplication(tmp_path, monkeypatch):
    key = '2026-12-20_ShaTin'
    state = {'meetings': {key: {'reverse_bias_shadow': {'status': 'settlement_pending'}}}}
    notices = []
    monkeypatch.setattr(schedule, 'notify_key', lambda k, text, **kw: notices.append(k) or 'sent')
    monkeypatch.setattr(schedule, 'notify', lambda *a, **kw: pytest.fail('必須用 notify_once'))
    schedule.retry_shadow_settlements(state, tmp_path / 'state.json', skip=set(), today=date(2027, 1, 4))
    assert notices == [f'hkjc-shadow-expired:{key}']
    assert state['meetings'][key]['reverse_bias_shadow']['status'] == 'expired'


def test_postrace_notification_pending_does_not_block_batch_updates(tmp_path, monkeypatch):
    meeting, calls = _postrace_env(tmp_path, monkeypatch)
    updates = []
    monkeypatch.setattr(schedule, 'update_pit_sections_async', lambda: updates.append('pit'))
    monkeypatch.setattr(schedule, 'update_calibration_shadow_async', lambda: updates.append('cal'))
    monkeypatch.setattr(schedule, 'notify_key', lambda *a, **k: 'pending')
    state = _deployed_state(meeting)
    assert schedule.run_postrace(state, tmp_path / 'state.json') == schedule.EXIT_OK
    assert updates == ['pit', 'cal']
    assert str(meeting) in state['postrace_followup']
    assert schedule.run_postrace(state, tmp_path / 'state.json') == schedule.EXIT_OK
    assert updates == ['pit', 'cal']


def test_postrace_notification_identifies_missing_race(tmp_path, monkeypatch):
    meeting, calls = _postrace_env(tmp_path, monkeypatch)
    (meeting / 'Race_2_Logic.json').write_text('{}')
    monkeypatch.setattr(schedule, 'log_incomplete_results', lambda: None)
    monkeypatch.syspath_prepend(str(schedule.RESULTS_DB_SCRIPTS))
    import hkjc_results_db
    monkeypatch.setattr(hkjc_results_db, 'load_full_day_results', lambda _: {})
    monkeypatch.setattr(hkjc_results_db, 'valid_races', lambda _: {'1'})
    (meeting / 'test全日賽果.json').write_text('{}')
    assert schedule.run_postrace(_deployed_state(meeting), tmp_path / 'state.json') == schedule.EXIT_OK
    assert any('欠第 2 場賽果' in text for text in calls['notify'])


@pytest.mark.parametrize('interrupted', ['pit', 'cal'])
def test_postrace_batch_updates_resume_after_interruption(tmp_path, monkeypatch, interrupted):
    meeting, _ = _postrace_env(tmp_path, monkeypatch)
    state_path = tmp_path / 'state.json'
    updates = []
    def update(name):
        updates.append(name)
        if name == interrupted:
            raise KeyboardInterrupt()
    monkeypatch.setattr(schedule, 'update_pit_sections_async', lambda: update('pit'))
    monkeypatch.setattr(schedule, 'update_calibration_shadow_async', lambda: update('cal'))
    with pytest.raises(KeyboardInterrupt):
        schedule.run_postrace(_deployed_state(meeting), state_path)
    updates.clear()
    monkeypatch.setattr(schedule, 'update_pit_sections_async', lambda: updates.append('pit'))
    monkeypatch.setattr(schedule, 'update_calibration_shadow_async', lambda: updates.append('cal'))
    assert schedule.run_postrace(schedule.load_state(state_path), state_path) == schedule.EXIT_OK
    assert updates == ['pit', 'cal']


def test_failed_review_retry_does_not_restart_batch_updates(tmp_path, monkeypatch):
    meeting, _ = _postrace_env(tmp_path, monkeypatch)
    state_path = tmp_path / 'state.json'
    updates = []
    monkeypatch.setattr(schedule, 'update_pit_sections_async', lambda: updates.append('pit'))
    monkeypatch.setattr(schedule, 'update_calibration_shadow_async', lambda: updates.append('cal'))
    monkeypatch.setattr(schedule, 'update_post_review_async', lambda paths: False)
    state = _deployed_state(meeting)
    for _ in range(3):
        assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    monkeypatch.setattr(schedule, 'update_post_review_async', lambda paths: True)
    assert schedule.run_postrace(state, state_path) == schedule.EXIT_OK
    assert updates == ['pit', 'cal']
