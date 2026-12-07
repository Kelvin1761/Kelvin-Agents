from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import sportsbet_maintenance as M
import au_daily_schedule as S
import claw_sportsbet_form


class Response:
    def __init__(self, status, payload):
        self.status_code, self.payload = status, payload

    def json(self):
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def test_timestamp_formats_dst_and_warning(caplog):
    def parse(value):
        raw = datetime.fromisoformat(value.replace("Z", "+00:00")) if "T" in value and len(value) > 10 else datetime(2026, 12, 8)
        now = raw.replace(tzinfo=M.SYDNEY) if raw.tzinfo is None else raw
        return M.sportsbet_maintenance(Response(503, {"releaseEndTime": value}), now=now)
    assert parse("2026-12-07T17:00:00Z").isoformat() == "2026-12-08T04:00:00+11:00"
    assert parse("2026-12-08T04:00:00+11:00").hour == 4
    assert parse("2026-12-08") is None
    assert parse("2026-10-04T02:30:00") is None
    assert parse("2026-04-05T02:30:00") is None
    assert parse("2026-10-04T01:59:00+10:00").isoformat() == "2026-10-04T01:59:00+10:00"
    assert parse("2026-10-04T03:00:00+11:00").isoformat() == "2026-10-04T03:00:00+11:00"
    assert parse("2026-04-05T02:30:00+11:00").fold == 0
    assert parse("2026-04-05T02:30:00+10:00").fold == 1
    assert parse("2026-12-08T04:00:00") is not None
    assert "assuming Australia/Sydney" in caplog.text
    assert M.sportsbet_maintenance(Response(200, {"releaseEndTime": "2026-12-08T04:00:00Z"})) is None


@pytest.mark.parametrize("payload", [{}, None, ValueError("empty"), {"releaseEndTime": "invalid"}])
def test_other_503_is_not_maintenance(payload):
    assert M.sportsbet_maintenance(Response(503, payload)) is None


@pytest.mark.parametrize("function,args", [(S.api_next_events, ()), (S.api_day_meetings, ("2026-12-08",))])
def test_both_api_calls_propagate_maintenance(monkeypatch, function, args):
    get = Mock(return_value=Response(503, {"releaseEndTime": "2026-12-08 04:00:00"}))
    monkeypatch.setattr(claw_sportsbet_form, "SportsbetFormFetcher", lambda **kw: SimpleNamespace(session=SimpleNamespace(get=get)))
    with pytest.raises(S.TemporaryFailure):
        function(SimpleNamespace(warn=Mock()), *args)
    get.return_value = Response(503, {})
    with pytest.raises(S.TemporaryFailure, match="截止不可信"):
        function(SimpleNamespace(warn=Mock()), *args)


def test_alert_dedup_corruption_and_run_payload(tmp_path, monkeypatch):
    import au_notify
    monkeypatch.setattr(M, "STATE", tmp_path / "state.json")
    M.STATE.write_text("broken")
    push = Mock(return_value=["telegram(…1234): ok"])
    monkeypatch.setattr(au_notify, "push", push)
    run = S.RunLog("morning", date(2026, 12, 8), tmp_path / "run.json")
    error = S.SportsbetMaintenance(datetime.now(M.SYDNEY) + timedelta(hours=1))
    S.handle_sportsbet_maintenance(run, error)
    S.handle_sportsbet_maintenance(run, error)
    push.assert_called_once()
    assert "補分析" not in push.call_args.args[0]
    assert push.call_args.kwargs == {"audience": "primary", "include_ntfy": False}
    assert json.loads(run.path.read_text())["maintenance_until"] == error.until.isoformat()
    assert "requests" not in json.loads(M.STATE.read_text())


def test_notification_filters_maintenance_in_mixed_partial_and_failed(tmp_path, monkeypatch):
    import au_notify, au_diagnose
    send, push = Mock(return_value=[]), Mock()
    monkeypatch.setattr(au_notify, "send", send)
    monkeypatch.setattr(au_notify, "push", push)
    diagnose = Mock(return_value="other issue")
    monkeypatch.setattr(au_diagnose, "diagnose", diagnose)
    monkeypatch.setattr(au_diagnose, "runs", lambda: [])
    monkeypatch.setattr(au_diagnose, "phone_summary", lambda x: x)
    monkeypatch.setattr(au_diagnose, "BUNDLE", tmp_path / "diagnosis.txt")
    for status in ("partial", "failed"):
        log = S.RunLog("morning", date(2026, 12, 8), tmp_path / f"{status}.json")
        log.data["maintenance_until"] = "2026-12-08T04:00:00+11:00"
        log.step("sportsbet-maintenance", "retry-pending")
        log.error("fill", "Sportsbet API 維護中", reason="sportsbet_maintenance")
        log.error("other", "disk problem")
        log.finish(status)
        data = send.call_args.args[0]
        assert [e["message"] for e in data["errors"]] == ["disk problem"]
        assert all(s["step"] != "sportsbet-maintenance" for s in diagnose.call_args.args[0]["steps"])
        assert len(json.loads(log.path.read_text())["errors"]) == 2


def test_pure_maintenance_suppresses_summary_but_independent_warning_does_not(tmp_path, monkeypatch):
    import au_notify, au_diagnose
    send, push = Mock(return_value=[]), Mock()
    monkeypatch.setattr(au_notify, "send", send)
    monkeypatch.setattr(au_notify, "push", push)
    monkeypatch.setattr(au_diagnose, "diagnose", lambda *args: "other issue")
    monkeypatch.setattr(au_diagnose, "runs", lambda: [])
    monkeypatch.setattr(au_diagnose, "phone_summary", lambda x: x)
    monkeypatch.setattr(au_diagnose, "BUNDLE", tmp_path / "diagnosis.txt")
    run = S.RunLog("morning", date(2026, 12, 8), tmp_path / "run.json")
    run.data["maintenance_until"] = "2026-12-08T04:00:00+11:00"
    run.error("fill", "Sportsbet API 維護中", reason="sportsbet_maintenance")
    run.data["pure_maintenance"] = True
    run.step("outcome", "partial", reasons=["hard_temporary"])
    run.finish("partial")
    send.assert_not_called()
    push.assert_not_called()
    run.warn("independent warning")
    run.data["pure_maintenance"] = False
    run.finish("partial")
    send.assert_called_once()
    assert send.call_args.args[0]["warnings"][0]["message"] == "independent warning"
    push.assert_called_once()


def test_retry_time_crosses_dst_by_elapsed_minutes():
    end = datetime(2026, 10, 4, 1, 55, tzinfo=M.SYDNEY)
    assert M.retry_time(end).timestamp() - end.timestamp() == 900
    assert M.retry_time(end).hour == 3


@pytest.mark.parametrize("mode", ["morning", "evening"])
def test_schedule_maintenance_returns_temporary(mode, tmp_path, monkeypatch):
    monkeypatch.setattr(M, "STATE", tmp_path / "state.json")
    end = datetime.now(M.SYDNEY) + timedelta(hours=1)
    log = S.RunLog(mode, date(2026, 12, 8), tmp_path / "run.json", notify=False)
    args = SimpleNamespace(skip_review=True, skip_results_ingest=True, skip_speed_shadow=True,
                           skip_deploy=True, skip_analysis=False, skip_refresh=False,
                           max_meetings=0, rounds=1, round_gap=0)
    for name in ("step_trainer_residual_table", "step_trainer_residual_shadow", "step_mirror_reports", "push_run_summary"):
        monkeypatch.setattr(S, name, Mock())
    monkeypatch.setattr(S, "step_prediction_evidence", Mock(return_value=True))
    monkeypatch.setattr(S, "step_dashboard", Mock(return_value=True))
    monkeypatch.setattr(S, "finish_run", Mock(return_value=S.EXIT_TEMPORARY))
    monkeypatch.setattr(S, "step_analyse_next_day", Mock(side_effect=S.SportsbetMaintenance(end)))
    if mode == "morning":
        monkeypatch.setattr(S, "step_race_start_times", Mock())
        monkeypatch.setattr(S, "step_refresh_active", Mock(side_effect=S.SportsbetMaintenance(end)))
        result = S.run_morning(log, args, end.date())
    else:
        result = S.run_evening(log, args, end.date())
    assert result == S.EXIT_TEMPORARY
    assert S.finish_run.call_args.args[2] is True
    assert log.data["maintenance_until"] == end.isoformat()


def test_deadline_window_and_overflow():
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    def parse(value):
        return M.sportsbet_maintenance(Response(503, {"releaseEndTime": value}), now=now)
    assert parse((now - timedelta(hours=6)).isoformat())
    assert parse((now - timedelta(hours=6, seconds=1)).isoformat()) is None
    assert parse((now + timedelta(hours=48)).isoformat())
    assert parse((now + timedelta(hours=48, seconds=1)).isoformat()) is None
    assert parse("9999-12-31T23:59:59-12:00") is None


@pytest.mark.parametrize("failed", ["next", "day"])
def test_discovery_uses_other_source_when_one_in_maintenance(tmp_path, monkeypatch, failed):
    log = S.RunLog("morning", date(2026, 12, 8), tmp_path / "run.json", notify=False)
    end = datetime.now(M.SYDNEY) + timedelta(hours=1)
    events = [{"event": "sentinel"}]
    monkeypatch.setattr(S, "api_next_events", Mock(side_effect=S.SportsbetMaintenance(end)) if failed == "next" else Mock(return_value=events))
    monkeypatch.setattr(S, "events_by_day", lambda ev: {"2026-12-08": {"Randwick": {}}} if ev else {})
    monkeypatch.setattr(S, "api_day_meetings", Mock(side_effect=S.SportsbetMaintenance(end)) if failed == "day" else Mock(return_value=["Randwick"]))
    marker = RuntimeError("reached index")
    monkeypatch.setattr(S, "fetch_date_index", Mock(side_effect=marker))
    with pytest.raises(RuntimeError, match="reached index"):
        S.step_analyse_next_day(log, date(2026, 12, 8), target_day="2026-12-08")


def test_mixed_deferred_step_preserves_general_alert(tmp_path, monkeypatch):
    import au_notify
    send = Mock(return_value=[])
    monkeypatch.setattr(au_notify, "send", send)
    log = S.RunLog("morning", date(2026, 12, 8), tmp_path / "run.json")
    log.data.update(maintenance_until=datetime.now(M.SYDNEY).isoformat(), maintenance_notification_delivered=True)
    log.error("fill", "Sportsbet API 維護中", reason="sportsbet_maintenance")
    log.step("morning-review", "deferred", detail="archive conflict")
    monkeypatch.setattr(S, "close_browser", lambda _: None)
    monkeypatch.setattr(log, "notify", Mock())
    S.finish_run(log, True, True)
    assert log.data["pure_maintenance"] is False


def test_notification_failure_recorded_after_event(tmp_path, monkeypatch):
    import au_notify
    monkeypatch.setattr(M, "STATE", tmp_path / "state.json")
    log = S.RunLog("morning", date(2026, 12, 8), tmp_path / "run.json")
    def push(*args, **kwargs):
        assert any(s["status"] == "retry-pending" for s in json.loads(log.path.read_text())["steps"])
        return []
    monkeypatch.setattr(au_notify, "push", push)
    S.handle_sportsbet_maintenance(log, S.SportsbetMaintenance(datetime.now(M.SYDNEY)))
    assert log.data["steps"][-1]["status"] == "not-sent"


@pytest.mark.parametrize("error_type", ["maintenance", "unavailable"])
def test_refresh_uses_race_pages_when_next_events_503(tmp_path, monkeypatch, error_type):
    today = date(2026, 12, 8)
    folder = tmp_path / "meeting"
    log = S.RunLog("morning", today, tmp_path / "run.json", notify=False)
    monkeypatch.setattr(S, "dashboard_au_meetings", lambda _: [{"date": today.isoformat(), "venue": "Randwick", "key": "meeting"}])
    monkeypatch.setattr(S, "find_meeting_dir", lambda *_: folder)
    error = (S.SportsbetMaintenance(datetime.now(M.SYDNEY) + timedelta(hours=1))
             if error_type == "maintenance" else S.SportsbetSourceUnavailable("503"))
    monkeypatch.setattr(S, "api_next_events", Mock(side_effect=error))
    refresh = Mock(return_value=True)
    monkeypatch.setattr(S, "refresh_one_meeting", refresh)
    assert S.step_refresh_active(log, today) == [folder]
    refresh.assert_called_once_with(log, folder, {})
    monkeypatch.setattr(S, "api_day_meetings", Mock(return_value=["Randwick"]))
    monkeypatch.setattr(S, "fetch_date_index", Mock(side_effect=RuntimeError("index reached")))
    with pytest.raises(RuntimeError, match="index reached"):
        S.step_analyse_next_day(log, today, target_day=today.isoformat())


@pytest.mark.parametrize("index_error", [False, True])
def test_morning_maintenance_and_missing_index_is_mixed_failure(tmp_path, monkeypatch, index_error):
    import au_notify, au_diagnose
    today = date(2026, 12, 8)
    end = datetime.now(M.SYDNEY) + timedelta(hours=1)
    log = S.RunLog("morning", today, tmp_path / "run.json")
    args = SimpleNamespace(skip_review=True, skip_deploy=True, skip_analysis=False,
                           skip_refresh=False, max_meetings=0, rounds=1, round_gap=0)
    monkeypatch.setattr(M, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(au_notify, "push", Mock(return_value=["telegram(test): ok"]))
    send = Mock(return_value=[])
    monkeypatch.setattr(au_notify, "send", send)
    monkeypatch.setattr(au_diagnose, "diagnose", lambda *_: "index unavailable")
    monkeypatch.setattr(au_diagnose, "runs", lambda: [])
    monkeypatch.setattr(au_diagnose, "phone_summary", lambda x: x)
    monkeypatch.setattr(au_diagnose, "BUNDLE", tmp_path / "diagnosis.txt")
    monkeypatch.setattr(S, "step_race_start_times", Mock(side_effect=S.SportsbetMaintenance(end)))
    monkeypatch.setattr(S, "step_refresh_active", Mock(return_value=[]))
    monkeypatch.setattr(S, "api_next_events", Mock(return_value=[]))
    monkeypatch.setattr(S, "api_day_meetings", Mock(return_value=["Randwick"]))
    monkeypatch.setattr(S, "fetch_date_index", Mock(side_effect=S.TemporaryFailure("index unavailable")) if index_error else Mock(return_value={}))
    monkeypatch.setattr(S, "step_prediction_evidence", Mock(return_value=True))
    monkeypatch.setattr(S, "step_dashboard", Mock(return_value=True))
    monkeypatch.setattr(S, "step_mirror_reports", Mock())
    monkeypatch.setattr(S, "push_run_summary", Mock())
    monkeypatch.setattr(S, "close_browser", Mock())
    assert S.run_morning(log, args, today) == S.EXIT_TEMPORARY
    assert log.data["other_temporary"] is True
    assert log.data["pure_maintenance"] is False
    assert any(e.get("reason") == "meeting_index_unavailable" for e in log.data["errors"])
    assert "下一次排程" not in next(s["detail"] for s in log.data["steps"] if s.get("step") == "outcome" and s.get("status") == "partial")
    send.assert_called_once()
    assert any(e.get("reason") == "meeting_index_unavailable" for e in send.call_args.args[0]["errors"])

@pytest.mark.parametrize("failed", ["next", "day"])
def test_healthcheck_keeps_healthy_source_during_maintenance(tmp_path, monkeypatch, failed, caplog):
    import au_healthcheck as H
    today = "2026-12-08"
    end = datetime.now(M.SYDNEY) + timedelta(hours=1)
    next_api = Mock(side_effect=S.SportsbetMaintenance(end)) if failed == "next" else Mock(return_value=["event"])
    day_api = Mock(side_effect=S.SportsbetMaintenance(end)) if failed == "day" else Mock(return_value=["Randwick"])
    monkeypatch.setattr(S, "api_next_events", next_api)
    monkeypatch.setattr(S, "api_day_meetings", day_api)
    monkeypatch.setattr(S, "events_by_day", lambda _: {today: {"Randwick": {}}})
    monkeypatch.setattr(H, "run_in_progress", lambda: False)
    monkeypatch.setattr(H, "live_meetings", lambda: set())
    monkeypatch.setattr(H, "local_scored", lambda _: {})
    result = H.check(today)
    assert result["state"] == "unanalysed"
    assert result["expected"] == ["Randwick"]
    next_api.assert_called_once()
    day_api.assert_called_once()
    assert str(end.year) in caplog.text


@pytest.mark.parametrize("independent", [False, True])
def test_morning_refresh_maintenance_controls_retries(tmp_path, monkeypatch, independent):
    import au_notify
    from shared_wong_choi import control_plane as C
    from shared_wong_choi.contracts import Domain, Operation, OperationResult, RunIdentity, RunRequest, RunState
    from shared_wong_choi.control import RetryPolicy
    today = date(2026, 12, 8)
    end = datetime.now(M.SYDNEY) + timedelta(hours=1)
    monkeypatch.setattr(M, "STATE", tmp_path / "notify-state.json")
    monkeypatch.setattr(M, "notify_once", Mock(return_value=True))
    monkeypatch.setattr(au_notify, "push", Mock(return_value=["telegram(test): ok"]))
    monkeypatch.setattr(S, "step_race_start_times", Mock(side_effect=S.SportsbetMaintenance(end)))
    monkeypatch.setattr(S, "api_next_events", Mock(side_effect=S.SportsbetMaintenance(end)))
    monkeypatch.setattr(S, "dashboard_au_meetings", lambda _: [{"date": today.isoformat(), "venue": "Randwick", "key": "meeting"}])
    folder = tmp_path / "meeting"
    monkeypatch.setattr(S, "find_meeting_dir", lambda *_: folder)
    monkeypatch.setattr(S, "refresh_one_meeting", Mock(return_value=True))
    monkeypatch.setattr(S, "step_analyse_next_day", Mock(side_effect=S.SportsbetMaintenance(end)))
    monkeypatch.setattr(S, "step_prediction_evidence", Mock(return_value=True))
    monkeypatch.setattr(S, "step_dashboard", Mock(return_value=True))
    for name in ("step_mirror_reports", "push_run_summary", "push_betting", "close_browser"):
        monkeypatch.setattr(S, name, Mock())
    args = SimpleNamespace(skip_review=True, skip_deploy=True, skip_analysis=False, skip_refresh=False,
                           max_meetings=0, rounds=1, round_gap=0)
    calls = []
    class Adapter:
        def execute(self, request):
            calls.append(request.identity.attempt)
            log = S.RunLog("morning", today, tmp_path / f"run-{len(calls)}.json", notify=False)
            if independent:
                log.warn("independent fault")
            code = S.run_morning(log, args, today)
            assert code == S.EXIT_TEMPORARY
            return OperationResult(RunState.PARTIAL, "partial", detail={"exit_code": code, "source_payload": log.data})
    request = RunRequest(RunIdentity(Domain.AU, "morning", today, "10:00"), Operation.PREDICT)
    C.execute_with_retry(Adapter(), request, RetryPolicy(max_attempts=3))
    assert calls == ([1, 2, 3] if independent else [1])
