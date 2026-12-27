"""League tables from ESPN box scores (2026-10-31; the only source since EXP-20261101-60).

EXP-20261031-01 measured the box-score tables against nba_api's: team pace
within 0.65 (median), defensive rating within 0.85, DEF_RANK within one place,
player true shooting / eFG identical, usage within 0.6.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

NBA_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA_ROOT))
sys.path.insert(0, str(NBA_ROOT / "nba_data_extractor" / "scripts"))
import nba_espn_league as L  # noqa: E402
import nba_extractor as X  # noqa: E402

SUMMARY = json.loads((Path(__file__).parent / "fixtures" / "espn_summary_mia_atl_20261028.json")
                     .read_text(encoding="utf-8"))
DAY = date(2026, 10, 28)


@pytest.fixture(autouse=True)
def _cache(monkeypatch, tmp_path):
    monkeypatch.setenv("WC_NBA_ESPN_BOX_DIR", str(tmp_path / "espn_box"))


def test_summary_parses_into_team_totals_and_player_lines():
    game = L.parse_summary(SUMMARY, DAY)
    mia, atl = game["teams"]["MIA"], game["teams"]["ATL"]
    assert (mia["PTS"], atl["PTS"]) == (129, 117)
    assert (mia["FGM"], mia["FGA"], mia["OREB"], mia["TOV"]) == (51, 96, 12, 16)  # team TOV incl. team-credited
    assert mia["PLAYER_TOV"] == 14 and mia["MIN"] == 240
    giannis = next(p for p in game["players"] if p["name"] == "Giannis Antetokounmpo")
    assert (giannis["MIN"], giannis["PTS"], giannis["FGM"], giannis["FGA"], giannis["FTA"]) == (31, 24, 11, 18, 5)
    assert all(p["MIN"] > 0 for p in game["players"]), "DNPs are not lines"


def test_overtime_minutes_come_from_line_scores():
    summary = json.loads(json.dumps(SUMMARY))
    for competitor in summary["header"]["competitions"][0]["competitors"]:
        competitor["linescores"].append({"displayValue": "10"})
    for side in summary["boxscore"]["players"]:
        block = side["statistics"][0]
        index = block["names"].index("MIN")
        active = [a for a in block["athletes"] if a.get("stats") and a["stats"][index] not in ("", "0")][:5]
        for athlete in active:
            athlete["stats"][index] = str(int(athlete["stats"][index]) + 5)
    assert L.parse_summary(summary, DAY)["teams"]["MIA"]["MIN"] == 265


def test_team_table_matches_hand_arithmetic():
    game = L.parse_summary(SUMMARY, DAY)
    table = L.team_advanced([game])
    mia, atl = game["teams"]["MIA"], game["teams"]["ATL"]
    poss_mia = 0.98 * (96 + 0.44 * 23 - 12 + 16)
    assert table["MIA"]["OFF_RATING"] == round(100 * 129 / poss_mia, 1)
    assert table["MIA"]["DEF_RATING"] == table["ATL"]["OFF_RATING"]
    assert table["MIA"]["PACE"] == table["ATL"]["PACE"]
    assert {table["MIA"]["DEF_RANK"], table["ATL"]["DEF_RANK"]} == {1, 2}
    assert table["MIA"]["source"] == "espn_box"
    assert mia["MIN"] == atl["MIN"] == 240


def test_player_table_keys_by_espn_athlete_id():
    game = L.parse_summary(SUMMARY, DAY)
    table = L.player_advanced([game])
    row = table["3032977"]
    assert all(key.isdigit() for key in table), "keyed by ESPN athlete id"
    assert row["TS_PCT"] == round(100 * 24 / (2 * (18 + 0.44 * 5)), 1)
    assert row["EFG_PCT"] == round(100 * 11 / 18, 1)       # 0 threes made
    assert row["OFF_RATING"] is None and row["PIE"] is None   # filled from lineups, PIE never


def test_season_games_reads_only_the_window_and_caches_closed_days():
    calls = []

    class Resp:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    def get(url, timeout=None):
        calls.append(url)
        if "scoreboard" in url:
            day = url.split("dates=")[1][:8]
            events = [{"id": "401909881", "season": {"type": 2},
                       "status": {"type": {"completed": True}}}] if day == "20261028" else []
            return Resp({"events": events})
        return Resp(SUMMARY)

    games = L.season_games("2026-27", "10/28/2026", get=get)
    assert len(games) == 1 and games[0]["date"] == "2026-10-28"
    assert not any("dates=20261029" in url for url in calls), "no day after the window"
    first = len(calls)
    L.season_games("2026-27", "10/28/2026", get=get)
    assert len(calls) == first, "closed days and final games are never fetched twice"


def test_extractor_league_tables_come_from_espn(monkeypatch):
    game = L.parse_summary(SUMMARY, DAY)
    monkeypatch.setattr(L, "season_games", lambda *a, **k: [game])
    lineup_game = {"players": {"3032977": {"name": "Giannis Antetokounmpo", "minutes": 31,
                                           "off_poss": 64, "def_poss": 63, "pts_for": 70,
                                           "pts_against": 66}}}
    monkeypatch.setattr(X.nba_espn_lineups, "season_lineups", lambda *a, **k: [lineup_game])
    sources = {}
    ts, adv = X.espn_league_tables("2026-27", "2026-10-29", sources)
    assert set(ts) == {"MIA", "ATL"} and "3032977" in adv
    assert adv["3032977"]["DEF_RATING"] == round(100 * 66 / (63 * 1.016), 1), "on-court rating from lineups"
    assert sources["player_advanced"]["on_court_filled"] == 1
    assert sources["team_stats"]["source"] == "espn_box" and sources["team_stats"]["rows"] == 2
    assert not sources["team_stats"]["fallback_used"], "ESPN is the source, not a fallback"
    assert sources["key_defenders"]["unavailable"] == "stats_nba_tracking_only"
    monkeypatch.setattr(L, "season_games", lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    assert X.espn_league_tables("2026-27", "2026-10-29", {}) == ({}, {}), "ESPN down: empty, caller fails closed"


def test_team_context_comes_from_espn_box_scores(tmp_path, monkeypatch):
    """S_v2/S_v3 opponent context comes from the same ESPN box scores (2026-11-01).

    Before this, nba_team_context still asked stats.nba.com's LeagueGameLog, so
    during the block 22% of MS2/MS3 legs had no opponent context and all three
    forward tests read INVALID_DATA.
    """
    import nba_team_context as tc

    class Resp:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    def get(url, timeout=None):
        if "scoreboard" in url:
            day = url.split("dates=")[1][:8]
            events = [{"id": "401909881", "season": {"type": 2},
                       "status": {"type": {"completed": True}}}] if day in ("20261028", "20251028") else []
            return Resp({"events": events})  # 2025-10-28 stands in for last season's league average
        return Resp(SUMMARY)

    bundle = tc.fetch_bundle("2026-27", "2025-26", "10/28/2026", tmp_path / "ctx.json", get=get)
    regular = bundle["tables"]["Regular Season"]
    assert regular["status"] == "available" and regular["source"] == "espn_box"
    assert sorted(r["TEAM_ABBREVIATION"] for r in regular["rows"]) == ["ATL", "MIA"]
    context = tc.opponent_context(bundle, "ATL", date(2026, 10, 29))
    assert context["status"] == "available"
    assert context["allowed"]["PTS"] == [129.0]  # what ATL allowed = MIA's points
    assert tc.opponent_context(bundle, "ATL", DAY)["allowed"]["PTS"] == []  # strictly before the cutoff day


def test_missing_assists_rejects_incomplete_box_but_real_zero_is_valid():
    summary = json.loads(json.dumps(SUMMARY))
    block = summary['boxscore']['players'][0]['statistics'][0]
    index = block['names'].index('AST')
    block['names'].pop(index)
    for athlete in block['athletes']:
        if len(athlete.get('stats') or []) > index:
            athlete['stats'].pop(index)
    assert L.parse_summary(summary, DAY) is None
    assert L.parse_summary(SUMMARY, DAY) is not None


def test_invalid_raw_cache_is_refetched(monkeypatch):
    import nba_espn_lineups
    bad = json.loads(json.dumps(SUMMARY))
    bad['boxscore']['players'][0]['statistics'][0]['athletes'] = []
    calls = []
    def fetch(event_id, day, *, get=None, refresh=False):
        calls.append(refresh)
        return SUMMARY if refresh else bad
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', fetch)
    assert L._game('123', DAY) is not None
    assert calls == [False, True]
    assert L._game('123', DAY) is not None
    assert calls == [False, True]


def test_cached_game_missing_assists_is_invalid():
    game = L.parse_summary(SUMMARY, DAY)
    del game['players'][0]['AST']
    assert not L.valid_game(game)


def test_zero_minute_player_stats_count_in_team_totals():
    summary = json.loads(json.dumps(SUMMARY))
    block = summary['boxscore']['players'][0]['statistics'][0]
    template = next(a for a in block['athletes'] if a.get('stats') and not a.get('didNotPlay'))
    athlete = json.loads(json.dumps(template))
    athlete['athlete'] = {'id': '999999', 'displayName': 'Zero Minute'}
    athlete['stats'] = ['0-0' if name in ('FG', '3PT', 'FT') else '0' for name in block['names']]
    athlete['stats'][block['names'].index('REB')] = '1'
    block['athletes'].append(athlete)
    game = L.parse_summary(summary, DAY)
    assert game is not None and L.valid_game(game)
    assert any(p['espn_id'] == '999999' and p['REB'] == 1 for p in game['players'])
    game['teams'][next(iter(game['teams']))]['REB'] += 1
    assert not L.valid_game(game)


def test_inactive_dash_minutes_zero_placeholder_and_contradictions():
    import copy
    summary = copy.deepcopy(SUMMARY)
    block = summary['boxscore']['players'][0]['statistics'][0]
    names = block['names']
    stats = ['0-0' if name in ('FG', '3PT', 'FT') else '0' for name in names]
    stats[names.index('MIN')] = '--'
    player = {'active': False, 'didNotPlay': False, 'stats': stats,
              'athlete': {'id': 'placeholder', 'displayName': 'Placeholder'}}
    block['athletes'].append(player)
    game = L.parse_summary(summary, DAY)
    assert game is not None and all(p['espn_id'] != 'placeholder' for p in game['players'])
    assert L.parse_summary(summary, DAY) == game
    player['stats'][names.index('PTS')] = '1'
    assert L.parse_summary(summary, DAY) is None
    player['stats'][names.index('PTS')] = '0'
    player['active'] = True
    assert L.parse_summary(summary, DAY) is None


def test_invalid_cached_game_timeout_isolated_and_retried_after_cooldown(monkeypatch):
    import nba_espn_lineups
    game = L.parse_summary(SUMMARY, DAY)
    bad = json.loads(json.dumps(game))
    bad['players'] = []
    L._write(L.cache_root() / 'games' / 'bad.json', bad)
    L._write(L.cache_root() / 'games' / 'good.json', game)
    monkeypatch.setattr(L, '_scoreboard_events', lambda day, get=None: [
        {'id': 'bad', 'season_type': 2, 'final': True},
        {'id': 'good', 'season_type': 2, 'final': True},
    ] if day == DAY else [])
    calls = []
    def fetch(*args, **kwargs):
        calls.append(1)
        raise TimeoutError('test timeout')
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', fetch)
    for _ in range(2):
        assert [g['event_id'] for g in L.season_games('2026-27', '10/28/2026')] == ['good']
    assert len(calls) == 1
    monkeypatch.setattr(L.time, 'monotonic', lambda: float('inf'))
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', lambda *a, **k: SUMMARY)
    assert {g['event_id'] for g in L.season_games('2026-27', '10/28/2026')} == {'bad', 'good'}


def test_incomplete_refresh_is_backed_off_then_recovered(monkeypatch):
    import nba_espn_lineups
    bad = json.loads(json.dumps(SUMMARY))
    bad['boxscore']['players'][0]['statistics'][0]['athletes'] = []
    calls = []
    def fetch(*args, **kwargs):
        calls.append(kwargs.get('refresh', False))
        return bad
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', fetch)
    assert L._game('incomplete', DAY) is None
    assert calls == [False, True]
    assert L._game('incomplete', DAY) is None
    assert calls == [False, True]
    monkeypatch.setattr(L.time, 'monotonic', lambda: float('inf'))
    monkeypatch.setattr(nba_espn_lineups, 'fetch_summary', lambda *a, **k: SUMMARY)
    assert L._game('incomplete', DAY) is not None
    assert L._game('incomplete', DAY) is not None
