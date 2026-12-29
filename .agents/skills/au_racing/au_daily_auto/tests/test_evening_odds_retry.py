"""晚更重試只補欠賠率嘅場次，唔再成班重做；退出馬／場地核對照做（I241）。"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
import au_daily_schedule as S  # noqa: E402

DAY = "2026-12-22"
PLAN = {"venue": "Randwick", "meetingId": "m-1", "races": ["r1", "r2"], "going": "Good 4", "slug": "randwick"}


def _meeting(tmp_path: Path, monkeypatch, analysed_at: str, odds: dict) -> Path:
    folder = tmp_path / f"{DAY} Randwick Race 1-2"
    folder.mkdir()
    at = datetime.fromisoformat(analysed_at).timestamp()
    for race in (1, 2):
        report = folder / f"Race_{race}_Auto_Analysis.md"
        report.write_text("report", encoding="utf-8")
        os.utime(report, (at, at))
    (folder / S.ODDS_HISTORY).write_text(json.dumps(odds), encoding="utf-8")
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", tmp_path / "Archive")
    monkeypatch.setattr(S, "find_meeting_dir", lambda *_: folder)
    monkeypatch.setattr(S, "race_numbers", lambda _f: [1, 2])
    # 去到完整重做路徑就即刻停，用嚟分辨有冇成班重做（唔掂真對應表／真場次計劃）。
    monkeypatch.setattr(S, "repair_postponed_mapping", lambda *_: {})
    monkeypatch.setattr(S, "race_page_plan", lambda *_a, **_k: contextlib.nullcontext())
    monkeypatch.setattr(S, "warm_race_pages", mock.Mock(side_effect=S.TemporaryFailure("reached re-extraction")))
    return folder


def _log(tmp_path: Path) -> S.RunLog:
    return S.RunLog("evening", date(2026, 12, 21), tmp_path / "run.json", notify=False)


R1_ONLY = {"1": {"2026-12-21T22:40:00|analysis": {"1": ["3.0", "1.4"]}}}
BOTH = {**R1_ONLY, "2": {"2026-12-21T22:41:00|analysis": {"1": ["4.0", "1.6"]}}}


def test_retry_fills_only_missing_odds_via_refresh(tmp_path, monkeypatch):
    folder = _meeting(tmp_path, monkeypatch, "2026-12-21T22:45:00", R1_ONLY)
    calls = []

    def refresh(log, f, api, *, odds_label):
        calls.append((f, api, odds_label))
        hist = json.loads((f / S.ODDS_HISTORY).read_text(encoding="utf-8"))
        hist["2"] = {"2026-12-22T01:00:00|evening-retry": {"1": ["4.0", "1.6"]}}
        (f / S.ODDS_HISTORY).write_text(json.dumps(hist), encoding="utf-8")
        return False

    monkeypatch.setattr(S, "refresh_one_meeting", refresh)
    log = _log(tmp_path)
    assert S.analyse_one_meeting(log, DAY, PLAN, force_reanalyse=True) == (folder, True, False)
    # 經 refresh_one_meeting：照做退出馬／場地核對，場地用今次官方值
    assert calls == [(folder, {DAY: {"Randwick": {"going": "Good 4"}}}, "evening-retry")]
    S.warm_race_pages.assert_not_called()
    assert not (folder / S.ANALYSIS_PENDING).exists()
    odds_steps = [s for s in log.data["steps"] if s["step"] == "odds-snapshot"]
    assert odds_steps[-1]["status"] == "ok" and odds_steps[-1]["missing_races"] == []


def test_retry_with_all_odds_still_checks_scratchings_and_going(tmp_path, monkeypatch):
    folder = _meeting(tmp_path, monkeypatch, "2026-12-21T22:45:00", BOTH)
    refresh = mock.Mock(return_value=True)
    monkeypatch.setattr(S, "refresh_one_meeting", refresh)
    log = _log(tmp_path)
    assert S.analyse_one_meeting(log, DAY, PLAN, force_reanalyse=True) == (folder, True, False)
    refresh.assert_called_once()
    assert refresh.call_args.kwargs == {"odds_label": "evening-retry"}
    S.warm_race_pages.assert_not_called()
    assert not [s for s in log.data["steps"] if s["step"] == "odds-snapshot"]   # 賠率齊：唔報 odds 問題


def test_retry_refresh_failure_keeps_analysis_and_is_retryable(tmp_path, monkeypatch):
    folder = _meeting(tmp_path, monkeypatch, "2026-12-22T00:30:00", R1_ONLY)
    monkeypatch.setattr(S, "refresh_one_meeting", mock.Mock(side_effect=S.TemporaryFailure("site refusing")))
    log = _log(tmp_path)
    assert S.analyse_one_meeting(log, DAY, PLAN, force_reanalyse=True) == (folder, True, False)
    assert not (folder / S.ANALYSIS_PENDING).exists()
    last = log.data["meetings_processed"][-1]
    assert last["status"] == "refresh_deferred" and last["missing_races"] == [2]
    assert last["status"] in S.RETRYABLE_STATUSES


@pytest.mark.parametrize("analysed_at", [
    "2026-12-21T11:59:00",   # 窗口之前（前一晚／更早嘅分析）
    "2026-12-22T12:30:00",   # 窗口之後
])
def test_analysis_outside_tonight_still_fully_redone(tmp_path, monkeypatch, analysed_at):
    _meeting(tmp_path, monkeypatch, analysed_at, R1_ONLY)
    refresh = mock.Mock()
    monkeypatch.setattr(S, "refresh_one_meeting", refresh)
    with pytest.raises(S.TemporaryFailure, match="reached re-extraction"):
        S.analyse_one_meeting(_log(tmp_path), DAY, PLAN, force_reanalyse=True)
    refresh.assert_not_called()


def test_prewarm_meeting_still_fully_redone(tmp_path, monkeypatch):
    folder = _meeting(tmp_path, monkeypatch, "2026-12-21T19:05:00", {})
    (folder / S.PREWARM_ONLY).write_text("prewarm", encoding="utf-8")
    (folder / S.ANALYSIS_PENDING).write_text(S.PREWARM_PENDING, encoding="utf-8")
    monkeypatch.setattr(S, "refresh_one_meeting", mock.Mock())
    with pytest.raises(S.TemporaryFailure, match="reached re-extraction"):
        S.analyse_one_meeting(_log(tmp_path), DAY, PLAN, force_reanalyse=True)
    S.refresh_one_meeting.assert_not_called()


@pytest.mark.parametrize("kwargs,label", [({}, "morning-refresh"), ({"odds_label": "evening-retry"}, "evening-retry")])
def test_refresh_one_meeting_odds_label(tmp_path, monkeypatch, kwargs, label):
    folder = tmp_path / f"{DAY} Randwick Race 1-2"
    folder.mkdir()
    state = {1: {"going": "Good 4"}}
    monkeypatch.setattr(S, "stored_race_state", lambda _f: state)
    monkeypatch.setattr(S, "live_race_state", lambda *_: (state, "Good 4"))
    monkeypatch.setattr(S, "race_numbers", lambda _f: [1])
    monkeypatch.setattr(S, "mapping_key_for", lambda _f: folder.name)
    monkeypatch.setattr(S, "market_drift", lambda *_: [])
    odds = mock.Mock(return_value=1)
    betfair = mock.Mock(return_value=0)
    monkeypatch.setattr(S, "record_odds_from_cache", odds)
    monkeypatch.setattr(S, "record_betfair_prices", betfair)
    monkeypatch.setattr(S, "diff_race_state", lambda *_: {})
    monkeypatch.setattr(S, "lpos_races_needing_rescore", lambda _f: [])
    monkeypatch.setattr(S, "confirm_unchanged_going", lambda *_a, **_k: [])
    assert S.refresh_one_meeting(_log(tmp_path), folder, {}, **kwargs) is False
    assert odds.call_args.args[3] == label
    assert betfair.call_args.args[2] == label
