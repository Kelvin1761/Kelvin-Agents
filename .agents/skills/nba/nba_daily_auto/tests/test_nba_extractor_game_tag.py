"""--game 完整雙隊 tag 只准 canonical 完全相等；單隊搜尋維持舊行為。合成資料，冇網絡。"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

NBA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA))
sys.path.insert(0, str(NBA / "nba_data_extractor" / "scripts"))
import nba_extractor as extractor  # noqa: E402


def _run(monkeypatch, tags, game_arg):
    games = [{"tag": tag, "name": name, "date": "2026-12-26T01:00:00Z"} for tag, name in tags]
    monkeypatch.setattr(extractor, "fetch_espn_scoreboard", lambda day: games if day == "20261225" else [])
    monkeypatch.setattr(extractor, "event_sydney_date", lambda event: datetime(2026, 12, 26).date())
    monkeypatch.setattr(extractor, "parse_espn_events", lambda events: events)

    def league(_season, _date, sources):
        sources.update(team_stats={}, player_advanced={})
        return {"x": 1}, {"x": 1}
    monkeypatch.setattr(extractor, "espn_league_tables", league)
    monkeypatch.setattr(extractor, "fetch_with_season_fallback", lambda *a, **k: ({"x": 1}, {}))
    monkeypatch.setattr(extractor.nba_opportunities, "fetch_sources", lambda *a: {})
    monkeypatch.setattr(extractor.nba_team_context, "fetch_bundle", lambda *a: {})
    monkeypatch.setattr(sys, "argv", ["extractor", "--date", "20261226", "--game", game_arg])
    selected = []

    def capture(game, *args, **kwargs):
        selected.append(game["tag"])
        raise RuntimeError("captured")
    monkeypatch.setattr(extractor, "extract_single_game", capture)
    return selected


def test_full_tag_does_not_pick_near_miss_game(monkeypatch, capsys):
    # 舊碼：'BOS_SA' 係 'BOS_SAC' 子字串（SAS→SA 映射），會送錯場入 extract_single_game。
    selected = _run(monkeypatch, [("BOS_SAC", "Boston Celtics at Sacramento Kings")], "BOS_SAS")
    with pytest.raises(SystemExit) as error:
        extractor.main()
    assert error.value.code == 1
    assert selected == []
    assert "official_game_not_found: BOS_SAS" in capsys.readouterr().out


def test_full_tag_matches_espn_alias_exactly(monkeypatch):
    selected = _run(monkeypatch, [("BOS_SAC", "Boston Celtics at Sacramento Kings"),
                                  ("BOS_SA", "Boston Celtics at San Antonio Spurs")], "BOS @ SAS")
    with pytest.raises(RuntimeError, match="captured"):
        extractor.main()
    assert selected == ["BOS_SA"]


def test_single_team_search_keeps_substring_behaviour(monkeypatch):
    selected = _run(monkeypatch, [("BOS_SAC", "Boston Celtics at Sacramento Kings")], "BOS")
    with pytest.raises(RuntimeError, match="captured"):
        extractor.main()
    assert selected == ["BOS_SAC"]
