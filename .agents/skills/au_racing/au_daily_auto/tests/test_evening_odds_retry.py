"""I241：同一晚 evening 重試唔再成班重做 —— 較早一班已完整分析而賠率齊嘅場次唔重做；欠價先照原路徑完整重做。"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[2]))
import au_daily_schedule as S  # noqa: E402
import au_run_summary  # noqa: E402

NAME = "2026-12-22 Randwick Race 1-2"
PLAN = {"venue": "Randwick", "meetingId": "m-1", "races": ["r1", "r2"], "going": "Good 4"}
FIRST = "run-evening-20261221T223000.json"


def _meeting(root: Path, *, starters: int = 0) -> Path:
    folder = root / NAME
    folder.mkdir()
    for race in (1, 2):
        card = "".join(f"{n}. Horse {n}\n" for n in range(1, starters + 1)) or "# card\n"
        (folder / f"12-22 Race {race} Racecard.md").write_text(card, encoding="utf-8")
        (folder / f"Race_{race}_Logic.json").write_text("{}", encoding="utf-8")
        (folder / f"Race_{race}_Auto_Analysis.md").write_text("# analysis\n", encoding="utf-8")
    return folder


def _odds(folder: Path, races: dict) -> None:
    (folder / S.ODDS_HISTORY).write_text(json.dumps(
        {race: {"2026-12-21T22:41:00|analysis": prices} for race, prices in races.items()}), encoding="utf-8")


def _first_run(root: Path, *, summary: str | None = "ok", review_day="2026-12-21", mode="evening",
               started="2026-12-21T22:30:00+11:00", name=FIRST) -> None:
    steps = [{"step": "run-summary", "status": summary}] if summary else []
    (root / name).write_text(json.dumps({
        "mode": mode, "review_day": review_day, "started_at": started, "steps": steps,
        "races_added": [{"meeting": NAME, "races": [1, 2], "expected_races": 2, "complete": True, "going": "Good 4"}],
    }), encoding="utf-8")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    folder = _meeting(tmp_path)
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "ARCHIVE_ROOT", tmp_path / "Archive")
    monkeypatch.setattr(S, "find_meeting_dir", lambda *_: folder)
    redo = mock.Mock(side_effect=S.TemporaryFailure("完整重做"))
    monkeypatch.setattr(S, "warm_race_pages", redo)
    runlog = S.RunLog("evening", date(2026, 12, 21), logs / "run-evening-20261222T003000.json", notify=False)
    return folder, logs, runlog, redo


PRICED = {"1": {"1": ["3.0", "1.5"]}, "2": {"1": ["4.0", "1.8"]}}


def test_priced_meeting_from_earlier_run_is_not_redone_and_run_stays_ok(setup):
    folder, logs, runlog, redo = setup
    _odds(folder, PRICED)
    _first_run(logs)
    got = S.analyse_one_meeting(runlog, "2026-12-22", PLAN, force_reanalyse=True)
    assert got == (folder, True, False) and not redo.called
    assert runlog.data["races_added"] == []                       # 嗰班已發摘要：唔重發
    assert runlog.data["meetings_processed"][-1]["status"] == "skipped_already_analysed"
    assert not any(s["step"] == "odds-snapshot" for s in runlog.data["steps"])
    assert S.finish_run(runlog, True, False) == S.EXIT_OK          # 齊價場次唔會因今次冇新價變 partial


def test_undelivered_summary_is_carried_once(setup):
    folder, logs, runlog, redo = setup
    _odds(folder, PRICED)
    _first_run(logs, summary="failed")
    S.analyse_one_meeting(runlog, "2026-12-22", PLAN, force_reanalyse=True)
    assert not redo.called
    [carried] = runlog.data["races_added"]
    assert carried["meeting"] == NAME and carried["carried_from"] == FIRST and carried["complete"] is True
    runlog.data["cloudflare_deployment"] = {"ok": True, "verified": {"ok": True}}
    assert "Randwick" in au_run_summary.evening_content(runlog.data)
    # 今班發咗之後，再下一班重試唔會再發
    runlog.step("run-summary", "ok")
    later = S.RunLog("evening", date(2026, 12, 21), logs / "run-evening-20261222T013000.json", notify=False)
    later.data["started_at"] = "2099-01-01T00:00:00+11:00"
    S.analyse_one_meeting(later, "2026-12-22", PLAN, force_reanalyse=True)
    assert later.data["races_added"] == []


@pytest.mark.parametrize("odds", [
    {"1": {"1": ["3.0", "1.5"]}},                                  # R2 完全冇價
    {"1": {"1": ["3.0", "1.5"]}, "2": {}},                          # 空快照
    {"1": {"1": ["3.0", "1.5"]}, "2": {"1": ["4.0", "-"]}},         # 唔知馬數 = 要贏＋位
])
def test_missing_odds_by_odds_quality_goes_full_redo(setup, odds):
    folder, logs, runlog, redo = setup
    _odds(folder, odds)
    _first_run(logs)
    with pytest.raises(S.TemporaryFailure, match="完整重做"):
        S.analyse_one_meeting(runlog, "2026-12-22", PLAN, force_reanalyse=True)
    redo.assert_called_once()


def test_win_only_counts_for_small_field_but_not_big_field(tmp_path, monkeypatch):
    for starters, skipped in ((4, True), (6, False)):
        root = tmp_path / str(starters)
        (root / "logs").mkdir(parents=True)
        folder = _meeting(root, starters=starters)
        _odds(folder, {"1": {"1": ["3.0", "-"]}, "2": {"1": ["4.0", "-"]}})
        _first_run(root / "logs")
        runlog = S.RunLog("evening", date(2026, 12, 21), root / "logs" / "run-evening-20261222T003000.json", notify=False)
        assert (S._evening_retry_carry(runlog, folder) is not None) is skipped


@pytest.mark.parametrize("earlier", [
    {"summary": "ok", "review_day": "2026-12-20"},                  # 尋晚嘅記錄
    {"summary": "ok", "mode": "evening-analyse"},                   # 19:00 預熱唔算
    {"summary": "ok", "started": "2099-01-01T00:00:00+11:00"},      # 遲過今班
    None,                                                           # 今晚第一班（22:30）
])
def test_without_earlier_complete_evening_goes_full_redo(setup, earlier):
    folder, logs, runlog, redo = setup
    _odds(folder, PRICED)
    if earlier is not None:
        _first_run(logs, **earlier)
    (logs / "run-evening-20261221T230000.json").write_text("{broken", encoding="utf-8")   # 壞記錄唔當證據
    with pytest.raises(S.TemporaryFailure):
        S.analyse_one_meeting(runlog, "2026-12-22", PLAN, force_reanalyse=True)
    redo.assert_called_once()


def test_pending_or_other_modes_never_skip(setup):
    folder, logs, runlog, redo = setup
    _odds(folder, PRICED)
    _first_run(logs)
    (folder / S.ANALYSIS_PENDING).write_text("Full rerun failed\n", encoding="utf-8")   # 上一班重做中途失敗
    with pytest.raises(S.TemporaryFailure):
        S.analyse_one_meeting(runlog, "2026-12-22", PLAN, force_reanalyse=True)
    (folder / S.ANALYSIS_PENDING).unlink()
    runlog.data["mode"] = "morning"
    assert S._evening_retry_carry(runlog, folder) is None
