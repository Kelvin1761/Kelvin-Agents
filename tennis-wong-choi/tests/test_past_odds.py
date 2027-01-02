"""過往賠率實力試上線（EXP-20270102-17，D39）：今場價唔入（包括跨日改期嘅同場舊編號）、同日其他場唔影響、
決定時間之後唔用、範圍、退返 A、開關、同研究版 Rating 逐位一樣、正式勝率＝混合、撤回監察比較對象、撤回後唔准用舊混合預測。"""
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
from test_ml_alone import _row, _snapshot, db, frozen  # noqa: F401 - 借用 A 嘅凍結模型同測試庫 fixture

ROOT = Path(__file__).resolve().parents[2]
RUN = ROOT / "docs/experiments/patches/tennis_past_odds_20270102/run.py"
NAMES = {1: "Anna Smith", 2: "Mia Jones", 3: "Tie Break", 4: "Net Cord"}
D = "2026-12-05"
AS_OF = "2026-12-05T05:00:00Z"
EARLY = "2026-12-02T12:00:00Z"          # 12-03 嗰兩場 01:00 先抓價，遲過呢個決定時間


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
    # replay 收五欄 (比賽日, 次序, a, b, p)；研究版 key 係 (tour, 名)，呢度直接用同一個 tuple 做球員
    mine = [(d, i, (tour, w), (tour, l), p) for i, (d, tour, w, l, p) in enumerate(games)]
    for i, (d, tour, w, l, _) in enumerate(games):
        rate = past_odds.replay(mine, d)
        a, b = (tour, w), (tour, l)
        got = (rate.t.get(a, 0.) - rate.t.get(b, 0.), min(rate.n[a], rate.n[b]))
        assert got == research[i]                       # 逐位一樣，唔係 approx
    assert any(n >= 3 for _, n in research.values())


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.executescript("""CREATE TABLE players(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE matches(id INTEGER PRIMARY KEY, match_date TEXT, tour TEXT, tournament_id INT, player_a_id INT, player_b_id INT,
            start_time_utc TEXT, fixture_status TEXT DEFAULT 'ACTIVE', market_event_id TEXT, supersedes_match_id INT);
        CREATE TABLE player_aliases(alias_norm TEXT PRIMARY KEY, canonical_player_id INT);
        CREATE TABLE match_results(id INTEGER PRIMARY KEY, match_id INT, winner_player_id INT, score_json TEXT);
        CREATE TABLE raw_api_responses(id INTEGER PRIMARY KEY, response_json TEXT);
        CREATE TABLE odds_snapshots(id INTEGER PRIMARY KEY, event_id TEXT, match_id INT, bookmaker TEXT, market TEXT,
            player_a_odds REAL, player_b_odds REAL, raw_response_id INT, fetched_at TEXT);""")
    c.executemany("INSERT INTO players VALUES (?,?)", NAMES.items())
    for mid, day, a, b, odds in PRICES:
        add(c, mid, day, a, b, odds)
    past_odds._CACHE.clear()
    past_odds._RATINGS.clear()
    yield c
    past_odds._CACHE.clear()
    past_odds._RATINGS.clear()


def add(c, mid, day, a, b, odds=(1.5, 2.6), fetched=None, tid=1, event=None, supersedes=None):
    start = f"{day}T10:00:00Z"
    event = event or str(mid)
    c.execute("INSERT INTO matches(id,match_date,tour,tournament_id,player_a_id,player_b_id,start_time_utc,supersedes_match_id) "
              "VALUES (?,?,?,?,?,?,?,?)", (mid, day, "ATP", tid, a, b, start, supersedes))
    page = {"event_id": event, "market": "match_winner", "player_a_name": NAMES[a], "player_b_name": NAMES[b],
            "player_a_odds": odds[0], "player_b_odds": odds[1], "start_time_utc": start}
    c.execute("INSERT INTO raw_api_responses VALUES (?,?)", (mid, json.dumps([page])))
    c.execute("INSERT INTO odds_snapshots VALUES (?,?,?,?,?,?,?,?,?)",
              (mid * 10, event, mid, "Sportsbet", "match_winner", *odds, mid, fetched or f"{day}T01:00:00Z"))
    past_odds._CACHE.clear()
    past_odds._RATINGS.clear()


def _p(a, b):
    return (1 / a) / (1 / a + 1 / b)


# 之前賽事：球員 1、2 各 3 場，但兩個之前冇對過（今場係 1 對 2）
PRICES = ((1, "2026-12-01", 1, 3, (1.5, 2.6)), (2, "2026-12-01", 2, 4, (1.8, 2.0)), (3, "2026-12-02", 1, 4, (1.4, 3.0)),
          (4, "2026-12-02", 2, 3, (2.2, 1.7)), (5, "2026-12-03", 3, 1, (2.6, 1.5)), (6, "2026-12-03", 4, 2, (1.9, 1.9)))
PRIOR = [(day, mid * 10, a, b, _p(*odds)) for mid, day, a, b, odds in PRICES]       # replay 五欄


def _expected(games, day=D):
    rate = past_odds.replay(games, day)
    return rate.t.get(1, 0.) - rate.t.get(2, 0.), rate.n[1], rate.n[2]


def _ask(c, a=1, b=2, as_of=AS_OF, mid=100, tid=7):
    return past_odds.inputs(c, {"id": mid, "tournament_id": tid, "tour": "ATP", "player_a_id": a, "player_b_id": b}, D, as_of)


def test_today_price_is_never_used(conn):
    add(conn, 100, D, 1, 2, (1.2, 4.5), tid=7)             # 今場：賽前快照早過 as_of 都唔用
    got = _ask(conn)
    x, n_a, n_b = _expected(PRIOR)
    assert got["reason"] is None and (got["n_a"], got["n_b"]) == (n_a, n_b) == (3, 3)
    assert got["x"] == pytest.approx(x) and got["x"] != 0
    assert _ask(conn, 2, 1)["x"] == pytest.approx(-x)       # 掉轉主客剛好反號


def test_other_matches_on_the_same_day_do_not_count(conn):
    before = _ask(conn)
    add(conn, 11, D, 1, 3, (1.1, 7.0), fetched=f"{D}T02:00:00Z")
    after = _ask(conn)
    assert after == before


def test_snapshots_after_the_decision_time_are_not_used(conn):
    got = _ask(conn, as_of=EARLY)
    x, n_a, n_b = _expected(PRIOR[:4])
    assert (got["n_a"], got["n_b"]) == (2, 2) and got["x"] == pytest.approx(x)


def test_rescheduled_match_price_on_an_old_date_is_not_history(conn):
    """覆核甲 1 個案形狀（15772／11214）：同一 Sportsbet event ID，首價掛喺舊編號、舊比賽日；唔排走就會由 2 場變 3 場跨過門檻。"""
    add(conn, 11214, "2026-11-01", 1, 2, (1.3, 3.5), fetched="2026-10-31T01:00:00Z", tid=3, event="9001")
    add(conn, 15772, D, 1, 2, (1.25, 4.0), tid=7, event="9001")
    got = _ask(conn, as_of=EARLY, mid=15772)
    x, _, _ = _expected(PRIOR[:4])
    assert (got["n_a"], got["n_b"]) == (2, 2) and got["x"] == pytest.approx(x) and got["dropped_today"] == 1
    # 另一場比賽（球員 1 對冇往績嘅 5 號）用同一批價就照計：排走只限今場所屬嗰組
    other = past_odds.inputs(conn, {"id": 999, "tournament_id": 9, "player_a_id": 1, "player_b_id": 5}, D, EARLY)
    assert other["dropped_today"] == 0 and (other["n_a"], other["n_b"]) == (3, 0)


def test_superseded_fixture_chain_is_the_same_match(conn):
    add(conn, 60, "2026-11-01", 1, 2, (1.3, 3.5), fetched="2026-10-31T01:00:00Z", tid=3, event="E60")
    add(conn, 61, D, 1, 2, (1.25, 4.0), tid=7, event="E61", supersedes=60)
    got = _ask(conn, as_of=EARLY, mid=61)
    assert (got["n_a"], got["n_b"]) == (2, 2) and got["dropped_today"] == 1


def test_same_pair_same_event_is_a_reschedule_but_an_old_meeting_counts(conn):
    add(conn, 70, "2026-11-20", 1, 2, (1.3, 3.5), fetched="2026-11-19T01:00:00Z", tid=7, event="E70")   # 同賽事：改期
    add(conn, 80, "2026-11-01", 1, 2, (1.6, 2.4), fetched="2026-10-31T01:00:00Z", tid=3, event="E80")   # 另一個賽事，真係之前對過
    got = _ask(conn, as_of=EARLY)
    x, n_a, n_b = _expected(PRIOR[:4] + [("2026-11-01", 800, 1, 2, _p(1.6, 2.4))])
    assert (got["n_a"], got["n_b"]) == (n_a, n_b) == (3, 3) and got["x"] == pytest.approx(x) and got["dropped_today"] == 1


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


# ---- 範圍（D39）----

ATP = {"tour": "ATP", "tier": "ATP_1000"}


@pytest.mark.parametrize("ml_inputs,level,ok", [
    ({"tour": "ATP", "tier": "ATP_1000"}, "ATP_1000", True),
    ({"tour": "ATP", "tier": "GRAND_SLAM"}, "GRAND_SLAM", True),
    ({"tour": "ATP", "tier": "ATP_FINALS"}, "ATP_FINALS", True),
    ({"tour": "ATP", "tier": "UNKNOWN"}, "ATP_250", True),          # A 編碼：250／500 正賽＝UNKNOWN
    ({"tour": "ATP", "tier": "UNKNOWN"}, "ATP_500", True),
    ({"tour": "ATP", "tier": "ATP_250"}, "ATP_250", False),         # A 編碼：250／500 資格賽
    ({"tour": "ATP", "tier": "CHALLENGER"}, "CHALLENGER", False),
    ({"tour": "ATP", "tier": "UNKNOWN"}, "UNKNOWN", False),
    ({"tour": "ATP", "tier": "UNKNOWN"}, "TEAM_EVENT", False),      # 團體賽
    ({"tour": "UNKNOWN", "tier": "GRAND_SLAM"}, "GRAND_SLAM", False),
    ({"tour": "WTA", "tier": "GRAND_SLAM"}, "GRAND_SLAM", False),
    ({"tour": "WTA", "tier": "UNKNOWN"}, "WTA_500", False),
    (None, None, False),
])
def test_scope_is_men_main_tour_only(ml_inputs, level, ok):
    why = past_odds.scope(ml_inputs, level)
    assert (why is None) == ok and (ok or why)


@pytest.mark.parametrize("raw_round", ["Q1", "Q3", "Qualifying", "QUALIFYING 2nd round"])
def test_grand_slam_and_1000_qualifiers_stay_on_a(coef, raw_round):
    """A 嘅 tier 分唔到大滿貫／1000 資格賽，要睇原始輪次（覆核甲 2）；正賽照用。"""
    for tier in ("GRAND_SLAM", "ATP_1000"):
        assert "資格賽" in past_odds.scope({"tour": "ATP", "tier": tier}, tier, raw_round)
        info = past_odds.apply(.4, {**GOOD, "round": raw_round}, {"tour": "ATP", "tier": tier}, tier)
        assert not info["used"] and "資格賽" in info["reason"]
        assert past_odds.apply(.4, {**GOOD, "round": "R128"}, {"tour": "ATP", "tier": tier}, tier)["used"]


def test_scope_tiers_are_a_tiers_and_women_stay_blocked(monkeypatch):
    from tennis_wc.model.features.ml_inputs import ATP_QUALIFIER_TIERS
    assert past_odds.TOUR_TIERS | ATP_QUALIFIER_TIERS <= set(ml_alone.manifest()["tiers"])
    monkeypatch.setattr(past_odds, "WTA_ENABLED", True)         # 將來 A 對女子重開：都唔會自動連埋啟用
    assert past_odds.scope({"tour": "WTA", "tier": "GRAND_SLAM"}, "GRAND_SLAM")


# ---- 係數同套用 ----

def test_fixed_coefficients_are_live():
    coef, why = past_odds.load()
    assert why is None
    assert (coef["a"], coef["b"], coef["rows"]) == (0.4917520319303067, 0.4939912205042473, 5335)
    assert (coef["fit_from"], coef["fit_to"], coef["experiment"]) == ("2023-04-01", "2024-12-31", "EXP-20270102-17")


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
    used = past_odds.apply(.4, GOOD, ATP, "ATP_1000")
    assert used["used"] and used["n"] == 3 and used["probability"] == pytest.approx(1 / (1 + math.exp(-(1.1 * .4 + .5))))
    short = past_odds.apply(.4, {**GOOD, "n_b": 2}, ATP, "ATP_1000")
    assert not short["used"] and "場數唔夠" in short["reason"] and short["probability"] == pytest.approx(1 / (1 + math.exp(-.4)))
    assert "未砌輸入" in past_odds.apply(.4, None, ATP, "ATP_1000")["reason"]
    assert "讀庫出錯" in past_odds.apply(.4, {**GOOD, "x": None, "reason": "讀庫出錯：x"}, ATP, "ATP_1000")["reason"]
    challenger = past_odds.apply(.4, GOOD, {"tour": "ATP", "tier": "CHALLENGER"}, "CHALLENGER")
    assert not challenger["used"] and "級別" in challenger["reason"]


@pytest.mark.parametrize("change", [dict(a=None), dict(b=None), dict(k=.3), dict(min_prior=2), dict(rows=None),
                                    dict(source_commit=None), dict(fit_from=""), dict(experiment="x"), dict(a=True)])
def test_missing_or_wrong_coefficients_mean_a(coef, change):
    coef(**change)
    info = past_odds.apply(.4, GOOD, ATP, "ATP_1000")
    assert not info["used"] and info["reason"] and not past_odds.active()


def _priced(inputs, level):
    snap = {**_snapshot(inputs), "past_odds_inputs": GOOD}
    snap["match_context"] = {**snap["match_context"], "level": {"value": level}}
    return snap


def test_official_probability_is_the_blend_in_scope(frozen, coef, monkeypatch):  # noqa: F811
    out = match.predict_match_probability(_priced(_row(tier="UNKNOWN"), "ATP_250"))
    a = 1 / (1 + math.exp(-.4))
    assert out["ml_alone"]["probability"] == pytest.approx(a)                      # A 記錄唔變
    assert out["past_odds"]["used"] and out["past_odds"]["base_probability"] == out["ml_alone"]["probability"]
    assert out["player_a_probability"] == out["past_odds"]["probability"] != out["ml_alone"]["probability"]
    assert out["player_a_probability"] == pytest.approx(1 / (1 + math.exp(-(1.1 * .4 + .5))))
    assert out["player_b_probability"] == pytest.approx(1 - out["player_a_probability"])
    without = match.predict_match_probability(_snapshot(_row(tier="UNKNOWN")))
    assert out["ml_alone"]["formula_probability"] == without["ml_alone"]["formula_probability"]
    assert without["player_a_probability"] == without["ml_alone"]["probability"] and not without["past_odds"]["used"]
    challenger = match.predict_match_probability(_priced(_row(tier="CHALLENGER"), "CHALLENGER"))
    assert not challenger["past_odds"]["used"] and challenger["player_a_probability"] == challenger["ml_alone"]["probability"]
    qualifier = match.predict_match_probability(_priced(_row(tier="ATP_250"), "ATP_250"))
    assert not qualifier["past_odds"]["used"] and "資格賽" in qualifier["past_odds"]["reason"]
    women = match.predict_match_probability(_priced(_row(tour="WTA", date="2026-05-18", tier="UNKNOWN"), "WTA_500"))
    assert women["ml_alone"]["used"] and not women["past_odds"]["used"] and "女子" in women["past_odds"]["reason"]
    no_a = match.predict_match_probability(_priced(None, "ATP_250"))                 # A 冇用就唔套用，寫明原因
    assert not no_a["past_odds"]["used"] and "A 未用" in no_a["past_odds"]["reason"]
    monkeypatch.setenv(past_odds.SWITCH, "0")
    off = match.predict_match_probability(_priced(_row(tier="UNKNOWN"), "ATP_250"))
    assert "past_odds" not in off and off["player_a_probability"] == off["ml_alone"]["probability"]


# ---- 撤回監察 ----

def test_forward_monitors_compare_the_right_numbers():
    model = {"elo_version": "v2", "rollback": {"player_a_probability": .45}, "player_a_probability": .7,
             "ml_alone": {"used": True, "probability": .6, "formula_probability": .5},
             "past_odds": {"used": True, "probability": .7, "base_probability": .6}}
    assert ml_forward.ml_pair(model) == (.6, .5)                                    # A 本身對舊公式，唔係混合
    assert elo_forward.v2_pair(model) == (.5, .45)
    assert past_odds_forward.past_odds_pair(model) == (.7, .6)                      # 混合減 A，唔係 A 減 A
    assert past_odds_forward.past_odds_pair({**model, "past_odds": {"used": False, "probability": .6}}) is None
    assert past_odds_forward.past_odds_pair({**model, "player_a_probability": .6}) is None   # 唔係正式勝率嘅紀錄唔計
    old = {**model, "player_a_probability": .6}
    del old["past_odds"]
    assert ml_forward.ml_pair(old) == (.6, .5)                                      # 舊紀錄：A 就係正式勝率


def test_ledger_monitor_reads_blend_minus_a(db, frozen, coef):  # noqa: F811
    """經正式入帳路徑：正式勝率係混合，past_odds 監察＝混合減 A，ml_alone 監察仍然＝A 減舊公式。"""
    import test_elo_forward_milestone as E
    from tennis_wc.store.db import get_connection
    db.setattr(E, "_snapshot", lambda: _priced(_row(tier="UNKNOWN"), "ATP_250"))
    day = "2027-01-05"
    E._match(db, 1, day=day, at=f"{day}T01:00:00+00:00", start=f"{day}T10:00:00+00:00", result_at=f"{day}T13:00:00+00:00")
    with get_connection() as conn:
        model = json.loads(conn.execute("SELECT pricing_json FROM predictions").fetchone()[0])["pricing"]["model"]
        po, ml = past_odds_forward.comparison(conn), ml_forward.comparison(conn)
    mixed, a, formula = model["past_odds"]["probability"], model["ml_alone"]["probability"], model["ml_alone"]["formula_probability"]
    assert model["player_a_probability"] == mixed and mixed != a
    assert po["n"] == 1 and po["rollback"]["delta"] == pytest.approx(-math.log(mixed) + math.log(a))     # 球員 A 贏
    assert ml["n"] == 1 and ml["rollback"]["delta"] == pytest.approx(-math.log(a) + math.log(formula))


def test_forward_verdict_rules():
    assert past_odds_forward.MILESTONES == (600, 1500) and elo_forward.MIN_DAYS == 20
    assert past_odds_forward.verdict({"days": 19, "rollback": {"ci": [.01, .02]}}) is None
    assert past_odds_forward.verdict({"days": 20, "rollback": {"ci": [.001, .02]}}) == "建議撤回"
    assert past_odds_forward.verdict({"days": 20, "rollback": {"ci": [-.001, .02]}}) == "維持試上線"


def test_monitor_does_not_run_without_coefficients_or_switch(coef, monkeypatch, tmp_path):
    from tennis_wc.publish import telegram

    def boom(*a, **kw):
        raise AssertionError("停用時唔應該讀庫")
    monkeypatch.setattr(past_odds_forward, "comparison", boom)
    coef(a=None)
    assert telegram.past_odds_forward_milestone(tmp_path) is None
    coef()
    monkeypatch.setenv(past_odds.SWITCH, "0")
    assert telegram.past_odds_forward_milestone(tmp_path) is None


def test_withdrawn_blend_cannot_price_again(coef, monkeypatch):
    monkeypatch.setattr(ml_alone, "active", lambda: True)
    pricing = lambda used: json.dumps({"pricing": {"model": {"ml_alone": {"used": True}, "past_odds": {"used": used}}}})  # noqa: E731
    assert ml_alone.prediction_allowed(pricing(True))
    monkeypatch.setenv(past_odds.SWITCH, "0")
    assert not ml_alone.prediction_allowed(pricing(True)) and ml_alone.prediction_allowed(pricing(False))
    monkeypatch.setenv(past_odds.SWITCH, "1")
    coef(a=None)
    assert not ml_alone.prediction_allowed(pricing(True)) and ml_alone.prediction_allowed(pricing(False))


# ---- 標籤：只有用咗嘅注先標 ----

def test_label_only_on_picks_that_used_the_blend():
    from tennis_wc.select import featured
    c = sqlite3.connect(":memory:")
    c.execute("CREATE TABLE predictions(id INTEGER PRIMARY KEY, pricing_json TEXT)")
    for pid, used in ((5, True), (6, False)):
        c.execute("INSERT INTO predictions VALUES (?,?)", (pid, json.dumps({"pricing": {"model": {"past_odds": {"used": used}}}})))
    frozen_for = lambda pid: json.dumps({"prop": {"pricing_evidence_json": json.dumps({"version": 1, "match_prediction_id": pid})}})  # noqa: E731
    assert featured.past_odds_used(c, frozen_for(5)) and not featured.past_odds_used(c, frozen_for(6))
    assert not featured.past_odds_used(c, None) and not featured.past_odds_used(sqlite3.connect(":memory:"), frozen_for(5))
    pick = {"start_time_utc": "2027-01-05T10:00:00+00:00", "rank": 1, "market_key": "player_game_handicap", "odds": 1.9,
            "match_label": "A v B", "feed_market_name": "Handicap", "feed_selection_name": "A"}
    assert any("過往賠率實力" in line for line in featured._pick_lines([{**pick, "past_odds_used": True}]))
    assert not any("過往賠率實力" in line for line in featured._pick_lines([pick]))
    assert "八成幾係挑戰賽" in past_odds.TOOLTIP and "−0.0041 [−0.0079, −0.0007]" in past_odds.TOOLTIP
