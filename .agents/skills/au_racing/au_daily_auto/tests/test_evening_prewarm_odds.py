"""19:00 預熱唔准留低 22:30 出單會讀到嘅舊價（Astra 2026-12-21 第四、五輪 FIX）。"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parents[2]))
import au_daily_schedule as S  # noqa: E402
import sb_http_fetch as F  # noqa: E402

PLAN = {"venue": "Fixture", "races": ["123", "124"], "meetingId": "456",
        "slug": "fixture", "going": "Good 4"}


def _formguide(folder: Path, place: str) -> None:
    for race in (1, 2):
        (folder / f"2026-12-22 Fixture Race {race} Formguide.md").write_text(
            f"[1] Horse A\nWinOdds: 5.0 PlcOdds: {place}\n[2] Horse B\nWinOdds: 3.0 PlcOdds: 1.5\n",
            encoding="utf-8")


def _analyse(folder: Path, mode: str, place: str):
    _formguide(folder, place)
    log = MagicMock()
    log.site_refusing = True
    log.data = {"races_added": [], "mode": mode}

    def run(*_a, **_k):
        for race in (1, 2):
            (folder / f"Race_{race}_Auto_Analysis.md").write_text("report")
        return 0, "ok"

    with patch.object(S, "find_meeting_dir", return_value=folder), \
         patch.object(S, "race_numbers", return_value=[1, 2]), \
         patch.object(S, "ensure_mapping"), \
         patch.object(S, "run_cmd", side_effect=run), \
         patch.object(S, "record_betfair_prices") as betfair:
        S.analyse_one_meeting(log, "2026-12-22", PLAN, force_reanalyse=True)
    return log, betfair


def _full_analyse(folder: Path, mode: str, place: str) -> list:
    """網絡通嘅非預熱分析：經 warm_race_pages 重新抓頁，回每次 force 值。"""
    _formguide(folder, place)
    log = MagicMock()
    log.site_refusing = False
    log.data = {"races_added": [], "mode": mode}
    forced = []

    def run(cmd, **_k):
        if any("claw" in str(c) for c in cmd):
            (folder / "Meeting_Summary.md").write_text("ok")
            return 0, "updated races: 1,2"
        for race in (1, 2):
            (folder / f"Race_{race}_Auto_Analysis.md").write_text("report")
        return 0, "ok"

    with patch.object(S, "find_meeting_dir", return_value=folder), \
         patch.object(S, "race_numbers", return_value=[1, 2]), \
         patch.object(S, "ensure_mapping"), \
         patch.object(S, "warm_race_pages", side_effect=lambda *a, force=False: forced.append(force) or ["123", "124"]), \
         patch.object(S, "warm_people_pages"), patch.object(S, "warm_speedmap_pages"), \
         patch.object(S, "_claw_updated_races", return_value={1, 2}), \
         patch.object(S, "apply_ra_ratings"), patch.object(S, "_has_unupdated_races", return_value=False), \
         patch.object(S, "run_cmd", side_effect=run), patch.object(S, "record_betfair_prices") as betfair:
        S.analyse_one_meeting(log, "2026-12-22", PLAN)
    betfair.assert_called_once()
    return forced


def test_prewarm_writes_no_odds_snapshot_and_2230_price_is_first(tmp_path):
    folder = tmp_path / "2026-12-22 Fixture Race 1-2"
    folder.mkdir()
    log, betfair = _analyse(folder, "evening-analyse", "2.2")
    betfair.assert_not_called()
    assert not (folder / S.ODDS_HISTORY).exists()
    steps = [c.args[:2] for c in log.step.call_args_list]
    assert ("odds-snapshot", "skipped_prewarm") in steps

    # 下一次正式分析（22:30 evening 同樣經完整抓頁路徑）。
    assert _full_analyse(folder, "noon", "1.8") == [True]
    hist = json.loads((folder / S.ODDS_HISTORY).read_text(encoding="utf-8"))
    for race in ("1", "2"):
        keys = sorted(hist[race])
        assert len(keys) == 1 and keys[0].endswith("|analysis")
        assert hist[race][keys[0]]["1"] == ["5.0", "1.8"]   # 出單「最早快照」= 22:30 價


def test_morning_rebuild_labels_unchanged(tmp_path):
    """早更／午更唔經 analyse_one_meeting 嘅 prewarm 分支：mode 唔係 evening-analyse 就照寫。"""
    folder = tmp_path / "2026-12-22 Fixture Race 1-2"
    folder.mkdir()
    _log, betfair = _analyse(folder, "morning", "2.0")
    betfair.assert_called_once()
    assert (folder / S.ODDS_HISTORY).exists()


@pytest.mark.parametrize("failure", ["exception", "empty"])
def test_failed_api_odds_removes_stale_sidecar(tmp_path, failure):
    sidecar = tmp_path / "race.odds.json"
    sidecar.write_text(json.dumps({"odds": {"1": {"win": 5.0, "place": 2.2}}}), encoding="utf-8")

    def api_odds(_url, _html):
        if failure == "exception":
            raise RuntimeError("api down")
        return {}, "no event"

    fake = SimpleNamespace(api_odds=api_odds, odds_missed=[], log=lambda *_a: None)
    with patch.object(F, "odds_sidecar_path", return_value=sidecar):
        _call_any(fake)
    assert not sidecar.exists()
    assert fake.odds_missed


def _call_any(fake):
    for obj in vars(F).values():
        if isinstance(obj, type) and hasattr(obj, "_write_odds_sidecar"):
            return obj._write_odds_sidecar(fake, "https://example/race", "<html/>")
    raise AssertionError("no fetcher class with _write_odds_sidecar")


def test_sidecar_older_than_page_is_ignored(tmp_path):
    """Chrome 後備抓新頁唔寫 sidecar：舊 sidecar 早過新頁 → 唔准配（Astra 第六輪）。"""
    import os
    import claw_sportsbet_form as C

    page = tmp_path / "race.html"
    sidecar = tmp_path / "race.odds.json"
    sidecar.write_text(json.dumps({"odds": {"1": {"win": 5.0}}}), encoding="utf-8")
    page.write_text("<html/>", encoding="utf-8")
    os.utime(sidecar, (1_000_000, 1_000_000))          # 19:00
    os.utime(page, (1_000_000 + 12_600, 1_000_000 + 12_600))   # 22:30
    assert C._odds_sidecar(page) == {}
    os.utime(sidecar, (1_000_000 + 12_601, 1_000_000 + 12_601))  # HTTP：HTML 之後先寫 sidecar
    assert C._odds_sidecar(page)["odds"]["1"]["win"] == 5.0


def test_prewarm_marker_blocks_publish_and_is_cleared_by_next_analysis(tmp_path):
    """Astra 第七輪：`--skip-analysis` 補發唔准將預熱報告上板；之後正式分析要重新抓頁再剷標記。"""
    import au_betting as B
    import au_progressive_publish as P

    folder = tmp_path / "2026-12-22 Fixture Race 1-2"
    folder.mkdir()
    _analyse(folder, "evening-analyse", "2.2")
    assert S.is_prewarm_only(folder)
    assert B._is_incomplete_meeting(folder)
    with patch.object(S, "live_meeting_dirs", return_value=[folder]):
        assert S.unpublished_local_meetings({"meetings": []}, [], S.date(2026, 12, 21)) == []
    assert (folder / S.ANALYSIS_PENDING).exists()          # 現有所有發佈閘都擋呢個
    with pytest.raises(ValueError, match="pending"):
        P.freeze_meeting(folder, tmp_path / "out", meeting_name=folder.name)
    # 其他失敗原因覆寫 pending 都唔可以令預熱頁快取被當正式重用。
    (folder / S.ANALYSIS_PENDING).write_text("Full rerun failed\n", encoding="utf-8")
    assert S.is_prewarm_only(folder)

    # 下一次非預熱分析：唔可以當「已完成」跳過，要強制重新抓頁（site_refusing 都唔准用快取捷徑）。
    log = MagicMock()
    log.site_refusing = True
    log.data = {"races_added": [], "mode": "morning"}
    with patch.object(S, "find_meeting_dir", return_value=folder), \
         patch.object(S, "race_numbers", return_value=[1, 2]), \
         patch.object(S, "ensure_mapping"):
        with pytest.raises(S.TemporaryFailure):
            S.analyse_one_meeting(log, "2026-12-22", PLAN)
    assert S.is_prewarm_only(folder)

    forced = _full_analyse(folder, "noon", "1.8")
    assert forced == [True]
    assert not S.is_prewarm_only(folder)
    assert not (folder / S.ANALYSIS_PENDING).exists()
    assert not B._is_incomplete_meeting(folder)

