"""Shadow game context (Kelvin 2026-11-30): implied totals sign, earliest snapshot, as-of DvP, shrinkage, wiring."""
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nba_game_context as gc  # noqa: E402
from nba_engine import model  # noqa: E402
from nba_engine.legs import build_legs  # noqa: E402
from nba_engine.tests.test_engine import OPP, game  # noqa: E402


def odds_block(total, spread, home_fav, provider="Draft Kings"):
    return {"provider": {"name": provider}, "overUnder": total, "spread": spread, "details": "x",
            "homeTeamOdds": {"favorite": home_fav}, "awayTeamOdds": {"favorite": not home_fav}}


def test_implied_totals_home_favourite_gets_more():
    # CHA (home) -3.5, total 214.5 -> CHA 109.0, WSH 105.5
    assert gc.implied_totals(214.5, -3.5) == (109.0, 105.5)


def test_implied_totals_away_favourite_positive_home_spread():
    # OKC (away) -8.5 is home spread +8.5: away gets the larger share
    home, away = gc.implied_totals(224.5, 8.5)
    assert (home, away) == (108.0, 116.5) and home + away == 224.5


def test_parse_odds_block_uses_favourite_flag_over_spread_sign():
    parsed = gc.parse_odds_block(odds_block(224.5, -8.5, home_fav=False))   # spread field sign contradicts flag
    assert parsed["home_spread"] == 8.5 and parsed["away_total"] > parsed["home_total"]
    parsed = gc.parse_odds_block(odds_block(214.5, -3.5, home_fav=True))
    assert parsed["home_total"] == 109.0 and parsed["away_total"] == 105.5
    assert gc.parse_odds_block({"overUnder": 200}) is None and gc.parse_odds_block(None) is None


def scoreboard(total, state="pre", start="2026-12-01T01:00Z", spread=-3.5):
    return {"events": [{"id": "9", "date": start, "status": {"type": {"state": state}},
                        "competitions": [{"competitors": [
                            {"homeAway": "home", "team": {"abbreviation": "CHA"}},
                            {"homeAway": "away", "team": {"abbreviation": "WSH"}}],
                            "odds": [odds_block(total, spread, True)]}]}]}


def test_earliest_pregame_snapshot_wins_and_no_second_request(tmp_path):
    calls = []

    def fetch(total):
        def get_json(url):
            calls.append(url)
            return scoreboard(total)
        return get_json
    t1 = datetime(2026, 11, 30, 10, tzinfo=timezone.utc)
    first = gc.capture_odds(date(2026, 11, 30), "WSH", "CHA", get_json=fetch(214.5), now=t1, root=tmp_path)
    later = gc.capture_odds(date(2026, 11, 30), "WSH", "CHA", get_json=fetch(220.0),
                            now=datetime(2026, 11, 30, 23, tzinfo=timezone.utc), root=tmp_path)
    assert first["total"] == later["total"] == 214.5 and later["captured_at"] == first["captured_at"]
    assert len(calls) == 1          # a stored capture needs no request
    stored = json.loads(next(tmp_path.rglob("*.json")).read_text())
    assert stored["total"] == 214.5 and stored["home_total"] == 109.0


def test_record_first_never_overwrites(tmp_path):
    path = tmp_path / "a.json"
    gc.record_first(path, {"v": 1})
    assert gc.record_first(path, {"v": 2}) == {"v": 1} and json.loads(path.read_text()) == {"v": 1}


def test_in_play_or_started_event_is_not_recorded(tmp_path):
    live = gc.capture_odds(date(2026, 11, 30), "WSH", "CHA", get_json=lambda u: scoreboard(230, state="in"),
                           now=datetime(2026, 12, 1, 2, tzinfo=timezone.utc), root=tmp_path)
    started = gc.capture_odds(date(2026, 11, 30), "WSH", "CHA", get_json=lambda u: scoreboard(230),
                              now=datetime(2026, 12, 1, 2, tzinfo=timezone.utc), root=tmp_path)
    assert live["status"] == started["status"] == "not_pregame" and not list(tmp_path.rglob("*.json"))


# --- DvP ---------------------------------------------------------------------

def mk_game(day, a, b, a_by_pos, b_by_pos, eid):
    """a_by_pos: {pos: pts}; each position is one player, REB/AST/FG3M = pts / 10 (only PTS matters here)."""
    players, teams = [], {}
    for team, by_pos in ((a, a_by_pos), (b, b_by_pos)):
        tot = dict.fromkeys(gc.STATS, 0.0)
        for pos, pts in by_pos.items():
            players.append({"espn_id": f"{team}{pos}", "team": team, "PTS": pts, "REB": pts / 10,
                            "AST": pts / 10, "FG3M": pts / 10})
            for s, v in (("PTS", pts), ("REB", pts / 10), ("AST", pts / 10), ("FG3M", pts / 10)):
                tot[s] += v
        teams[team] = tot
    return {"date": day, "teams": teams, "players": players, "event_id": eid}


def positions_of(game_):
    return {p["espn_id"]: p["espn_id"][-1] for p in game_["players"]}


def league(n_each=30, day0=1):
    """Eight-ish teams; team X allows centres a lot, everyone else flat."""
    games = []
    teams = ["T1", "T2", "T3", "T4"]
    k = 0
    for i in range(n_each):
        for a, b in (("T1", "X"), ("T2", "T3"), ("T4", "T3")):
            k += 1
            day = f"2026-11-{(i % 27) + 1:02d}"
            games.append(mk_game(day, a, b, {"G": 20, "F": 20, "C": 50 if b == "X" else 20},
                                 {"G": 20, "F": 20, "C": 20}, str(k)))
    return games


def test_dvp_finds_the_position_the_opponent_leaks_and_is_neutral_elsewhere():
    t = gc.dvp_table(league(), date(2026, 12, 1), positions_of)
    f = t["teams"]["X"]["factor"]
    assert f["C"]["PTS"] > 1.0 > f["G"]["PTS"] - 0.5 and f["C"]["PTS"] > f["G"]["PTS"]
    assert abs(t["teams"]["T3"]["factor"]["C"]["PTS"] - 1.0) < 0.2


def test_dvp_is_as_of_no_same_day_or_future_games():
    games = league()
    cut = date(2026, 11, 10)
    before = gc.dvp_table(games, cut, positions_of)
    # a same-day and a future game that would flip the picture must change nothing
    poison = [mk_game("2026-11-10", "T1", "X", {"G": 20, "F": 20, "C": 500}, {"G": 20}, "p1"),
              mk_game("2026-11-20", "T1", "X", {"G": 20, "F": 20, "C": 500}, {"G": 20}, "p2")]
    after = gc.dvp_table(games + poison, cut, positions_of)
    assert before == after
    assert gc.dvp_table(games + poison, date(2026, 11, 21), positions_of) != before


def test_dvp_shrinks_toward_team_level_more_with_few_games():
    games = league()
    few = [g for g in games if g["teams"].get("X") is None or g["date"] <= "2026-11-03"]
    raw_n = lambda t, n: t["teams"]["X"]["games"]  # noqa: E731
    big = gc.dvp_table(games, date(2026, 12, 1), positions_of)
    small = gc.dvp_table(few, date(2026, 12, 1), positions_of)
    assert raw_n(small, 0) < raw_n(big, 0)
    assert 1.0 < small["teams"]["X"]["factor"]["C"]["PTS"] < big["teams"]["X"]["factor"]["C"]["PTS"]


def test_dvp_exact_shrink_formula():
    t = gc.dvp_table(league(), date(2026, 12, 1), positions_of, prior_games=10)
    n = t["teams"]["X"]["games"]
    zero = gc.dvp_table(league(), date(2026, 12, 1), positions_of, prior_games=10 ** 9)
    assert zero["teams"]["X"]["factor"]["C"]["PTS"] == pytest.approx(1.0, abs=1e-6)   # prior dominates -> 1
    huge_n = gc.dvp_table(league(), date(2026, 12, 1), positions_of, prior_games=0)
    raw = huge_n["teams"]["X"]["factor"]["C"]["PTS"]
    assert t["teams"]["X"]["factor"]["C"]["PTS"] == pytest.approx((n * raw + 10) / (n + 10), abs=2e-4)


def test_too_few_games_gives_no_table():
    assert gc.dvp_table(league(n_each=2), date(2026, 12, 1), positions_of)["status"] == "too_few_games"


def test_expected_pace_is_the_mean_and_needs_both_teams():
    assert gc.expected_pace({"A": {"PACE": 98}, "B": {"PACE": 102}}, "A", "B") == 100.0
    assert gc.expected_pace({"A": {"PACE": 98}}, "A", "B") is None


# --- leg factors and wiring ----------------------------------------------------

def ctx_block(total=230.0, home_total=118.0, away_total=112.0):
    return {"pace": 101.0, "league_pace": 100.0,
            "odds": {"status": "ok", "total": total, "home": "BBB", "away": "AAA", "home_total": home_total,
                     "away_total": away_total, "captured_at": "t"},
            "dvp": {"status": "ok", "league_team_per_game": {"PTS": 112.0},
                    "teams": {"AAA": {"factor": {"G": {s: 1.04 for s in gc.STATS}}},
                              "BBB": {"factor": {"G": {s: 1.10 for s in gc.STATS}}}}}}


def test_leg_context_picks_the_right_team_total_and_stat_factors():
    c = gc.leg_context(ctx_block(), "BBB", "AAA", "PTS", "G")
    assert c["ctx_team_total"] == 118.0 and c["ctx_game_total"] == 230.0
    assert c["ctx_factor"] == pytest.approx(118 / 112 * 1.04, abs=1e-3)
    reb = gc.leg_context(ctx_block(), "AAA", "BBB", "REB", "G")
    assert reb["ctx_factor"] == pytest.approx(1.01 * 1.10, abs=1e-3)       # pace ratio x DvP, no total
    ast = gc.leg_context(ctx_block(), "AAA", "BBB", "AST", "G")
    assert ast["ctx_factor"] == pytest.approx(112 / 112 * 1.01 * 1.10, abs=1e-3)
    assert gc.leg_context(ctx_block(), "AAA", "BBB", "PTS", "")["ctx_factor"] is None   # no position -> no factor
    assert gc.leg_context(None, "AAA", "BBB", "PTS", "G") is None


def test_leg_context_clips_extreme_factor():
    c = gc.leg_context(ctx_block(home_total=200.0), "BBB", "AAA", "PTS", "G")
    assert c["ctx_factor"] == gc.FACTOR_CLIP[1]


def test_p_ctx_is_shadow_and_p_final_is_untouched():
    odds, package = game()
    base, _ = build_legs(odds, package)
    package["game_context"] = ctx_block(home_total=130.0)
    for t in package["players"].values():
        for p in t:
            p["position"] = "G"
    legs, _ = build_legs(odds, package)
    assert [l.p_final for l in legs] == [l.p_final for l in base]
    assert [l.p_s for l in legs] == [l.p_s for l in base]
    assert all(l.p_ctx is None for l in base)
    shadow = [l for l in legs if l.stat == "REB" and l.p_ctx is not None]
    assert shadow and all(l.ctx["ctx_factor"] > 1 and l.p_ctx > l.p_s for l in shadow)
    assert all(l.p_ms_ctx == model.ms_prob(l.stat, l.price, l.p_ctx) for l in shadow)


def test_ctx_prob_with_unit_factor_is_s():
    odds, package = game()
    legs, _ = build_legs(odds, package)
    l = next(x for x in legs if x.p_s is not None)
    gl = package["players"][l.team][0]["gamelog"]["season_log"]
    assert model.ctx_prob(gl, l.stat, l.line, OPP, "2026-27", l.team, 1.0) == pytest.approx(l.p_s)


def test_sidecar_carries_every_ledger_ctx_name():
    from nba_engine import report
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "nba_daily_auto"))
    import nba_market_ledger as ledger
    odds, package = game()
    package["game_context"] = ctx_block()
    for t in package["players"].values():
        for p in t:
            p["position"] = "G"
    legs, _ = build_legs(odds, package)
    text = "x"
    row = report.sidecar(text, odds, package, legs, [], None, {})["legs"][0]
    assert set(ledger.CTX_COMPONENTS) <= set(row) and row["ctx_factor"] is not None
