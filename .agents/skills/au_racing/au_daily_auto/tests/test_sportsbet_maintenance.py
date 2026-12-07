from datetime import datetime
from pathlib import Path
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
def test_api_maintenance_retains_legacy_empty_result(monkeypatch, function, args):
    get = Mock(return_value=Response(503, {"releaseEndTime": "2026-12-08 04:00:00"}))
    monkeypatch.setattr(claw_sportsbet_form, "SportsbetFormFetcher", lambda **kw: SimpleNamespace(session=SimpleNamespace(get=get)))
    assert function(SimpleNamespace(warn=Mock()), *args) == []
    get.assert_called_once()


def test_retry_time_crosses_dst_by_elapsed_minutes():
    end = datetime(2026, 10, 4, 1, 55, tzinfo=M.SYDNEY)
    assert M.retry_time(end).timestamp() - end.timestamp() == 900
    assert M.retry_time(end).hour == 3
