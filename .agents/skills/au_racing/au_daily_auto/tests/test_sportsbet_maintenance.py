from datetime import date, datetime, timedelta, timezone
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


def test_timestamp_formats_dst():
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
    assert M.sportsbet_maintenance(Response(200, {"releaseEndTime": "2026-12-08T04:00:00Z"})) is None


@pytest.mark.parametrize("payload", [{}, None, ValueError("empty"), {"releaseEndTime": "invalid"}])
def test_other_503_is_not_maintenance(payload):
    assert M.sportsbet_maintenance(Response(503, payload)) is None


def test_deadline_window_and_overflow():
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    def parse(value):
        return M.sportsbet_maintenance(Response(503, {"releaseEndTime": value}), now=now)
    assert parse((now - timedelta(hours=6)).isoformat())
    assert parse((now - timedelta(hours=6, seconds=1)).isoformat()) is None
    assert parse((now + timedelta(hours=48)).isoformat())
    assert parse((now + timedelta(hours=48, seconds=1)).isoformat()) is None
    assert parse("9999-12-31T23:59:59-12:00") is None


@pytest.mark.parametrize("responses,maintenance", [
    (("maintenance", "empty"), "NextEvents"),
    (("empty", "maintenance"), "AllRacing"),
    (("other503", "empty"), False),
    (("empty", "other503"), False),
    (("empty", "empty"), False),
])
def test_discovery_message_only_when_maintenance(monkeypatch, responses, maintenance):
    end = (datetime.now(timezone.utc) + timedelta(hours=1)).replace(microsecond=0)
    variants = {
        "maintenance": Response(503, {"releaseEndTime": end.isoformat()}),
        "other503": Response(503, {}),
        "empty": Response(200, {}),
    }
    get = Mock(side_effect=[variants[key] for key in responses])
    monkeypatch.setattr(claw_sportsbet_form, "SportsbetFormFetcher",
                        lambda **kw: SimpleNamespace(session=SimpleNamespace(get=get)))
    monkeypatch.setattr(S, "fetch_date_index", lambda *args: {"test": {}})
    log = SimpleNamespace(step=Mock(), warn=Mock())
    with pytest.raises(S.TemporaryFailure) as error:
        S.step_analyse_next_day(log, date(2026, 12, 8), target_day="2026-12-09")
    if maintenance:
        assert str(error.value) == (
            f"Sportsbet 回 503，回報維護預計結束：{maintenance} "
            f"{end.astimezone(M.SYDNEY):%Y-%m-%d %H:%M}（悉尼時間；原文冇時區就假設悉尼）"
            f"—— 攞唔到 API 澳洲場次名單，今次唔分析")
    else:
        assert str(error.value) == ("2026-12-09 攞唔到 API 澳洲場次名單 —— 唔可以由索引頁分辨澳洲同海外，"
                                    "今次唔分析（索引頁有 1 個場次）")
    assert get.call_count == 2
    assert not hasattr(log, "sportsbet_maintenance_until")


def test_two_endpoints_report_their_own_deadlines(monkeypatch):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    a, b = now + timedelta(hours=1), now + timedelta(hours=3)
    get = Mock(side_effect=[Response(503, {"releaseEndTime": a.isoformat()}),
                            Response(503, {"releaseEndTime": b.isoformat()})])
    monkeypatch.setattr(claw_sportsbet_form, "SportsbetFormFetcher",
                        lambda **kw: SimpleNamespace(session=SimpleNamespace(get=get)))
    monkeypatch.setattr(S, "fetch_date_index", lambda *args: {"test": {}})
    log = SimpleNamespace(step=Mock(), warn=Mock())
    with pytest.raises(S.TemporaryFailure) as error:
        S.step_analyse_next_day(log, date(2026, 12, 8), target_day="2026-12-09")
    msg = str(error.value)
    assert f"NextEvents {a.astimezone(M.SYDNEY):%Y-%m-%d %H:%M}" in msg
    assert f"AllRacing {b.astimezone(M.SYDNEY):%Y-%m-%d %H:%M}" in msg


def test_healthy_source_still_proceeds(monkeypatch):
    end = datetime.now(timezone.utc) + timedelta(hours=1)
    get = Mock(side_effect=[Response(503, {"releaseEndTime": end.isoformat()}),
                            Response(200, {"dates": [{"sections": [{"raceType": "horse",
                            "meetings": [{"regionName": "Australia", "name": "Randwick"}]}]}]})])
    monkeypatch.setattr(claw_sportsbet_form, "SportsbetFormFetcher",
                        lambda **kw: SimpleNamespace(session=SimpleNamespace(get=get)))
    marker = RuntimeError("index reached")
    monkeypatch.setattr(S, "fetch_date_index", Mock(side_effect=marker))
    with pytest.raises(RuntimeError, match="index reached"):
        S.step_analyse_next_day(SimpleNamespace(step=Mock(), warn=Mock()), date(2026, 12, 8),
                                target_day="2026-12-09")
    assert get.call_count == 2
