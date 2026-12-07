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
        return M.sportsbet_maintenance(Response(503, {"releaseEndTime": value}))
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
    assert function(SimpleNamespace(warn=Mock()), *args) == []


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
        log.error("fill", "Sportsbet API 維護中")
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
    run.error("fill", "Sportsbet API 維護中")
    run.step("outcome", "partial", reasons=["hard_temporary"])
    run.finish("partial")
    send.assert_not_called()
    push.assert_not_called()
    run.warn("independent warning")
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
