"""過往賠率實力試上線（EXP-20270102-17）：今場價唔入、同日其他場唔影響、決定時間之後唔用、退返 A、
開關、同研究版 Rating 逐位一樣、撤回監察比較對象、撤回後唔准用舊混合預測。"""
from __future__ import annotations

import ast
import collections
import json
import math
import random
import sqlite3
from pathlib import Path

import pytest

from tennis_wc.model import match, ml_alone, past_odds
from tennis_wc.select import elo_forward, ml_forward, past_odds_forward
from test_ml_alone import _row, _snapshot, frozen  # noqa: F401 - 借用 A 嘅凍結模型 fixture

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "docs/experiments/patches/tennis_past_odds_20270102/run.py"
NAMES = {1: "Anna Smith", 2: "Mia Jones", 3: "Tie Break", 4: "Net Cord"}
D = "2026-12-05"
AS_OF = "2026-12-05T05:00:00Z"


def _research():
    """研究版 run.py 頂有 numpy／openpyxl（網球 venv 冇），所以只抽 logit、Rating、ratings_at 原文嚟跑。"""
    tree = ast.parse(RUN.read_text(encoding="utf-8"))
    keep = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in ("logit", "Rating", "ratings_at")]
    assert len(keep) == 3
    ns = {"math": math, "collections": collections}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(RUN), "exec"), ns)
    return ns


def test_rating_is_bit_identical_to_research_on_30_synthetic_games():
    rng = random.Random(20270102)
    games = []
    for i in range(30):
        w, l = rng.sample(range(1, 7), 2)
        games.append((f"2024-01-{1 + i // 4:02d}", rng.choice(("ATP", "WTA")), w, l, rng.uniform(.05, .95)))
    research = _research()["ratings_at"](games, past_odds.K, {i: g[:4] for i, g in enumerate(games)})
    mine = [(d, i, tour, w, l, p) for i, (d, tour, w, l, p) in enumerate(games)]
    for i, (d, tour, w, l, _) in enumerate(games):
        rate = past_odds.replay(mine, d)
        got = (rate.t.get((tour, w), 0.) - rate.t.get((tour, l), 0.), min(rate.n[(tour, w)], rate.n[(tour, l)]))
        assert got == research[i]                       # 逐位一樣，唔係 approx
    assert any(n >= 3 for _, n in research.values())


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript("""CREATE TABLE players(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE matches(id INTEGER PRIMARY KEY, match_date TEXT, tour TEXT, tournament_id INT, player_a_id INT, player_b_id INT,
            start_time_utc TEXT, fixture_status TEXT DEFAULT 'ACTIVE', market_event_id TEXT);
        CREATE TABLE player_aliases(alias_norm TEXT PRIMARY KEY, canonical_player_id INT);
        CREATE TABLE match_results(id INTEGER PRIMARY KEY, match_id INT, winner_player_id INT, score_json TEXT);
        CREATE TABLE raw_api_responses(id INTEGER PRIMARY KEY, response_json TEXT);
        CREATE TABLE odds_snapshots(id INTEGER PRIMARY KEY, event_id TEXT, match_id INT, bookmaker TEXT, market TEXT,
            player_a_odds REAL, player_b_odds REAL, raw_response_id INT, fetched_at TEXT);""")
    c.executemany("INSERT INTO players VALUES (?,?)", NAMES.items())
    for mid, day, a, b, odds in ((1, "2026-12-01", 1, 2, (1.5, 2.6)), (2, "2026-12-02", 1, 2, (1.4, 3.0)),
                                 (3, "2026-12-03", 2, 1, (2.6, 1.5))):
        add(c, mid, day, a, b, odds)
    past_odds._CACHE.clear()
    past_odds._RATINGS.clear()
    yield c
    past_odds._CACHE.clear()
    past_odds._RATINGS.clear()


def add(c, mid, day, a, b, odds=(1.5, 2.6), fetched=None):
    start = f"{day}T10:00:00Z"
    c.execute("INSERT INTO matches(id,match_date,tour,player_a_id,player_b_id,start_time_utc) VALUES (?,?,?,?,?,?)",
              (mid, day, "WTA", a, b, start))
    page = {"event_id": str(mid), "market": "match_winner", "player_a_name": NAMES[a], "player_b_name": NAMES[b],
            "player_a_odds": odds[0], "player_b_odds": odds[1], "start_time_utc": start}
    c.execute("INSERT INTO raw_api_responses VALUES (?,?)", (mid, json.dumps([page])))
    c.execute("INSERT INTO odds_snapshots VALUES (?,?,?,?,?,?,?,?,?)",
              (mid * 10, str(mid), mid, "Sportsbet", "match_winner", *odds, mid, fetched or f"{day}T01:00:00Z"))
    past_odds._CACHE.clear()
    past_odds._RATINGS.clear()


def _p(a, b):
    return (1 / a) / (1 / a + 1 / b)


def _expected(games, day=D):
    rate = past_odds.replay(games, day)
    return rate.t.get(("WTA", 1), 0.) - rate.t.get(("WTA", 2), 0.), rate.n[("WTA", 1)], rate.n[("WTA", 2)]


PRIOR = [("2026-12-01", 10, "WTA", 1, 2, _p(1.5, 2.6)), ("2026-12-02", 20, "WTA", 1, 2, _p(1.4, 3.0)),
         ("2026-12-03", 30, "WTA", 2, 1, _p(2.6, 1.5))]


def _ask(c, a=1, b=2, as_of=AS_OF):
    return past_odds.inputs(c, {"tour": "WTA", "player_a_id": a, "player_b_id": b}, D, as_of)


def test_today_price_is_never_used(conn):
    add(conn, 10, D, 1, 2, (1.2, 4.5))                     # 今場：賽前快照早過 as_of 都唔用
    got = _ask(conn)
    x, n_a, n_b = _expected(PRIOR)
    assert got["reason"] is None and (got["n_a"], got["n_b"]) == (n_a, n_b) == (3, 3)
    assert got["x"] == pytest.approx(x) and got["x"] > 0
    assert _ask(conn, 2, 1)["x"] == pytest.approx(-x)       # 掉轉主客剛好反號


def test_other_matches_on_the_same_day_do_not_count(conn):
    before = _ask(conn)
    add(conn, 11, D, 1, 3, (1.1, 7.0), fetched=f"{D}T02:00:00Z")
    after = _ask(conn)
    assert after == before


def test_snapshots_after_the_decision_time_are_not_used(conn):
    got = _ask(conn, as_of="2026-12-02T12:00:00Z")          # 12-03 嗰場 01:00 先抓價（遲過決定時間）
    x, n_a, n_b = _expected(PRIOR[:2])
    assert (got["n_a"], got["n_b"]) == (2, 2) and got["x"] == pytest.approx(x)


def test_one_database_scan_per_as_of_day(conn, monkeypatch):
    from tennis_wc.select import clean_price
    calls = []
    real = clean_price.clean_prematch_prices
    monkeypatch.setattr(clean_price, "clean_prematch_prices", lambda *a, **kw: calls.append(1) or real(*a, **kw))
    _ask(conn)
    _ask(conn, 2, 1, as_of="2026-12-05T06:00:00Z")
    assert len(calls) == 1


def test_database_error_has_a_reason_not_zero():
    past_odds._CACHE.clear()
    got = past_odds.inputs(sqlite3.connect(":memory:"), {"tour": "ATP", "player_a_id": 1, "player_b_id": 2}, D, AS_OF)
    past_odds._CACHE.clear()
    assert got["x"] is None and "讀庫出錯" in got["reason"]
    assert "決定時間" in past_odds.inputs(None, {}, D, "壞")["reason"]


@pytest.fixture
def coef(tmp_path, monkeypatch):
    path = tmp_path / "coef.json"
    good = {"a": 1.1, "b": .5, "k": .5, "min_prior": 3, "fit_from": "2023-04-01", "fit_to": "2024-12-31", "rows": 3000,
            "source_commit": "c" * 40, "experiment": "EXP-20270102-17"}
    monkeypatch.setattr(past_odds, "COEF", path)
    monkeypatch.setenv(past_odds.SWITCH, "1")

    def write(**changes):
        path.write_text(json.dumps({**good, **changes}))
    write()
    return write


GOOD = {"x": 1.0, "n_a": 3, "n_b": 5, "reason": None}


def test_blend_and_fallbacks(coef):
    used = past_odds.apply(.4, GOOD)
    assert used["used"] and used["n"] == 3 and used["probability"] == pytest.approx(1 / (1 + math.exp(-(1.1 * .4 + .5))))
    short = past_odds.apply(.4, {**GOOD, "n_b": 2})
    assert not short["used"] and "場數唔夠" in short["reason"] and short["probability"] == pytest.approx(1 / (1 + math.exp(-.4)))
    assert "未砌輸入" in past_odds.apply(.4, None)["reason"]
    assert "讀庫出錯" in past_odds.apply(.4, {**GOOD, "x": None, "reason": "讀庫出錯：x"})["reason"]


@pytest.mark.parametrize("change", [dict(a=None), dict(b=None), dict(k=.3), dict(min_prior=2), dict(rows=None),
                                    dict(source_commit=None), dict(fit_from=""), dict(experiment="x"), dict(a=True)])
def test_missing_or_wrong_coefficients_mean_a(coef, change):
    coef(**change)
    info = past_odds.apply(.4, GOOD)
    assert not info["used"] and info["reason"] and not past_odds.active()


def test_official_probability_blends_only_on_top_of_a(frozen, coef, monkeypatch):  # noqa: F811
    snap = {**_snapshot(_row()), "past_odds_inputs": GOOD}
    out = match.predict_match_probability(snap)
    a = 1 / (1 + math.exp(-.4))
    assert out["ml_alone"]["probability"] == pytest.approx(a)                      # A 記錄唔變
    assert out["past_odds"]["used"] and out["past_odds"]["base_probability"] == out["ml_alone"]["probability"]
    assert out["player_a_probability"] == out["past_odds"]["probability"] != out["ml_alone"]["probability"]
    without = match.predict_match_probability(_snapshot(_row()))
    assert out["ml_alone"]["formula_probability"] == without["ml_alone"]["formula_probability"]
    assert without["player_a_probability"] == pytest.approx(a) and not without["past_odds"]["used"]
    monkeypatch.setenv(past_odds.SWITCH, "0")
    off = match.predict_match_probability(snap)
    assert "past_odds" not in off and off["player_a_probability"] == without["player_a_probability"]
    monkeypatch.setenv(past_odds.SWITCH, "1")
    no_a = match.predict_match_probability({**_snapshot(None), "past_odds_inputs": GOOD})
    assert "past_odds" not in no_a                                                  # A 冇用就唔套用


def test_forward_monitors_compare_the_right_numbers():
    model = {"elo_version": "v2", "rollback": {"player_a_probability": .45}, "player_a_probability": .7,
             "ml_alone": {"used": True, "probability": .6, "formula_probability": .5},
             "past_odds": {"used": True, "base_probability": .6}}
    assert ml_forward.ml_pair(model) == (.6, .5)                                    # A 本身對舊公式，唔係混合
    assert elo_forward.v2_pair(model) == (.5, .45)
    assert past_odds_forward.past_odds_pair(model) == (.7, .6)
    assert past_odds_forward.past_odds_pair({**model, "past_odds": {"used": False, "base_probability": .6}}) is None
    old = {**model, "player_a_probability": .6}
    del old["past_odds"]
    assert ml_forward.ml_pair(old) == (old["player_a_probability"], .5)           # 舊紀錄兩個數一樣


def test_forward_verdict_rules():
    assert past_odds_forward.MILESTONES == (600, 1500) and elo_forward.MIN_DAYS == 20
    assert past_odds_forward.verdict({"days": 19, "rollback": {"ci": [.01, .02]}}) is None
    assert past_odds_forward.verdict({"days": 20, "rollback": {"ci": [.001, .02]}}) == "建議撤回"
    assert past_odds_forward.verdict({"days": 20, "rollback": {"ci": [-.001, .02]}}) == "維持試上線"


def test_withdrawn_blend_cannot_price_again(coef, monkeypatch):
    monkeypatch.setattr(ml_alone, "active", lambda: True)
    pricing = lambda used: json.dumps({"pricing": {"model": {"ml_alone": {"used": True}, "past_odds": {"used": used}}}})  # noqa: E731
    assert ml_alone.prediction_allowed(pricing(True))
    monkeypatch.setenv(past_odds.SWITCH, "0")
    assert not ml_alone.prediction_allowed(pricing(True)) and ml_alone.prediction_allowed(pricing(False))
    monkeypatch.setenv(past_odds.SWITCH, "1")
    coef(a=None)
    assert not ml_alone.prediction_allowed(pricing(True)) and not past_odds.prediction_allowed("{}")
