from __future__ import annotations

import os

import json
import sys
from datetime import date, datetime
from pathlib import Path
from unittest import mock


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import hkjc_daily_schedule as schedule  # noqa: E402


def _meeting(root: Path, name: str = "2026-10-07_HappyValley") -> Path:
    meeting = root / name
    meeting.mkdir(parents=True)
    (meeting / "Race_1_Logic.json").write_text(
        '{"horses":{"1":{"python_auto":{"rank":1,"ability_score":70}}}}',
        encoding="utf-8",
    )
    return meeting


def test_intraday_scan_and_venue_windows(tmp_path: Path) -> None:
    hv = _meeting(tmp_path)
    st = _meeting(tmp_path, "2026-10-11_ShaTin")
    old = _meeting(tmp_path, "2026-10-04_ShaTin")
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        assert schedule.intraday_meeting_dirs(today=date(2026, 10, 7)) == [hv]
        assert set(schedule.intraday_meeting_dirs(today=date(2026, 10, 11))) == {st}
    assert schedule.intraday_window(hv, at=datetime(2026, 10, 7, 18, 14)) is False
    assert schedule.intraday_window(hv, at=datetime(2026, 10, 7, 18, 15)) is True
    assert schedule.intraday_window(hv, at=datetime(2026, 10, 8, 1, 30)) is True
    assert schedule.intraday_window(old, at=datetime(2026, 10, 7, 14, 0)) is False


def test_intraday_is_dormant_without_eligible_meeting(tmp_path: Path) -> None:
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    with (
        mock.patch.object(schedule, "HK_RACING", tmp_path),
        mock.patch.object(schedule, "run_cmd") as run,
        mock.patch.object(schedule, "log"),
    ):
        assert schedule.run_intraday(
            state,
            state_path,
            at=datetime(2026, 10, 7, 20, 0),
        ) == schedule.EXIT_OK
    run.assert_not_called()
    assert schedule._CONTROL_OUTCOME["status"] == "dormant"


def test_intraday_freezes_shadow_and_notifies_only_new_reverse_risk(tmp_path: Path) -> None:
    meeting = _meeting(tmp_path)
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)

    def fake_run(command: list[str], **_kwargs):
        if Path(command[1]) == schedule.FAST_RESULTS:
            Path(command[3]).write_text(
                json.dumps({"1": {"results": [{"pos": str(i)} for i in range(1, 5)]}}),
                encoding="utf-8",
            )
            return 0, "extracted"
        return 0, json.dumps(
            {
                "status": "snapshot_created",
                "snapshot": str(meeting / "Prediction_Snapshots/Reverse_Bias/example.json"),
                "completed_prefix": [1, 2],
                "reverse_bias_targets": [3, 4],
                "candidate_applied_races": [3, 4],
                "live_score_changed": False,
            }
        )

    with (
        mock.patch.object(schedule, "HK_RACING", tmp_path),
        mock.patch.object(schedule, "run_cmd", side_effect=fake_run) as run,
        mock.patch.object(schedule, "notify") as notify,
        mock.patch.object(schedule, "log"),
    ):
        assert schedule.run_intraday(
            state,
            state_path,
            at=datetime(2026, 10, 7, 20, 0),
        ) == schedule.EXIT_OK

    assert run.call_count == 2
    notify.assert_called_once()
    record = state["meetings"][meeting.name]["reverse_bias_shadow"]
    assert record["candidate_applied_races"] == [3, 4]
    assert record["live_score_changed"] is False
    assert json.loads(state_path.read_text())["meetings"][meeting.name][
        "reverse_bias_shadow"
    ]["status"] == "snapshot_created"


def test_postrace_settles_reverse_bias_into_separate_ledger(tmp_path: Path) -> None:
    meeting = _meeting(tmp_path, "2026-10-04_ShaTin")
    (meeting / "HKJC_Reflection_Report.md").write_text("done", encoding="utf-8")
    (meeting / f"{meeting.name}_全日賽果.json").write_text('{"1":{"results":[]}}')
    state_dir = tmp_path / ".agents/skills/hkjc_racing/hkjc_daily_auto/state"
    state_dir.mkdir(parents=True)
    state_path = state_dir / "state.json"
    warm = tmp_path / "warm"
    warm.mkdir()
    state = schedule.load_state(state_path)

    def fake_run(command: list[str], **_kwargs):
        if "--ledger" in command:
            ledger = Path(command[command.index("--ledger") + 1])
            ledger.write_text('{"summary":{"active_races":0}}', encoding="utf-8")
        return 0, "{}"

    with (
        mock.patch.dict(os.environ, {"WC_WARM_ARCHIVE_ROOT": str(warm)}),
        mock.patch.object(schedule.os.path, "ismount", side_effect=lambda p: Path(p) == warm),
        mock.patch.object(schedule, "pending_postrace_meetings", return_value=[meeting]),
        mock.patch.object(schedule, "run_cmd", side_effect=fake_run) as run,
        mock.patch.object(schedule, "record_settlement_for_event", return_value={"ok": True}) as settle,
        mock.patch.object(schedule, "mirror_meeting", return_value={"status": "ok"}),
        mock.patch.object(schedule, "store_meeting_results", return_value={"stored": 1}),
        mock.patch.object(schedule, "refresh_dashboard_after_results", return_value=True),
        mock.patch.object(schedule, "notify"),
        mock.patch.object(schedule, "log"),
    ):
        assert schedule.run_postrace(state, state_path) == schedule.EXIT_OK

    reverse_calls = [
        call.args[0]
        for call in run.call_args_list
        if len(call.args[0]) > 1 and Path(call.args[0][1]) == schedule.REVERSE_BIAS_SHADOW
    ]
    assert len(reverse_calls) == 1
    rail_calls = [
        call.args[0]
        for call in run.call_args_list
        if len(call.args[0]) > 1 and Path(call.args[0][1]) == schedule.RAIL_DRAW_REFRESH
    ]
    assert len(rail_calls) == 1
    assert "--settle" in reverse_calls[0]
    reverse_ledger = state_path.parent / schedule.DEFAULT_REVERSE_BIAS_LEDGER_NAME
    captured = settle.call_args.kwargs["artifacts"]
    assert reverse_ledger not in captured
    assert {path.name for path in captured} == {
        "HKJC_Reflection_Report.md", f"{meeting.name}_全日賽果.json",
        schedule.DEFAULT_SHADOW_LEDGER_NAME, schedule.DEFAULT_REVERSE_BIAS_LEDGER_NAME,
    }
    assert all(path.parent.name == meeting.name for path in captured)
    reverse_copy = next(path for path in captured if path.name == reverse_ledger.name)
    before = reverse_copy.read_bytes()
    reverse_ledger.write_text('updated next meeting')
    assert reverse_copy.read_bytes() == before
    assert state["meetings"][meeting.name]["reverse_bias_shadow"]["status"] == "settled"
    assert state["meetings"][meeting.name]["rail_draw_history"]["status"] == "refreshed"


def test_post_review_starts_when_dashboard_refresh_fails(tmp_path: Path) -> None:
    meeting = _meeting(tmp_path, "2026-10-04_ShaTin")
    (meeting / "HKJC_Reflection_Report.md").write_text("done", encoding="utf-8")
    (meeting / f"{meeting.name}_全日賽果.json").write_text('{"1":{"results":[]}}')
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    with (
        mock.patch.object(schedule, "pending_postrace_meetings", return_value=[meeting]),
        mock.patch.object(schedule, "run_cmd", return_value=(0, "{}")),
        mock.patch.object(schedule, "record_settlement_for_event", return_value={"ok": True}),
        mock.patch.object(schedule, "capture_postrace_artifacts", return_value=[]),
        mock.patch.object(schedule, "mirror_meeting", return_value={"status": "ok"}),
        mock.patch.object(schedule, "store_meeting_results", return_value={"stored": 1}),
        mock.patch.object(schedule, "refresh_dashboard_after_results", return_value=False),
        mock.patch.object(schedule, "update_post_review_async") as review,
        mock.patch.object(schedule, "notify"),
        mock.patch.object(schedule, "log"),
    ):
        assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    review.assert_called_once_with([meeting])


def _rows():
    return [{"pos": str(n), "horse_no": str(n), "horse_name": f"馬{n}"} for n in (1, 2, 3)]


def _recent_meeting(root: Path, days_ago: int = 2) -> Path:
    from datetime import timedelta
    meeting = _meeting(root, f"{(schedule.hk_today() - timedelta(days=days_ago)).isoformat()}_ShaTin")
    (meeting / "Race_2_Logic.json").write_text("{}", encoding="utf-8")
    (meeting / f"{meeting.name}_全日賽果.json").write_text(json.dumps({"1": {"results": _rows()}}))  # 缺 R2
    return meeting


def test_refetch_supersedes_once_a_day_and_flags_only_new_races(tmp_path: Path) -> None:
    sys.path.insert(0, str(schedule.RESULTS_DB_SCRIPTS))
    import hkjc_results_db as db
    meeting = _recent_meeting(tmp_path)
    target = meeting / f"{meeting.name}_全日賽果.json"
    state, state_path = {"meetings": {}}, tmp_path / "state.json"

    def fake_run(command, **_kwargs):
        assert Path(command[1]) == schedule.FAST_RESULTS and Path(command[3]) == target
        db.install_results(target, {"2": {"results": _rows()}})   # 同 CLI 一樣經 install_results 寫
        return 0, ""

    with mock.patch.object(schedule, "run_cmd", side_effect=fake_run) as run, mock.patch.object(schedule, "log"):
        schedule.refetch_incomplete_results(state, state_path, [meeting])
        schedule.refetch_incomplete_results(state, state_path, [meeting])   # 已齊 + 今日抓過：唔再抓
    assert run.call_count == 1
    assert state["meetings"][meeting.name]["results_superseded"] is True
    assert [p.name for p in meeting.glob("*全日賽果.json")] == [target.name]
    assert len(list((meeting / db.SUPERSEDED_DIR).iterdir())) == 1
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        (meeting / "HKJC_Reflection_Report.md").write_text("done", encoding="utf-8")
        assert schedule.pending_postrace_meetings(state=state) == [meeting]   # 有報告都重排覆盤


def test_refetch_that_is_not_more_complete_changes_nothing(tmp_path: Path) -> None:
    meeting = _recent_meeting(tmp_path)
    before = (meeting / f"{meeting.name}_全日賽果.json").read_bytes()
    state = {"meetings": {}}
    with mock.patch.object(schedule, "run_cmd", return_value=(1, "network")) as run, \
            mock.patch.object(schedule, "log"):
        schedule.refetch_incomplete_results(state, tmp_path / "state.json", [meeting])
        schedule.refetch_incomplete_results(state, tmp_path / "state.json", [meeting])
    assert run.call_count == 1                                           # 每個香港日最多一次
    assert "results_superseded" not in state["meetings"][meeting.name]
    assert (meeting / f"{meeting.name}_全日賽果.json").read_bytes() == before


def test_complete_or_current_meetings_are_not_refetched(tmp_path: Path) -> None:
    complete = _recent_meeting(tmp_path)
    (complete / f"{complete.name}_全日賽果.json").write_text(
        json.dumps({"1": {"results": _rows()}, "2": {"results": _rows()}}))
    today = _recent_meeting(tmp_path, days_ago=0)
    state = {"meetings": {}}
    with mock.patch.object(schedule, "run_cmd") as run, mock.patch.object(schedule, "log"):
        schedule.refetch_incomplete_results(state, tmp_path / "state.json", [complete, today])
    run.assert_not_called()
    assert state["meetings"] == {}


def test_rerun_after_supersede_does_not_archive_the_meeting_again(tmp_path: Path) -> None:
    meeting = _meeting(tmp_path, "2026-10-04_ShaTin")
    (meeting / "HKJC_Reflection_Report.md").write_text("done", encoding="utf-8")
    (meeting / f"{meeting.name}_全日賽果.json").write_text(json.dumps({"1": {"results": _rows()}}))
    evidence = {"settlement_id": "已封存"}
    state = {"meetings": {meeting.name: {"settlement_evidence": evidence, "results_superseded": True}}}
    with (
        mock.patch.object(schedule, "benter_retry_meetings", return_value=[]),
        mock.patch.object(schedule, "step_benter_stage2"),
        mock.patch.object(schedule, "pending_postrace_meetings", return_value=[meeting]),
        mock.patch.object(schedule, "run_cmd", return_value=(0, "{}")),
        mock.patch.object(schedule, "capture_postrace_artifacts") as capture,
        mock.patch.object(schedule, "record_settlement_for_event") as record,
        mock.patch.object(schedule, "mirror_meeting", return_value={"status": "ok"}),
        mock.patch.object(schedule, "store_meeting_results", return_value={"stored": {"copied": 1}}) as store,
        mock.patch.object(schedule, "step_exotic_shadow"),
        mock.patch.object(schedule, "update_post_review_async"),
        mock.patch.object(schedule, "forward_tracker_remind"),
        mock.patch.object(schedule, "refresh_dashboard_after_results", return_value=True),
        mock.patch.object(schedule, "update_pit_sections_async"),
        mock.patch.object(schedule, "update_calibration_shadow_async"),
        mock.patch.object(schedule, "notify"),
        mock.patch.object(schedule, "log"),
    ):
        schedule.run_postrace(state, tmp_path / "state.json")
    capture.assert_not_called()
    record.assert_not_called()
    store.assert_called_once_with(meeting)                                # 資料庫照跟新檔
    assert state["meetings"][meeting.name]["settlement_evidence"] == evidence
    assert "results_superseded" not in state["meetings"][meeting.name]
