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
sys.path.insert(0, str(HERE))
from verified_fixture import official_meeting  # noqa: E402


def _official(meeting: Path) -> Path:
    return official_meeting(meeting, {1: [{"pos": str(n), "horse_no": str(n), "horse_name": f"馬{n}"} for n in (1, 2, 3)]},
                            name=f"{meeting.name}_全日賽果.json")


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
    _official(meeting)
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
        mock.patch.object(schedule, "store_meeting_results", return_value={"stored": {"status": "ok"}}),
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
    _official(meeting)
    state_path = tmp_path / "state.json"
    state = schedule.load_state(state_path)
    with (
        mock.patch.object(schedule, "pending_postrace_meetings", return_value=[meeting]),
        mock.patch.object(schedule, "run_cmd", return_value=(0, "{}")),
        mock.patch.object(schedule, "record_settlement_for_event", return_value={"ok": True}),
        mock.patch.object(schedule, "capture_postrace_artifacts", return_value=[]),
        mock.patch.object(schedule, "mirror_meeting", return_value={"status": "ok"}),
        mock.patch.object(schedule, "store_meeting_results", return_value={"stored": {"status": "ok"}}),
        mock.patch.object(schedule, "refresh_dashboard_after_results", return_value=False),
        mock.patch.object(schedule, "update_post_review_async") as review,
        mock.patch.object(schedule, "notify"),
        mock.patch.object(schedule, "log"),
    ):
        assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    review.assert_called_once_with([meeting])


def test_database_conflict_keeps_postrace_retry(tmp_path):
    meeting = _meeting(tmp_path, '2026-10-04_ShaTin')
    _official(meeting)
    state_path = tmp_path / 'state.json'
    state = {'meetings': {meeting.name: {'settlement_retry': True}}}
    with (mock.patch.object(schedule, 'pending_postrace_meetings', return_value=[meeting]),
          mock.patch.object(schedule, 'run_cmd', return_value=(0, '{}')),
          mock.patch.object(schedule, 'record_settlement_for_event', return_value={}),
          mock.patch.object(schedule, 'capture_postrace_artifacts', return_value=[]),
          mock.patch.object(schedule, 'mirror_meeting', return_value={}),
          mock.patch.object(schedule, 'store_meeting_results', return_value={'stored': {'status': 'failed'}}),
          mock.patch.object(schedule, 'step_benter_stage2'),
          mock.patch.object(schedule, 'benter_retry_meetings', return_value=[]),
          mock.patch.object(schedule, 'refresh_dashboard_after_results', return_value=True),
          mock.patch.object(schedule, 'step_exotic_shadow'),
          mock.patch.object(schedule, 'update_post_review_async'),
          mock.patch.object(schedule, 'forward_tracker_remind'),
          mock.patch.object(schedule, 'notify'), mock.patch.object(schedule, 'log')):
        assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    assert state['meetings'][meeting.name]['settlement_retry'] is True


def _postrace_mocks(meeting, **extra):
    base = dict(pending_postrace_meetings=mock.Mock(return_value=[meeting]),
                run_cmd=mock.Mock(return_value=(0, '{}')),
                record_settlement_for_event=mock.Mock(return_value={}),
                capture_postrace_artifacts=mock.Mock(return_value=[]),
                mirror_meeting=mock.Mock(return_value={}),
                store_meeting_results=mock.Mock(return_value={'stored': {'status': 'ok'}}),
                step_benter_stage2=mock.Mock(), benter_retry_meetings=mock.Mock(return_value=[]),
                refresh_dashboard_after_results=mock.Mock(return_value=True),
                step_exotic_shadow=mock.Mock(), update_post_review_async=mock.Mock(),
                forward_tracker_remind=mock.Mock(), notify=mock.Mock(), log=mock.Mock(),
                update_pit_sections_async=mock.Mock(), update_calibration_shadow_async=mock.Mock())
    base.update(extra)
    return mock.patch.multiple(schedule, **base), base


def test_incomplete_results_block_shadow_and_archive(tmp_path):
    """覆盤成功但賽果仍然未齊：唔准行 shadow、唔准封存，留 settlement_retry 下次補。"""
    meeting = _meeting(tmp_path, '2026-10-04_ShaTin')
    result = _official(meeting)
    payload = json.loads(result.read_text())
    payload['1']['results'].pop()  # 排位表有三匹，賽果得兩匹
    result.write_text(json.dumps(payload, ensure_ascii=False))
    state_path = tmp_path / 'state.json'
    state = {'meetings': {}}
    patcher, mocks = _postrace_mocks(meeting)
    with patcher:
        assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    assert state['meetings'][meeting.name]['settlement_retry'] is True
    mocks['capture_postrace_artifacts'].assert_not_called()
    mocks['store_meeting_results'].assert_not_called()
    assert len(mocks['run_cmd'].call_args_list) == 1  # 淨係覆盤，冇 shadow／reverse-bias


def test_conflicting_results_stop_before_reflector_and_alert_once(tmp_path):
    meeting = _meeting(tmp_path, '2026-10-04_ShaTin')
    result = _official(meeting)
    payload = json.loads(result.read_text())
    payload['1']['racedate'] = '2026-10-01'
    result.write_text(json.dumps(payload, ensure_ascii=False))
    state_path = tmp_path / 'state.json'
    state = {'meetings': {}}
    patcher, mocks = _postrace_mocks(meeting)
    with patcher:
        for _ in range(2):
            assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
    mocks['run_cmd'].assert_not_called()
    mocks['notify'].assert_called_once()
    assert '日期' in state['meetings'][meeting.name]['results_conflict']


def test_archive_uses_verified_results_file(tmp_path):
    meeting = _meeting(tmp_path, '2026-10-04_ShaTin')
    result = _official(meeting)
    patcher, mocks = _postrace_mocks(meeting)
    with patcher:
        schedule.run_postrace({'meetings': {}}, tmp_path / 'state.json')
    assert mocks['capture_postrace_artifacts'].call_args.kwargs['results_file'] == result


def test_conflict_notification_retries_after_send_failure(tmp_path):
    meeting = _meeting(tmp_path, '2026-10-04_ShaTin')
    result = _official(meeting)
    payload = json.loads(result.read_text())
    payload['1']['racedate'] = '2026-10-01'
    result.write_text(json.dumps(payload))
    state = {'meetings': {}}
    with mock.patch.object(schedule, 'notify', side_effect=[False, True]) as send:
        assert schedule.results_conflict_stop(state, tmp_path / 'state.json', meeting)
        assert schedule.results_conflict_stop(state, tmp_path / 'state.json', meeting)
        assert schedule.results_conflict_stop(state, tmp_path / 'state.json', meeting)
    assert send.call_count == 2


def test_postrace_marks_retry_before_reflector_failure(tmp_path):
    meeting = _meeting(tmp_path, '2026-10-04_ShaTin')
    _official(meeting)
    state = {'meetings': {}}
    patcher, _ = _postrace_mocks(meeting, run_cmd=mock.Mock(return_value=(1, '失敗')))
    with patcher:
        assert schedule.run_postrace(state, tmp_path / 'state.json') == schedule.EXIT_TEMPORARY
    assert state['meetings'][meeting.name]['settlement_retry'] is True


def test_never_completed_race_times_out_with_one_report_instead_of_retrying_forever(tmp_path):
    """R2 一直得半份賽果（唔係取消；完全冇紀錄嘅取消場三日後照計其他場）。回望日數內照重試；過咗就提示一次、唔再排，唔會永遠卡住。"""
    from datetime import timedelta
    today = schedule.hk_today()
    old_day = today - timedelta(days=schedule.RESULT_RECHECK_DAYS + 1)
    recent_day = today - timedelta(days=2)
    meetings = {}
    for day in (old_day, recent_day):
        meeting = _meeting(tmp_path, f'{day.isoformat()}_ShaTin')
        result = official_meeting(meeting, {3: [{'pos': str(n), 'horse_no': str(n), 'horse_name': f'R3馬{n}'} for n in (1, 2, 3)]},
                                  name=f'{meeting.name}_全日賽果.json')
        payload = json.loads(result.read_text())
        payload['2']['results'] = payload['2']['results'][:1]
        result.write_text(json.dumps(payload, ensure_ascii=False))
        meetings[day] = meeting
    state_path = tmp_path / 'state.json'
    state = {'meetings': {}}
    with mock.patch.object(schedule, 'HK_RACING', tmp_path):
        patcher, mocks = _postrace_mocks(meetings[old_day], pending_postrace_meetings=mock.Mock(
            return_value=[meetings[old_day], meetings[recent_day]]))
        with patcher:
            assert schedule.run_postrace(state, state_path) == schedule.EXIT_TEMPORARY
        mocks['capture_postrace_artifacts'].assert_not_called()
        timeouts = [c.args[0] for c in mocks['notify'].call_args_list if '仍未齊' in c.args[0]]
        assert len(timeouts) == 1 and meetings[old_day].name in timeouts[0]
        assert 'results_timeout' in state['meetings'][meetings[old_day].name]
        assert 'results_timeout' not in state['meetings'].get(meetings[recent_day].name, {})
        # 之後唔再自動排舊嗰日，近期嗰日照排
        assert schedule.pending_postrace_meetings(today=today, state=state) == [meetings[recent_day]]


def test_existing_report_is_not_requeued_just_for_incomplete_results(tmp_path):
    meeting = _meeting(tmp_path, '2026-12-23_ShaTin')
    (meeting / 'HKJC_Reflection_Report.md').write_text('已封存報告')
    with mock.patch.object(schedule, 'HK_RACING', tmp_path):
        assert schedule.pending_postrace_meetings(today=date(2026, 12, 26)) == []
