"""合併盤純記錄只喺 21:00 production 班完成後用獨立子程序叫一次；爆咗／逾時都唔改正式 run。"""
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[2])]
import nba_daily_schedule as schedule  # noqa: E402
import nba_espn_snapshots as S  # noqa: E402

REAL_RUN = subprocess.run


status_at_call: list = []


@pytest.fixture
def pregame(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_NBA_MARKET_LEDGER_ROOT", str(tmp_path / "ledger_root"))
    monkeypatch.setattr(schedule, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(schedule, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(schedule, "load_espn_events", lambda day: [])
    monkeypatch.setattr(schedule, "notify_once", lambda *a, **k: {"status": "ok"})
    monkeypatch.setattr(schedule, "run_pregame", lambda *a, **k: "complete")
    monkeypatch.setattr(S, "take_daily", lambda: {"status": "ok"})
    monkeypatch.setattr(S, "take_injury_news", lambda: {"status": "ok"})
    calls = []
    status_at_call.clear()

    def start(role, combo):
        def fake_run(command, *a, **k):
            if str(schedule.COMBO_PRICES) not in map(str, command):
                return REAL_RUN(command, *a, **k)
            calls.append(command)
            logs = sorted((tmp_path / "logs").glob("*.json"))
            status_at_call.append(json.loads(logs[-1].read_text())["status"] if logs else None)
            if isinstance(combo, BaseException):
                raise combo
            return subprocess.CompletedProcess(command, combo, "out", "err")
        monkeypatch.setattr(schedule.subprocess, "run", fake_run)
        monkeypatch.setattr(sys, "argv", ["s", "--mode", "pregame", "--date", "2027-01-01", "--freshness-role", role])
        return schedule.run_and_keep_injury_news()
    return start, calls, tmp_path


@pytest.mark.parametrize("combo", [0, 1, RuntimeError("爆咗"),
                                   subprocess.TimeoutExpired(["x"], 150), OSError("冇 python")])
def test_production_calls_once_after_run_and_failure_never_changes_result(pregame, combo, capsys):
    start, calls, tmp_path = pregame
    assert start("production", combo) == 0
    assert status_at_call == ["complete"]  # 正式 run 已經收尾先叫
    assert len(calls) == 1 and calls[0][-2:] == ["--date", "2027-01-01"]
    log = json.loads(sorted((tmp_path / "logs").glob("*.json"))[-1].read_text())
    assert log["status"] == "complete" and not log["errors"]
    if combo != 0:
        assert "合併盤" in capsys.readouterr().err


@pytest.mark.parametrize("role", ["warmup", "final_refresh"])
def test_other_shifts_never_call(pregame, role):
    start, calls, _ = pregame
    assert start(role, 0) == 0
    assert calls == []


def test_unfinished_production_never_calls(pregame, monkeypatch):
    start, calls, _ = pregame
    monkeypatch.setattr(schedule, "run_pregame", mock.Mock(side_effect=schedule.TemporaryFailure("未齊")))
    assert start("production", 0) == schedule.TEMPORARY_FAILURE
    assert calls == []


def test_helper_refuses_without_isolated_root_under_tests(monkeypatch, capsys):
    monkeypatch.delenv("WONGCHOI_NBA_MARKET_LEDGER_ROOT", raising=False)
    run = mock.Mock()
    monkeypatch.setattr(schedule.subprocess, "run", run)
    schedule.record_combo_prices_after_run("2027-01-01")
    assert not run.called and "合併盤" in capsys.readouterr().err
