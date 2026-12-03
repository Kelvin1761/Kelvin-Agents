import importlib.util
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import season_b as S  # noqa: E402

ENGINE_TEST = S.NBA / "nba_engine/tests/test_engine.py"


def _fixture(out_status, history):
    spec = importlib.util.spec_from_file_location("nba_engine_tests", ENGINE_TEST)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    odds, package = mod._m2_game(out_status)
    package["players"]["AAA"].append({"name": "Return", "player_id": "AAA8", "status": ""})
    package["minutes_context"]["m3_history"] = history
    return odds, package


def test_boot_zero_and_deterministic():
    d = {f"d{i}": [0.0, 0.0] for i in range(5)}
    assert S.boot(d) == (0.0, 0.0, 0.0, 10, 5)
    e = {f"d{i}": [0.1 * i, -0.05] for i in range(6)}
    assert S.boot(e) == S.boot(e)
    assert S.boot({"d": [1.0]}) is None


def test_game_day_is_us_eastern_date():
    assert S.game_day({"meta": {"date": "2026-12-03T01:00Z"}}) == date(2026, 12, 2)


def test_zero_features_m3_equals_m2():
    odds, package = _fixture("Out", {})          # no history -> pools 0
    rows = S.recompute(odds, package)
    assert rows and all(not r["affected"] and r["p_m3"] == r["p_m2"] for r in rows)


def test_out_list_comes_only_from_package_21h_and_affected_moves_probability():
    hist = {"AAA": {"AAA9": {"average": 32, "missed": 0}}}
    odds, package = _fixture("Out", hist)
    rows = [r for r in S.recompute(odds, package)]
    assert any(r["affected"] and r["first"] == 32 and r["moved"] for r in rows)
    assert all(r["p_m3"] == r["p_m2"] for r in rows if not r["affected"])
    odds, package = _fixture("", hist)           # not Out at 21:00 -> no first-game-out pool
    assert all(not r["affected"] and r["p_m3"] == r["p_m2"] for r in S.recompute(odds, package))


def test_history_uses_only_games_before_game_day(monkeypatch):
    import nba_espn_league
    import nba_minutes
    games = []
    for i in range(10):
        pl = [{"espn_id": "star", "team": "A", "MIN": 33}]
        if i < 6:
            pl.append({"espn_id": "gone", "team": "A", "MIN": 33})
        games.append({"date": f"2026-01-{i+1:02d}", "event_id": str(i), "teams": ["A", "B"], "players": pl})
    # games on / after the US game day (2026-01-11) must be invisible
    games.append({"date": "2026-01-11", "event_id": "same", "teams": ["A", "B"],
                  "players": [{"espn_id": "gone", "team": "A", "MIN": 30}]})
    monkeypatch.setattr(nba_espn_league, "season_games", lambda *a, **k: games)
    monkeypatch.setattr(nba_minutes, "starters", lambda *a, **k: {"star"})
    ctx = nba_minutes.game_context("2026-27", "01/10/2026", date(2026, 1, 11), ("A", "B"))
    assert ctx["m3_history"]["A"]["gone"]["missed"] == 4
    pkg = {"minutes_context": {"teams": {}}}
    merged = S.with_history(pkg, ctx)
    assert merged["minutes_context"]["m3_history"] is ctx["m3_history"]
    assert merged["minutes_context"]["absent_prev"] is ctx["absent_prev"]
