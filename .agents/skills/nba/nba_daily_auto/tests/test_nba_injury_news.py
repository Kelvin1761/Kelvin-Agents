"""21:00 傷停新聞文字封存（I553）：只存檔，失敗唔可以影響個班。"""
import gzip
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2])]
import nba_daily_schedule as schedule
import nba_espn_snapshots as S

PAYLOAD = {"injuries": [{"injuries": [{"longComment": "左膝，今晚未必上陣"}, {"status": "Out"}]}, {}]}


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_NBA_ESPN_SNAPSHOT_DIR", str(tmp_path / "NBA_ESPN_Snapshots"))
    monkeypatch.setenv("WC_NBA_ESPN_HTTP_DIR", str(tmp_path / "http"))


class Reply:
    def __init__(self, body):
        self.body = body

    def raise_for_status(self):
        pass

    def json(self):
        return self.body


def test_time_and_folder_come_from_when_the_answer_arrived(tmp_path):
    now = [datetime(2026, 12, 31, 12, 59, 59, tzinfo=timezone.utc)]   # 悉尼 23:59:59 發出

    def get(url, timeout=None):
        now[0] = datetime(2026, 12, 31, 13, 0, 4, tzinfo=timezone.utc)
        return Reply(PAYLOAD)
    out = S.take_injury_news(get=get, clock=lambda: now[0])
    assert out == {"status": "complete", "file": "000004.json.gz", "players": 2, "with_text": 1}
    saved = json.loads(gzip.decompress((tmp_path / "NBA_ESPN_Injury_News/2027-01-01/000004.json.gz").read_bytes()))
    assert saved["payload"] == PAYLOAD and saved["captured_at"] == now[0].isoformat()
    assert not (tmp_path / "NBA_ESPN_Snapshots").exists()   # 唔可以令每日快照嘅新鮮度檢查假過


@pytest.mark.parametrize("body", [{"unexpected": 1}, {"injuries": {}}, {"injuries": []}, {"injuries": [{"injuries": False}]},
                                  {"injuries": [{"injuries": [None]}]}, {"injuries": [{"injuries": [{"longComment": {"a": 1}}]}]}])
def test_bad_answer_leaves_no_file(tmp_path, body):
    assert S.take_injury_news(get=lambda url, timeout=None: Reply(body))["status"] == "failed"
    assert not [p for p in tmp_path.rglob("*") if p.is_file()]


def test_network_failure_never_raises_or_opens_the_shared_circuit(tmp_path):
    get = mock.Mock(side_effect=OSError("斷網"))
    for _ in range(5):
        assert S.take_injury_news(get=get)["status"] == "failed"
    assert get.call_count == 5 and S.nba_espn_http.blocked_until() is None


def test_open_circuit_is_respected(monkeypatch):
    monkeypatch.setattr(S.nba_espn_http, "blocked_until", lambda: 1.0)
    get = mock.Mock()
    assert S.take_injury_news(get=get)["status"] == "failed" and not get.called


@pytest.mark.parametrize("role,result,calls", [("production", "complete", 1), ("final_refresh", "complete", 1),
                                               ("warmup", "warmup_complete", 0), ("production", "dormant", 0),
                                               ("production", schedule.TemporaryFailure("未齊"), 0)])
def test_taken_once_after_a_finished_betting_run_with_the_lock_released(tmp_path, monkeypatch, role, result, calls):
    seen = []

    def run(*a, **k):
        if isinstance(result, Exception):
            raise result
        return result

    def news():
        with schedule.lease(schedule.LockSpec(tmp_path / "state" / "nba_daily_schedule.lock", 0, schedule.every(1))) as got:
            seen.append(got is not None)
        return {"status": "failed"}
    monkeypatch.setattr(schedule, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(schedule, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(schedule, "load_espn_events", lambda day: [])
    monkeypatch.setattr(schedule, "notify_once", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(schedule, "run_pregame", run)
    monkeypatch.setattr(S, "take_daily", lambda: {"status": "ok"})
    monkeypatch.setattr(S, "take_injury_news", news)
    monkeypatch.setattr(sys, "argv", ["s", "--mode", "pregame", "--date", "2027-01-01", "--freshness-role", role])
    assert schedule.run_and_keep_injury_news() == (schedule.TEMPORARY_FAILURE if isinstance(result, Exception) else 0)
    assert seen == [True] * calls


def test_locked_run_takes_nothing(monkeypatch):
    schedule._betting_run_done[:] = [True]   # 上一次留低嘅記號唔算數
    monkeypatch.setattr(schedule, "main", lambda: 0)
    monkeypatch.setattr(S, "take_injury_news", mock.Mock(side_effect=AssertionError))
    assert schedule.run_and_keep_injury_news() == 0
