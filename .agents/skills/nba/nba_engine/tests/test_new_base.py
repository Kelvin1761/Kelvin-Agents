"""EXP-20261224-47 新底（試上線）：特徵同 build27 逐格一樣、numpy 樹同 xgboost 次序一樣、開關預設 0、缺嘢退舊底、新舊兩個機率都入帳。"""
import json
import math
import runpy
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import nba_new_base_features as F  # noqa: E402
from nba_engine import model, new_base, report  # noqa: E402
from nba_engine.legs import build_legs  # noqa: E402


@pytest.fixture(autouse=True)
def _absence_base_off(monkeypatch):
    """呢份檔測現行新底；傷停名單版（預設開）另喺 nba_engine/tests/test_new_base_absence.py 測。"""
    monkeypatch.setenv("WC_NBA_ABSENCE_BASE", "0")


ROOT = Path(__file__).resolve().parents[5]
BUILD27 = ROOT / "docs/experiments/patches/nba_model_profit_20261224/build27.py"


# ── numpy 樹 ──────────────────────────────────────────────────────────────────
def _forest(**trees):
    """trees: 名 → list of (feature, threshold, left, right, default_left, value) 節點；同一長度。"""
    names = list(trees)
    pack = lambda i: np.array([[n[i] for n in trees[k]] for k in names])  # noqa: E731
    return {"t__feature": pack(0), "t__threshold": pack(1).astype(np.float32), "t__left": pack(2), "t__right": pack(3),
            "t__default_left": pack(4).astype(bool), "t__value": pack(5).astype(np.float32)}


def test_forest_walks_like_xgboost_and_adds_trees_in_order():
    # 樹 0（組 0）：x0 < 0.5 → 1.0；否則 x1 < 2（缺值行左）→ 2.0 / 3.0。樹 1（組 1）：一片葉 0.25
    z = _forest(a=[(0, .5, 1, 2, 0, 0), (0, 0, -1, -1, 0, 1.0), (1, 2, 3, 4, 1, 0), (0, 0, -1, -1, 0, 2.0), (0, 0, -1, -1, 0, 3.0)],
                b=[(0, 0, -1, -1, 0, .25)] + [(0, 0, -1, -1, 0, 0)] * 4)
    z.update({"t__group": np.array([0, 1]), "t__bias": np.array([.5, -.5], np.float32), "t__depth": np.array(2)})
    f = new_base.Forest(z, "t")
    X = np.array([[0.0, 0.0], [1.0, 1.0], [1.0, 5.0], [1.0, np.nan], [0.5, 0.0]], np.float32)
    m = f.margin(X)
    assert m.dtype == np.float32
    assert m[:, 0].tolist() == [1.5, 2.5, 3.5, 2.5, 2.5]       # 0.5 唔係 < 0.5 → 行右
    assert m[:, 1].tolist() == [-.25] * 5
    # poisson 用 base_margin（取代 bias）
    assert f.margin(X[:1], np.array([10.0]))[:, 0].tolist() == [11.0]


def test_forest_sums_float32_sequentially_not_pairwise():
    leaf = lambda v: [(0, 0, -1, -1, 0, v)]  # noqa: E731
    z = _forest(a=leaf(16777216.0), b=leaf(1.0), c=leaf(1.0))
    z.update({"t__group": np.array([0, 0, 0]), "t__bias": np.array([0], np.float32), "t__depth": np.array(0)})
    out = new_base.Forest(z, "t").margin(np.zeros((1, 1), np.float32))
    assert out[0, 0] == np.float32(16777216.0)                    # pairwise 會係 16777218


def test_model_value_rounds_like_build27_csv_then_predict():
    assert new_base.model_value("z_rate_s_pts", 23.456789) == 23.457
    assert new_base.model_value("z_minutes_s", 31.234567) == 31.235
    assert new_base.model_value("z_opp_f_pts", 0.123456) == 0.123
    # 雙重捨入：先 %.5g 變 1.235，再 %.3g 變 1.24（直接 %.3g 會係 1.23）
    assert new_base.model_value("z_opp_f_pts", 1.2349996) == 1.24
    assert new_base.model_value("z_rate_s_pts", 1.2349996) == 1.235
    assert new_base.model_value("z_minutes_career", 1234) == 1234.0  # 整數欄唔捨入
    for bad in (float("nan"), None, True, "1"):
        with pytest.raises(ValueError):
            new_base.model_value("z_opp_f_pts", bad)


def test_nb_matches_lgamma_reference_and_absorbs_tail():
    mu, k = np.array([6.3, 0.4, 28.0], np.float32), np.array([9.0, 0.06, 700.0], np.float32)
    got = new_base.nb(mu, k, 40)
    for i in range(3):
        p = float(k[i] / (k[i] + mu[i]))
        n = float(k[i])
        ref = [math.exp(math.lgamma(x + n) - math.lgamma(n) - math.lgamma(x + 1) + n * math.log(p) + x * math.log1p(-p)) for x in range(41)]
        ref[-1] += 1 - sum(ref)
        assert np.allclose(got[i], np.clip(ref, 1e-12, 1), rtol=1e-11, atol=1e-14)
    assert np.allclose(got.sum(1), 1, atol=1e-9)


def test_softmax_matches_manual():
    m = np.array([[0.1, 2.0, -1.0], [5.0, 5.0, 5.0]], np.float32)
    p = new_base.softmax(m)
    assert p.dtype == np.float32 and np.allclose(p.sum(1), 1, atol=1e-6)
    e = np.exp(m.astype(float) - m.max(1, keepdims=True))
    assert np.allclose(p, e / e.sum(1, keepdims=True), atol=1e-7)


def _tiny_model(tmp_path):
    cols = ["z_minutes_s", "z_rate_s_pts", "z_rate_s_reb", "z_rate_s_ast", "z_rate_s_fg3m"]
    leaf = {"feature": [[0]], "threshold": [[0.0]], "left": [[-1]], "right": [[-1]], "default_left": [[False]], "value": [[0.0]],
            "group": [0], "bias": [0.0], "depth": 0}
    arrays = {}
    for name in ["minutes"] + [f"{s}_{kind}" for s in new_base.STATS for kind in ("two", "direct")]:
        spec = dict(leaf)
        if name == "minutes":   # 兩格：bias log 3 → 75% / 25%
            spec = dict(leaf, feature=[[0], [0]], threshold=[[0.0], [0.0]], left=[[-1], [-1]], right=[[-1], [-1]],
                        default_left=[[False], [False]], value=[[0.0], [0.0]], group=[0, 1], bias=[math.log(3), 0.0])
        for k, v in spec.items():
            arrays[f"{name}__{k}"] = np.array(v)
    cal = {s: {"q": [0.0, 1.0, math.log(50), 0.0], "q3": [0.0, 1.0, math.log(50), 0.0]} for s in new_base.STATS}
    meta = {"columns": cols, "mids": [20.0, 30.0], "ymax": {"PTS": 60, "REB": 30, "AST": 25, "FG3M": 15}, "cal": cal, "exp": "EXP-T"}
    path = tmp_path / "trees.npz"
    np.savez(path, meta=np.array(json.dumps(meta)), **arrays)
    return new_base.Model(path, "f" * 64)


def test_model_pipeline_two_stage_plus_direct_means(tmp_path):
    m = _tiny_model(tmp_path)
    row = {"z_minutes_s": 30.0, "z_rate_s_pts": 15.0, "z_rate_s_reb": 6.0, "z_rate_s_ast": 3.0, "z_rate_s_fg3m": 1.5}
    (d,) = m.distributions([row])
    for s, mu in (("PTS", 15.0), ("REB", 6.0)):
        pmf = d[s]
        assert abs(pmf.sum() - 1) < 1e-6
        two = .75 * mu / 30 * 20 + .25 * mu / 30 * 30                # 兩段式：每分鐘產量 × 分鐘格中位，按機會加權
        assert pmf @ np.arange(len(pmf)) == pytest.approx((two + mu) / 2, rel=2e-3)
    assert new_base.tail(d["PTS"], 0) is None and new_base.tail(d["PTS"], 61) is None
    assert new_base.tail(d["PTS"], 1) == pytest.approx(1 - d["PTS"][0])
    assert m.model_id == "EXP-T:" + "f" * 12


def test_game_probabilities_never_raises_and_says_why(monkeypatch, tmp_path):
    assert new_base.game_probabilities({})[2] == "no_package_features"
    assert new_base.game_probabilities({"new_base": {"status": "history_incomplete"}})[2] == "package:history_incomplete"
    unset = tmp_path / "m.json"
    unset.write_text(json.dumps({"trees": {"file": "x.npz", "sha256": None}}))
    monkeypatch.setattr(new_base, "MANIFEST", unset)
    probs, why, default, mid = new_base.game_probabilities({"new_base": {"status": "available", "features": {}, "missing": {"AAA": {"7": "history_lt5"}}}})
    assert (probs, default, mid) == ({}, "game_missing_features", None) and why == {"7": "history_lt5"}
    unset.write_text(json.dumps({"trees": {"file": "x.npz", "sha256": "0" * 64}}))
    monkeypatch.setenv(new_base.DIR_ENV, str(tmp_path))
    assert new_base.game_probabilities({"new_base": {"status": "available"}})[2] == "model_unavailable:file_missing"
    (tmp_path / "x.npz").write_bytes(b"not the model")
    assert new_base.game_probabilities({"new_base": {"status": "available"}})[2] == "model_unavailable:sha_mismatch"


def test_switch_defaults_on_and_zero_rolls_back(monkeypatch):
    monkeypatch.delenv(new_base.ENV, raising=False)
    assert new_base.enabled()
    for v in ("0", "", "true", "yes", "2"):
        monkeypatch.setenv(new_base.ENV, v)
        assert not new_base.enabled()
    monkeypatch.setenv(new_base.ENV, "1")
    assert new_base.enabled()


# ── 特徵：同 build27.py 原檔逐格一樣（合成數據）────────────────────────────────────
HOOPR_COLS = ["game_id", "game_date", "season_type", "athlete_id", "team_id", "team_abbreviation", "opponent_team_id", "starter",
              "home_away", "athlete_position_abbreviation", *F.HOOPR]
TEAMS = {1: "AAA", 2: "BBB", 3: "CCC", 4: "DDD", 5: "EEE", 6: "GS"}
POSITIONS = ["PG", "SG", "SF", "PF", "C", "G", "GF", None]


def _season(year, start, days, seed, playoff_days=0, moved=None):
    rng = np.random.default_rng(seed)
    rows, gid, d0 = [], year * 100000, date.fromisoformat(start)
    for d in range(days):
        day = (d0 + timedelta(d)).isoformat()
        order = rng.permutation(6) + 1
        for g in range(3):
            gid += 1
            a, b = int(order[2 * g]), int(order[2 * g + 1])
            for team, opp, side in ((a, b, "home"), (b, a, "away")):
                ids = [team * 100 + i for i in range(8)]
                if moved:                                             # 中途轉會：moved[0] 喺 moved[1] 之後跟 moved[2]
                    ids = [i for i in ids if not (i == moved[0] and day >= moved[1])] + ([moved[0]] if team == moved[2] and day >= moved[1] else [])
                for slot, aid in enumerate(ids):
                    starter = slot < 5
                    mn = float(rng.integers(24, 41) if starter else rng.integers(6, 30))
                    if rng.random() < .08:
                        mn = 0.0 if rng.random() < .5 else None
                    fga = int(rng.integers(0, 20)); fgm = int(rng.integers(0, fga + 1)); fg3a = int(rng.integers(0, fga + 1))  # noqa: E702
                    fg3m = int(rng.integers(0, min(fg3a, fgm) + 1)); fta = int(rng.integers(0, 10)); ftm = int(rng.integers(0, fta + 1))  # noqa: E702
                    oreb, dreb = int(rng.integers(0, 5)), int(rng.integers(0, 10))
                    rows.append(dict(game_id=gid, game_date=day, season_type=3 if d >= days - playoff_days else 2, athlete_id=aid,
                                     team_id=team, team_abbreviation=TEAMS[team], opponent_team_id=opp, starter=starter, home_away=side,
                                     athlete_position_abbreviation=POSITIONS[aid % 8], minutes=mn, points=2 * (fgm - fg3m) + 3 * fg3m + ftm,
                                     rebounds=oreb + dreb, assists=int(rng.integers(0, 10)), three_point_field_goals_made=fg3m,
                                     field_goals_attempted=fga, three_point_field_goals_attempted=fg3a, free_throws_attempted=fta,
                                     field_goals_made=fgm, free_throws_made=ftm, offensive_rebounds=oreb, defensive_rebounds=dreb,
                                     turnovers=int(rng.integers(0, 5)), steals=int(rng.integers(0, 3)), blocks=int(rng.integers(0, 3)),
                                     fouls=int(rng.integers(0, 6))))
    return rows


@pytest.fixture(scope="module")
def synthetic():
    return {2025: _season(2025, "2024-10-22", 40, 1), 2026: _season(2026, "2025-10-21", 44, 2, playoff_days=2),
            2027: _season(2027, "2026-10-21", 32, 3, moved=(105, "2026-11-10", 2))}


def _mine(frames, days=None, mutate=None):
    """新特徵程式（normalize + walk），候選人 = 當日 box 入面嘅人（同 build27 一樣，只係用嚟對數）。"""
    prep = lambda y, thr: F.normalize([F.from_hoopr(r) for r in frames[y]], y, min_team_games=thr)  # noqa: E731
    career = {}
    for y in (2025,):
        for r in prep(y, 40):
            career[r["athlete_id"]] = career.get(r["athlete_id"], 0) + 1
    rows = prep(2026, 40) + prep(2027, 8)
    cur = [r for r in rows if r["season"] == 2027]
    days = days or sorted({r["date"] for r in cur})
    today = {}
    for r in cur:
        today.setdefault(r["date"], {})[r["date"], r["athlete_id"]] = r
    if mutate:
        rows = mutate(rows)
    return dict(F.walk(rows, 2027, career, days, lambda d, h: today.get(d, {})))


def test_features_match_build27_cell_by_cell(synthetic, tmp_path, monkeypatch):
    pd = pytest.importorskip("pandas")
    frames = {y: pd.DataFrame(v, columns=HOOPR_COLS) for y, v in synthetic.items()}
    empty = pd.DataFrame(columns=HOOPR_COLS)
    monkeypatch.setattr(pd, "read_parquet", lambda p, *a, **k: frames.get(int(Path(p).stem.split("_")[-1]), empty).copy())
    monkeypatch.setattr(sys, "argv", ["build27.py", str(tmp_path / "src"), str(ROOT), str(tmp_path / "out"), "2027"])
    runpy.run_path(str(BUILD27), run_name="build27")
    want = pd.read_csv(tmp_path / "out/feat.2027.csv", dtype=str, keep_default_na=False)
    assert len(want) > 300
    got = _mine(synthetic)
    fmt = lambda v: ("%.5g" % v) if isinstance(v, float) else str(v)  # noqa: E731
    have = {(d, str(pid)): f for d, day in got.items() for (_, pid), (f, why) in day.items() if f is not None}
    assert set(have) == set(zip(want.date, want.player_id))
    cols = [c for c in want if c.startswith("z_")]
    assert len(cols) == 102 and set(cols) == set(next(iter(have.values())))
    bad = [(r.date, r.player_id, c) for r in want.itertuples() for c in cols if fmt(have[r.date, r.player_id][c]) != getattr(r, c)]
    assert not bad, bad[:10]


def test_features_ignore_game_day_and_later_results(synthetic):
    """洩漏：game_day 當日同之後嘅賽果、分鐘、首發全部亂改，當日特徵一格都唔准變；冇落場嘅人一樣計到。"""
    day = "2026-11-12"
    rng = np.random.default_rng(9)

    def scramble(rows):
        out = []
        for r in rows:
            if r["date"] >= day:
                r = dict(r, starter=bool(rng.random() < .5), **{k: float(rng.integers(1, 30)) for k in F.NUM})
            out.append(r)
        return out
    a, b = _mine(synthetic, [day]), _mine(synthetic, [day], scramble)
    assert a == b and sum(f is not None for f, _ in a[day].values()) > 10
    # 當日 DNP（minutes 0）嘅人：box 冇佢，但賽前照計到
    dnp = {(r["athlete_id"], r["team_id"], r["opponent_team_id"], r["home_away"] == "home") for r in synthetic[2027]
           if r["game_date"] == day and r["minutes"] == 0.0}
    assert dnp
    aid, tid, opp, home = sorted(dnp)[0]
    rows = F.normalize([F.from_hoopr(r) for r in synthetic[2026]], 2026, min_team_games=40) + \
        F.normalize([F.from_hoopr(r) for r in synthetic[2027]], 2027, min_team_games=8)
    cand = {"x": dict(athlete_id=aid, team_id=tid, team_abbreviation=F.canonical_team_abbr(TEAMS[tid]), opponent_team_id=opp,
                      home=home, season_type=2, pos="G")}
    ((_, res),) = F.walk(rows, 2027, {}, [day], lambda d, h: cand)
    f, why = res["x"]
    assert why in (None, "below_15_minutes") and (f is None or f["z_usage_posg"] == 1.0)


def test_game_context_uses_schedule_roster_and_says_why(synthetic, monkeypatch):
    prior = F.normalize([F.from_hoopr(r) for r in synthetic[2026]], 2026, min_team_games=40)
    teams = {F.canonical_team_abbr(v): k for k, v in TEAMS.items()}
    monkeypatch.setattr(F, "load_prior", lambda path=None: (prior, {}, teams, {"season": 2026}))
    raw = [F.from_hoopr(r) for r in synthetic[2027]]
    monkeypatch.setattr(F, "espn_records", lambda *a, **k: (raw, {"games": 1, "games_without_meta": 0}))
    game = {"season": {"type": 2}, "away": {"abbreviation": "AAA", "id": "1"}, "home": {"abbreviation": "GSW", "id": "6"}}
    # 100 號 box 位置係 C（POSITIONS[4]），名單寫 PG → 要跟名單；601 號名單冇位置 → 用佢上一場（SG → G）
    players = {"AAA": [{"player_id": 100, "position": "PG"}, {"player_id": 999}], "GSW": [{"player_id": "601", "position": ""}]}
    ctx = F.game_context("2026-27", "11/11/2026", date(2026, 11, 12), game, players)
    assert ctx["status"] == "available" and ctx["missing"]["AAA"]["999"] == "history_lt5"
    f = ctx["features"]["AAA"]["100"]
    assert (f["z_usage_posg"], f["z_usage_posc"], f["z_rest_home"]) == (1.0, 0.0, 0.0)   # 位置跟名單、主客跟賽程
    g = ctx["features"]["GSW"]["601"]
    assert (g["z_usage_posg"], g["z_rest_home"]) == (1.0, 1.0)
    json.dumps(ctx, allow_nan=False)
    assert F.game_context("2026-27", "", date(2026, 11, 12), {**game, "season": {"type": 5}}, players)["status"] == "unsupported_season_type:5"
    assert F.game_context("2026-27", "", date(2026, 11, 12), {"season": {"type": 2}, "away": {"abbreviation": "AAA"},
                                                              "home": {"abbreviation": "GSW"}}, players)["status"] == "team_id_unknown"
    monkeypatch.setattr(F, "espn_records", lambda *a, **k: (raw, {"games": 1, "games_without_meta": 1}))
    assert F.game_context("2026-27", "11/11/2026", date(2026, 11, 12), game, players)["status"] == "history_incomplete"
    with monkeypatch.context() as m:
        m.setattr(F, "load_prior", lambda *_: pytest.fail("contradictory cutoff must not open history"))
        assert F.game_context("2026-27", "11/12/2026", date(2026, 11, 12), game, players)["status"] == "history_cutoff_mismatch"
    monkeypatch.setattr(F, "espn_records", lambda *a, **k: (raw, {"games": 1, "games_without_meta": 0, "games_missing_box": 1}))
    assert F.game_context("2026-27", "11/11/2026", date(2026, 11, 12), game, players)["status"] == "history_incomplete"


def test_parse_meta_reads_home_ids_starters_and_positions():
    summary = {"header": {"competitions": [{"competitors": [
        {"homeAway": "home", "team": {"id": "9", "abbreviation": "GS"}}, {"homeAway": "away", "team": {"id": "2", "abbreviation": "BOS"}}]}]},
        "boxscore": {"players": [{"statistics": [{"athletes": [
            {"athlete": {"id": "11", "position": {"abbreviation": "PG"}}, "starter": True},
            {"athlete": {"id": "12"}, "starter": "?"}]}]}]}}
    meta = F.parse_meta(summary)
    assert meta["teams"] == {"GSW": {"id": 9, "home": True}, "BOS": {"id": 2, "home": False}}
    assert meta["players"] == {"11": {"starter": True, "pos": "PG"}, "12": {"starter": None, "pos": ""}}
    assert F.parse_meta({}) is None


# ── legs 接駁：開關預設 0、兩個機率入帳、缺嘢退舊底 ─────────────────────────────────
def _engine_fixtures():
    import importlib.util
    spec = importlib.util.spec_from_file_location("_new_base_engine_fixtures", Path(__file__).with_name("test_engine.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _game_m3(monkeypatch):
    from nba_engine import legs as leg_module
    _m2_game = _engine_fixtures()._m2_game
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", "m3")
    monkeypatch.setattr(leg_module, "minutes_ratio_m2", lambda *a: 0.9)
    monkeypatch.setattr(leg_module, "minutes_ratio_m3", lambda *a: 1.1)
    odds, package = _m2_game("Out")
    package["minutes_context"]["m3_history"] = {"AAA": {}, "BBB": {}}
    package["new_base"] = {"status": "available", "features": {
        team: {str(p["player_id"]): {"z_a": 1.0} for p in rows}
        for team, rows in package["players"].items()}, "missing": {}}
    return odds, package


class _FakeModel:
    columns, model_id = ["z_a"], "EXP-20261224-47:abcdef123456"

    def distributions(self, rows):
        pmf = np.full(41, 1 / 41)
        return [{s: pmf for s in new_base.STATS} for _ in rows]


def test_switch_on_swaps_only_the_base_and_keeps_old_columns(monkeypatch):
    monkeypatch.setattr(new_base, "load_model", lambda: _FakeModel())
    odds, package = _game_m3(monkeypatch)
    monkeypatch.setenv(new_base.ENV, "0")
    off, _ = build_legs(odds, package)
    monkeypatch.setenv(new_base.ENV, "1")
    package["new_base"]["missing"]["AAA"] = {"unpriced": "below_15_minutes"}
    on, _ = build_legs(odds, package)
    assert len(off) == len(on) > 0
    for a, b in zip(off, on):
        assert (a.p_s4, a.p_ms4) == (b.p_s4, b.p_ms4)
        assert a.p_new_base is None and a.p_official == a.p_final
        assert (b.official_source, b.official_reason, b.live_formula) == ("new_base", None, "m3")
        assert b.p_official == model.ms2_prob(b.stat, b.price, b.p_new_base)
        assert b.p_final == a.p_final and b.probability_model_id == a.probability_model_id


@pytest.mark.parametrize("reason", ["missing", "absent", "contradictory"])
def test_missing_player_falls_back_for_entire_game(monkeypatch, reason):
    monkeypatch.setattr(new_base, "load_model", lambda: _FakeModel())
    monkeypatch.setenv(new_base.ENV, "1")
    odds, package = _game_m3(monkeypatch)
    block = package["new_base"]
    if reason == "missing":
        block["missing"] = {"AAA": {"AAA0": "history_lt5"}}
    elif reason == "absent":
        del block["features"]["AAA"]["AAA0"]
    else:
        block["features"]["BBB"]["AAA0"] = {"z_a": 2.0}
    legs, _ = build_legs(odds, package)
    assert legs and all(leg.p_new_base is None and leg.p_official == leg.p_final
                        and leg.official_source == "legacy" for leg in legs)
    assert all(leg.official_reason for leg in legs)


def test_switch_on_with_unreadable_model_falls_back_to_old(monkeypatch, tmp_path):
    unset = tmp_path / "m.json"
    unset.write_text(json.dumps({"trees": {"file": "x.npz", "sha256": None}}))
    monkeypatch.setattr(new_base, "MANIFEST", unset)
    monkeypatch.setenv(new_base.ENV, "1")
    odds, package = _game_m3(monkeypatch)
    legs, _ = build_legs(odds, package)
    assert legs and all(l.official_source == "legacy" and l.p_new_base is None and l.p_final == l.p_ms4 for l in legs)
    assert {l.official_reason for l in legs if l.player_id == "AAA0"} == {"model_unavailable:manifest_unset"}
    package.pop("new_base")                                       # 試上線前封存嘅舊 package
    old, _ = build_legs(odds, package)
    assert old and {l.official_reason for l in old} == {"no_package_features"}
    assert all(l.p_final == l.p_ms4 for l in old)


@pytest.mark.parametrize("mode", ["m2", "v2"])
def test_base_source_reports_actual_fallback_formula(monkeypatch, mode):
    monkeypatch.setattr(new_base, "load_model", lambda: _FakeModel())
    odds, package = _game_m3(monkeypatch)
    monkeypatch.setenv(new_base.ENV, "1")
    monkeypatch.setenv("WC_NBA_MINUTES_MODEL", mode)
    legs, _ = build_legs(odds, package)
    assert legs and all(l.live_formula == mode and l.official_source == "legacy"
                        and l.official_reason == f"not_m3:{mode}" and l.p_official == l.p_final for l in legs)


def test_export_rejects_nonfinite_comparison():
    exporter = runpy.run_path(str(ROOT / "docs/experiments/patches/nba_new_base_live_20261228/export_trees.py"))
    check = exporter["max_finite_difference"]
    assert check(np.array([0.5]), np.array([0.5])) == 0
    for bad in (np.nan, np.inf, -np.inf):
        with pytest.raises(ValueError):
            check(np.array([bad]), np.array([0.5]))


def test_two_way_sidecar_records_both_probabilities(monkeypatch):
    monkeypatch.setattr(new_base, 'load_model', lambda: _FakeModel())
    monkeypatch.setenv(new_base.ENV, '1')
    odds, package = _game_m3(monkeypatch)
    legs, _ = build_legs(odds, package)
    leg = next(l for l in legs if l.player_id == 'AAA0' and l.stat == 'REB')
    odds['player_props_two_way'] = {'rebounds': {leg.player: {str(leg.line - .5): {'over': 1.9, 'under': 1.9}}}}
    rows = report.sidecar('', odds, package, legs, [], None, {})['two_way_legs']
    assert rows
    for row in rows:
        leg = next(l for l in legs if l.player == row['player'] and l.team == row['team'] and report.MARKET[l.stat] == row['market'] and l.line == math.ceil(row['line']))
        assert 'p_ms4' not in row
        for name in ('p_new_base', 'p_official'):
            value = getattr(leg, name)
            expected = None if value is None else round(value if row['side'] == 'over' else 1 - value, 4)
            assert row[name] == expected
        assert row['official_source'] == leg.official_source == 'new_base'


def test_missing_final_game_is_reported_and_recovery_retries(monkeypatch):
    import nba_espn_league as league
    day = date(2026, 10, 1)
    monkeypatch.setattr(league, '_scoreboard_events', lambda d, get=None: [
        {'season_type': league.REGULAR_SEASON, 'final': True, 'id': '1'},
        {'season_type': league.REGULAR_SEASON, 'final': True, 'id': '2'}])
    monkeypatch.setattr(league, '_game', lambda event, d, get=None: None if event == '2' else {'date': d.isoformat()})
    missing = []
    assert len(league.season_games('2026-27', '10/01/2026', missing_games=missing)) == 1
    assert missing == ['2']
    monkeypatch.setattr(league, '_game', lambda event, d, get=None: {'date': d.isoformat()})
    missing = []
    assert len(league.season_games('2026-27', '10/01/2026', missing_games=missing)) == 2
    assert not missing


def test_parity_rejects_missing_history_and_fewer_than_five_paired_days():
    parity = runpy.run_path(str(ROOT / 'docs/experiments/patches/nba_new_base_live_20261228/parity.py'))
    check_history, check_days = parity['require_complete_history'], parity['require_paired_days']
    check_history({'games_without_meta': 0, 'games_missing_box': 0})
    for source in ({'games_without_meta': 1}, {'games_without_meta': 0, 'games_missing_box': 1}):
        with pytest.raises(SystemExit):
            check_history(source)
    info = [(f'2026-11-{d:02}', 1, []) for d in range(4, 9)]
    index = {(d, pid): i for i, (d, pid, _) in enumerate(info)}
    check_days(info, index, 'pregame')
    del index[(info[-1][0], 1)]
    with pytest.raises(SystemExit):
        check_days(info, index, 'pregame')


def test_new_base_does_not_change_legacy_probability_or_identity(monkeypatch):
    monkeypatch.setattr(new_base, 'load_model', lambda: _FakeModel())
    odds, package = _game_m3(monkeypatch)
    monkeypatch.setenv(new_base.ENV, '0')
    off, _ = build_legs(odds, package)
    monkeypatch.setenv(new_base.ENV, '1')
    on, _ = build_legs(odds, package)
    assert any(x.p_official != x.p_final for x in on)
    assert [(x.p_final, x.probability_model_id) for x in off] == [(x.p_final, x.probability_model_id) for x in on]


def test_malformed_new_base_block_falls_back_without_loading_model(monkeypatch):
    monkeypatch.setattr(new_base, 'load_model', lambda: pytest.fail('invalid block must not load model'))
    for block in ({'status': 'available', 'missing': ['bad']},
                  {'status': 'available', 'features': ['bad']}):
        probs, reasons, reason, identity = new_base.game_probabilities({'new_base': block})
        assert not probs and not reasons and reason == 'invalid_features' and identity is None


def test_switch_off_does_not_load_or_write_new_base(monkeypatch):
    monkeypatch.setenv(new_base.ENV, '0')
    monkeypatch.setattr(new_base, 'game_probabilities', lambda *_: pytest.fail('switch off must not score'))
    odds, package = _game_m3(monkeypatch)
    legs, _ = build_legs(odds, package)
    side = report.sidecar('', odds, package, legs, [], None, {})
    assert "featured_official" not in side
    for row in side["legs"] + side["two_way_legs"] + [leg.to_dict() for leg in legs]:
        assert not ({"p_new_base", "p_official", "_p_official", "official_source", "official_reason"} & row.keys())


def test_formal_featured_uses_new_probability_and_legacy_slots_keep_their_input(monkeypatch):
    from nba_engine import run
    monkeypatch.setattr(new_base, "load_model", lambda: _FakeModel())
    odds, package = _game_m3(monkeypatch)
    monkeypatch.setenv(new_base.ENV, "0")
    package["meta"]["date"] = "2026-12-27"
    odds["event_start_time"] = "2026-12-27T03:00:00Z"
    leg = next(l for l in build_legs(odds, package)[0] if l.player_id == "AAA0" and l.stat == "REB")
    odds["player_props_two_way"] = {"rebounds": {leg.player: {str(leg.line - .5): {"over": 1.45, "under": 2.80}}}}

    def generate():
        legs, combo, q, diag = run.analyse(odds, package, paused="fixture", quote=lambda *_: None)
        text = report.render(odds, package, legs, combo, q, diag)
        return text, report.sidecar(text, odds, package, legs, combo, q, diag)

    _, off = generate()
    assert off["featured"] == [] and "featured_official" not in off
    monkeypatch.setenv(new_base.ENV, "1")
    text, on = generate()
    assert on["featured"] == []
    official, = on["featured_official"]["featured"]
    assert official["player"] == leg.player and official["rule"] == "nba-featured-ou-v3"
    assert official["official_source"] == "new_base" and official["p_model"] == .7192
    assert official["ev"] == .0429 and "模型 EV +4.3%" in text
    assert "試上線・forward 監察中" in text
    assert generate() == (text, on)
    fields = {"p_new_base", "p_official", "official_source", "official_reason"}
    for key in ("legs", "two_way_legs"):
        on[key] = [{k: v for k, v in row.items() if k not in fields} for row in on[key]]
    assert "new_base_estimates" not in off and on.pop("new_base_estimates")
    for key in ("featured_official", "report_sha256"):
        on.pop(key)
        off.pop(key, None)
    assert on == off


def test_parity_candidates_independent_of_target_day_minutes(synthetic):
    parity = runpy.run_path(str(ROOT / "docs/experiments/patches/nba_new_base_live_20261228/parity.py"))
    day = "2026-11-12"
    schedule = [{"season_type": 2, "home_id": 1, "home_abbreviation": TEAMS[1],
                 "away_id": 2, "away_abbreviation": TEAMS[2]}]

    def pregame(rows):
        prior = F.normalize([F.from_hoopr(r) for r in synthetic[2026]], 2026, min_team_games=40)
        current = F.normalize([F.from_hoopr(r) for r in rows if r["game_date"] < day],
                              2027, team_ids=TEAMS)
        select = lambda _, h: parity["candidates"](schedule, h, F.canonical_team_abbr)  # noqa: E731
        return next(F.walk(prior + current, 2027, {}, [day], select))[1]

    original = pregame(synthetic[2027])
    altered = pregame([dict(r, minutes=0, starter=False, athlete_id=999999) if r["game_date"] >= day else r
                       for r in synthetic[2027]])
    assert original == altered and any(value[0] for value in original.values())
    assert 999999 not in original


def test_parity_readers_filter_out_unapproved_days_and_keep_selected_rows(tmp_path):
    pd = pytest.importorskip("pandas")
    pytest.importorskip("pyarrow")
    from datetime import date
    runpy.run_path(str(ROOT / "docs/experiments/patches/nba_new_base_live_20261228/parity.py"))
    from dev_inputs import feature_rows, parquet_dates, prediction_rows

    days = ["2026-10-28", "2026-10-29", "2026-11-01", "2026-11-02", "2026-11-03", "2026-11-04", "2026-11-30", "2026-12-01"]
    csv_path, npz_path, pq_path = (tmp_path / name for name in ("features.csv", "pred.npz", "games.parquet"))
    csv_path.write_text("date,player_id,z_x\n" + "".join(f"{d},1,{i}\n" for i, d in enumerate(days)))
    np.savez_compressed(npz_path, date=np.array(days), player_id=np.ones(len(days), dtype=int), PTS=np.arange(len(days) * 2).reshape(-1, 2))
    pd.DataFrame({"game_date": list(map(date.fromisoformat, days)), "MIN": list(range(len(days)))}).to_parquet(pq_path)
    assert [row["z_x"] for row in feature_rows(csv_path)[1]] == ["0", "5", "6"]
    assert parquet_dates(pq_path, "game_date", days=days)["MIN"].tolist() == [0, 5, 6]
    assert parquet_dates(pq_path, "game_date", before="2026-11-04")["MIN"].tolist() == [0, 1, 2, 3, 4]
    got = prediction_rows(npz_path, ("PTS",), set(days))
    assert got["date"].tolist() == [days[i] for i in (0, 5, 6)]
    assert got["PTS"].tolist() == [[0, 1], [10, 11], [12, 13]]


def test_nonfinite_model_output_preserves_a_complete_legacy_report(monkeypatch):
    class CorruptModel(_FakeModel):
        def distributions(self, rows):
            return [{stat: np.full(41, np.nan) for stat in new_base.STATS} for _ in rows]

    monkeypatch.setenv(new_base.ENV, "1")
    monkeypatch.setattr(new_base, "load_model", CorruptModel)
    odds, package = _game_m3(monkeypatch)
    legs, _ = build_legs(odds, package)
    assert legs and all(leg.p_official == leg.p_final and leg.official_reason == "invalid_distributions" for leg in legs)
    json.dumps(report.sidecar("", odds, package, legs, [], None, {}), allow_nan=False)


@pytest.mark.parametrize("absent", ["spread", "minutes_context", "season_log"])
def test_only_original_m3_legs_can_use_new_base(monkeypatch, absent):
    import nba_minutes
    from nba_engine import legs as engine
    odds, package = _game_m3(monkeypatch)
    for name in ("minutes_ratio_m2", "minutes_ratio_m3"):
        monkeypatch.setattr(engine, name, getattr(nba_minutes, name))
    if absent == "spread":
        odds.pop("game_lines")
    elif absent == "minutes_context":
        del package["minutes_context"]["teams"]["AAA"]["AAA0"]
    else:
        player = package["players"]["AAA"][0]
        player["gamelog"] = {**player["gamelog"], "season_log": None}
    monkeypatch.setattr(new_base, "load_model", _FakeModel)
    monkeypatch.setenv(new_base.ENV, "1")
    legs, _ = build_legs(odds, package)
    assert any(leg.live_formula != "m3" for leg in legs)
    if absent == "season_log":
        assert any(leg.live_formula == "c" for leg in legs)
    if absent != "spread":
        assert any(leg.live_formula == "m3" for leg in legs)
    for leg in legs:
        if leg.live_formula == "m3":
            assert leg.official_source == "new_base"
            assert leg.p_official == model.ms2_prob(leg.stat, leg.price, leg.p_new_base)
        else:
            assert leg.official_source == "legacy"
            assert leg.p_official == leg.p_final
            assert leg.official_reason == f"not_m3:{leg.live_formula}"
    assert build_legs(odds, package)[0] == legs


@pytest.mark.parametrize("case", ["on", "off", "missing", "conflict", "broken"])
def test_player_estimates_from_the_single_scored_distribution(monkeypatch, case):
    from nba_engine import run
    from unittest.mock import Mock

    class Fixture(_FakeModel):
        def distributions(self, rows):
            # Each stat has mass .25 at zero and .75 at 4, 8, 12 or 16.
            pmfs = {}
            for n, stat in enumerate(new_base.STATS, 1):
                pmfs[stat] = np.zeros(41)
                pmfs[stat][[0, 4 * n]] = [.25, .75]
            return [pmfs for _ in rows]

    odds, package = _game_m3(monkeypatch)
    fake = Fixture()
    load = Mock(return_value=fake)
    monkeypatch.setattr(fake, "distributions", Mock(wraps=fake.distributions))
    monkeypatch.setattr(new_base, "load_model", load)
    monkeypatch.setenv(new_base.ENV, "0" if case == "off" else "1")
    if case == "missing":
        del package["new_base"]["features"]["AAA"]["AAA0"]
    if case == "conflict":
        package["new_base"]["features"]["BBB"]["AAA0"] = {"z_a": 1.}
    if case == "broken":
        load.side_effect = new_base.ModelUnavailable("sha_mismatch")

    legs, combo, quote, diagnostics = run.analyse(odds, package, quote=lambda *_: None)
    text = report.render(odds, package, legs, combo, quote, diagnostics)
    payload = report.sidecar(text, odds, package, legs, combo, quote, diagnostics)
    if case == "on":
        assert set(payload["new_base_estimates"]) == {leg.player_id for leg in legs}
        for leg in legs:
            assert payload["new_base_estimates"][leg.player_id] == {
                "player": leg.roster_name, "team": leg.team, "model_id": fake.model_id,
                "pts": 3., "reb": 6., "ast": 9., "fg3m": 12.}
        fake.distributions.assert_called_once()
    else:
        assert "new_base_estimates" not in payload
        assert all(leg.p_official == leg.p_final for leg in legs)
        fake.distributions.assert_not_called()
    assert load.call_count == int(case != "off")
    assert "new_base_estimates" not in payload["selection_diagnostics"]
    assert not any("new_base_estimates" in row for row in payload["legs"])


def test_report_header_identifies_featured_probability_without_relabelling_sgm(monkeypatch):
    from nba_engine import featured
    odds, package = _game_m3(monkeypatch)
    diagnostics = {'featured_official': {'featured': [], 'featured_backfill': [],
                   'label': featured.NEW_BASE_LABEL, 'tooltip': featured.NEW_BASE_TOOLTIP}}
    text = report.render(odds, package, [], [], None, diagnostics)
    assert '市場＋新模型' not in text and '市場＋S2' not in text
    monkeypatch.setenv(new_base.ENV, '1')
    monkeypatch.setattr(new_base, 'load_model', lambda: _FakeModel())
    legs, _ = build_legs(odds, package)
    assert '市場＋新模型' in report.render(odds, package, legs, [], None, diagnostics)
    legacy = report.render(odds, package, [], [], None, {})
    assert '市場＋新模型' not in legacy and all(name in legacy for name in ('MS4', 'MS3', 'MS2'))


def test_report_discloses_game_fallback_even_without_a_pick(monkeypatch):
    from nba_engine import run
    odds, package = _game_m3(monkeypatch)
    monkeypatch.setenv(new_base.ENV, '1')
    package['meta']['date'] = '2026-12-29'
    package['new_base'] = {'status': 'history_incomplete'}
    legs, combo, q, diag = run.analyse(odds, package, paused='fixture', quote=lambda *_: None)
    text = report.render(odds, package, legs, combo, q, diag)
    assert '試上線・forward 監察中' not in text
    assert '退回舊底' in text and '歷史數據未齊' in text
