"""機器學習勝率試上線（EXP-20261227-02 A）：凍結模型讀法、純 Python 計分、退返舊公式、兩個勝率都入帳、撤回監察。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import sqlite3
import sys
from datetime import date
from pathlib import Path

import pytest

from tennis_wc.model import match, ml_alone

ROOT = Path(__file__).resolve().parents[2]
COLS = ['m_round', 'z_round_edge', 'z_rating_n', 'z_form_n90', 'm_form', 'z_form_edge', 'z_form_win10', 'z_form_opponent', 'm_rating',
        'z_rating_overall', 'z_rating_surface', 'z_rating_rank_gap', 'z_rating_has_rank', 'm_level', 'z_level_edge', 'z_level_n',
        'z_level_surface_n', 'm_rank', 'z_rank_edge', 'z_rank_top_n', 'z_serve_edge', 'z_serve_first', 'z_serve_second', 'z_serve_return',
        'z_serve_ace', 'x_hv', 'x_awt', 'x_dist']                      # 同 EXP-20261227-02 第 3 節 28 欄、Colab alone_inputs() 次序
FILLED = ['m_round', 'z_round_edge', 'm_form', 'z_form_edge', 'm_rating', 'z_rating_overall', 'z_rating_surface', 'm_level', 'z_level_edge',
          'm_rank', 'z_rank_edge', 'z_serve_edge']


def _split(feature, threshold, left, right, missing="None", default_left=True):
    return {"split_feature": COLS.index(feature), "threshold": threshold, "decision_type": "<=", "missing_type": missing,
            "default_left": default_left, "left_child": {"leaf_value": left}, "right_child": {"leaf_value": right}}


MODEL = {"experiment": "EXP-20261227-02", "arm": "A", "columns": COLS, "diff": {c: not c.startswith("x_") for c in COLS}, "filled": FILLED,
         "rounds": 3, "tours": ["ATP", "WTA"], "tiers": ["ATP_250", "CHALLENGER", "UNKNOWN"],
         "trees": [_split("z_rating_overall", .1, -.3, .5),
                   _split("z_serve_first", 0., .2, -.1, missing="NaN", default_left=False),
                   _split("x_awt", .5, .05, -.05)]}


def _row(**kw):
    row = {"date": "2026-12-28", "tour": "ATP", "tier": "ATP_250", "surface": "hard", "z_rating_overall": .5, "z_rating_surface": None,
           "z_serve_first": None}
    from tennis_wc.model.features.ml_inputs import EDGE_COLUMNS
    row = {**{k: None for k in EDGE_COLUMNS if k != "z_rating_model"}, **row}
    row["z_rating_surface"] = .5
    row.update(kw)
    return row


@pytest.fixture
def frozen(tmp_path, monkeypatch):
    """寫一份凍結模型＋manifest，開返開關。"""
    blob = json.dumps(MODEL).encode()
    (tmp_path / "m.json").write_bytes(blob)
    man = {"experiment": "EXP-20261227-02", "file": "m.json", "sha256": hashlib.sha256(blob).hexdigest(), "rounds": 3, "columns": COLS,
           "colab_result_sha256": "a" * 64, "checks": {"walk_forward": {"ok": True, "max_day_sum_gap": 0., "colab_result_sha256": "a" * 64,
                                                                          "predictions_sha256": "b" * 64}},
           "parity": {"ok": True, "rows": 300, "colab_result_sha256": "a" * 64, "model_sha256": hashlib.sha256(blob).hexdigest()},
           "frozen_age": {"ok": True, "hi": -.001, "colab_result_sha256": "a" * 64},
           "vs_production": {"delta": -.01, "lo": -.012, "hi": -.008, "colab_result_sha256": "a" * 64,
                             "walk_forward_sha256": "b" * 64, "shrink_12pct": {"hi": -.001}}}
    monkeypatch.setattr(ml_alone, "MANIFEST", tmp_path / "manifest.json")
    monkeypatch.setenv(ml_alone.MODEL_ENV, str(tmp_path / "m.json"))
    monkeypatch.setenv(ml_alone.SWITCH, "1")
    ml_alone._CACHE.clear()

    def write(**changes):
        (tmp_path / "manifest.json").write_text(json.dumps({**man, **changes}))
        ml_alone._CACHE.clear()
    write()
    return write


def test_score_is_antisymmetric_and_matches_hand_calculation(frozen):
    model, why = ml_alone.load()
    assert why is None
    x = ml_alone.features(_row(), model)
    assert ml_alone.score(x, model) == pytest.approx(.4)                 # 樹一 (0.5 − (−0.3))/2；樹二缺值兩邊同向；樹三賽事條件唔反號
    flipped = _row(z_rating_overall=-.5)
    assert ml_alone.score(ml_alone.features(flipped, model), model) == pytest.approx(-.4)
    assert ml_alone.score(ml_alone.features(_row(tour="WTA"), model), model) == pytest.approx(.4)   # 賽事條件兩邊抵銷


def test_cached_model_rechecks_manifest_structure(frozen):
    assert ml_alone.load()[0] is not None
    path = ml_alone.MANIFEST
    man = json.loads(path.read_text())
    for key, bad in (("rounds", 4), ("columns", COLS[:-1])):
        changed = {**man, key: bad}
        path.write_text(json.dumps(changed))
        assert ml_alone.load()[0] is None
        path.write_text(json.dumps(man))
        assert ml_alone.load()[0] is not None


def test_cached_model_requires_matching_walk_forward_predictions_and_finite_frozen_age(frozen):
    assert ml_alone.active()
    path = ml_alone.MANIFEST
    good = json.loads(path.read_text())
    comparison = good['vs_production']
    for bad in (None, 'c' * 64):
        path.write_text(json.dumps({**good, 'vs_production': {**comparison, 'walk_forward_sha256': bad}}))
        assert not ml_alone.active()
    age = good['frozen_age']
    for change in ({'hi': 0}, {'hi': -math.inf}, {'ok': 1}):
        path.write_text(json.dumps({**good, 'frozen_age': {**age, **change}}))
        assert not ml_alone.active()
    path.write_text(json.dumps(good))
    assert ml_alone.active()


def test_features_follow_alone_inputs_rules(frozen):
    model, _ = ml_alone.load()
    x = dict(zip(COLS, ml_alone.features(_row(z_round_edge=.1, z_rating_surface=.7, tier="CHALLENGER", tour="WTA", surface=""), model)))
    assert (x["m_round"], x["z_round_edge"]) == (.1, .1)                 # m_ 欄 = 對應 z_*_edge 補 0
    assert x["m_rating"] == pytest.approx(.2) and x["m_form"] == 0. and x["z_form_edge"] == 0.
    assert math.isnan(x["z_serve_first"]) and math.isnan(x["z_rating_rank_gap"])     # 原始資料缺就留空，唔填假值
    assert (x["x_hv"], x["x_awt"], x["x_dist"]) == (1., 1., 0.)
    assert dict(zip(COLS, ml_alone.features(_row(z_rating_surface=None), model)))["m_rating"] == 0.


@pytest.mark.parametrize("change,reason", [
    (dict(sha256=None), "未有凍結模型"),
    (dict(vs_production=None), "未證明好過正式勝率"),
    (dict(vs_production={"hi": .0001}), "未證明好過正式勝率"),
    (dict(sha256="0" * 64), "指紋唔一致"),
    (dict(rounds=4), "格式唔啱"),
])
def test_model_refused_means_formula(frozen, change, reason):
    frozen(**change)
    info = ml_alone.apply(_row())
    assert not info["used"] and reason in info["reason"]


def test_missing_inputs_and_out_of_range_fall_back(frozen):
    assert "缺輸入" in ml_alone.apply(None)["reason"]
    missing = ml_alone.apply({"missing": "冇開波前 v2 評分", "surface_source": "historical_fixture_surfaces"})
    assert not missing['used'] and "冇開波前 v2 評分" in missing["reason"]
    assert missing['surface_source'] == 'historical_fixture_surfaces'
    assert "唔喺訓練範圍" in ml_alone.apply(_row(tier="ITF"))["reason"]
    assert ml_alone.apply(_row())["used"]
    assert ml_alone.apply(_row(tour="WTA", date="2026-05-18"))["used"]
    stale = ml_alone.apply(_row(tour="WTA", date="2026-05-19"))
    assert not stale["used"] and "女子賽往績" in stale["reason"]


def _snapshot(inputs):
    point = lambda v: {"value": v, "provenance": {"source_provider": "test", "warnings": []}}  # noqa: E731
    player = lambda o: {"name": "x", "overall_elo": point(o), "surface_elo": point(o)}      # noqa: E731
    return {"match_context": {"surface": {"value": "hard"}}, "market": {}, "player_a": player(1650.0), "player_b": player(1600.0),
            "shadow_backbone": {"surface": "hard", "player_a": {"overall": 1700.0, "surface": 1700.0},
                                "player_b": {"overall": 1600.0, "surface": 1600.0}},
            "ml_alone_inputs": inputs}


def test_official_probability_switches_and_formula_is_kept(frozen):
    snap = _snapshot(_row())
    out = match.predict_match_probability(snap)
    assert out["ml_alone"]["used"] and out["player_a_probability"] == pytest.approx(1 / (1 + math.exp(-.4)))
    assert out["player_b_probability"] == pytest.approx(1 - out["player_a_probability"])
    frozen_switch_off = match.predict_match_probability(_snapshot(None))
    assert out["ml_alone"]["formula_probability"] == frozen_switch_off["player_a_probability"]   # 舊公式照計照記
    assert not frozen_switch_off["ml_alone"]["used"]


def test_switch_off_is_exactly_old_output(frozen, monkeypatch):
    monkeypatch.setenv(ml_alone.SWITCH, "0")
    off = match.predict_match_probability(_snapshot(_row()))
    on_missing = match.predict_match_probability(_snapshot(None))
    assert "ml_alone" not in off
    assert off["player_a_probability"] == on_missing["player_a_probability"]


def test_one_bad_match_never_raises(monkeypatch):
    from tennis_wc.model.features import feature_builder, ml_inputs
    monkeypatch.setenv(ml_alone.SWITCH, "1")
    monkeypatch.setattr(ml_alone, "active", ml_alone.enabled)
    monkeypatch.setattr(feature_builder, "get_connection", lambda: sqlite3.connect(":memory:"))
    monkeypatch.setattr(ml_inputs, "table_row", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("壞")))
    got = feature_builder._ml_alone_inputs({"player_a_id": 1, "player_b_id": 2, "tour": "ATP"}, {"surface": {"value": "hard"}}, date(2026, 12, 28))
    assert got == {"missing": "RuntimeError: 壞"}
    monkeypatch.setattr(ml_inputs, "table_row", lambda *a, **kw: None)
    assert feature_builder._ml_alone_inputs({"player_a_id": 1, "player_b_id": 2}, {"surface": {"value": "hard"}}, date(2026, 12, 28)) == {
        "missing": "冇開波前 v2 評分", "surface_source": "match_context"}
    monkeypatch.setenv(ml_alone.SWITCH, "0")
    assert feature_builder._ml_alone_inputs({}, {}, date(2026, 12, 28)) is None


def test_table_row_rounds_like_training_csv(monkeypatch):
    from tennis_wc.model.features import ml_inputs
    monkeypatch.setattr(ml_inputs, "v2_probabilities", lambda *a: (.6, 1.))
    values = [.123456789] * len(ml_inputs.EDGE_COLUMNS)
    monkeypatch.setattr(ml_inputs, "edge_values", lambda *a, **kw: list(values))
    row = ml_inputs.table_row(None, 1, 2, "2026-12-28", "Hard", None, "R32", None, "wta")
    assert (row["tour"], row["tier"], row["surface"]) == ("WTA", "UNKNOWN", "hard")
    assert row["z_serve_first"] == float("%.7g" % .123456789) and "z_rating_model" not in row
    assert row["z_rating_surface"] == float("%.7g" % math.log(.6 / .4)) and row["z_rating_overall"] == float("%.7g" % math.log(.9999 / .0001))
    monkeypatch.setattr(ml_inputs, "v2_probabilities", lambda *a: None)
    assert ml_inputs.table_row(None, 1, 2, "2026-12-28", None, None, None, None, "ATP") is None


def test_daily_reuses_payload_only_when_it_matches_training(frozen, tmp_path, monkeypatch):
    from conftest import configure_test_db
    from tennis_wc.model.elo_history import ensure_schema
    from tennis_wc.model.features import common, feature_builder as fb, ml_inputs
    from tennis_wc.model.match_pricing import price_match_snapshot
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    configure_test_db(tmp_path, monkeypatch)
    init_db()
    clock = "2026-12-28T11:00:00Z"
    monkeypatch.setattr(fb, "utc_now", lambda: clock)
    monkeypatch.setattr(common, "utc_now", lambda: clock)
    with get_connection() as conn:
        ensure_schema(conn)
        conn.executescript("""
            INSERT INTO players (id,name,tour,source_provider,created_at,updated_at,overall_elo)
            VALUES (1,'A','ATP','test','2025','2025',1650), (2,'B','ATP','test','2025','2025',1550);
            INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at)
            VALUES (1,'Test','ATP','sportsbet','x','2025','2025');
            INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at)
            VALUES (1,'ATP','CHALLENGER','Hard','mock',0,'2025','2025');
            INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at,start_time_utc)
            VALUES (1,'1','ATP','2026-12-28',1,1,2,'R32','sportsbet','2025','2025','2026-12-28T12:00:00Z');
            INSERT INTO player_elo_history_v2 (player_id,as_of_date,surface,rating)
            VALUES (1,'2026-12-27','',1700), (2,'2026-12-27','',1550);
            """)
    builds = []
    original = fb._build_player_payload

    def track(*args, **kwargs):
        builds.append(args[3].get("start_time_utc", {}).get("value"))
        return original(*args, **kwargs)

    with get_connection() as conn:
        training = ml_inputs.table_row(conn, 1, 2, '2026-12-28', 'hard', 'CHALLENGER', 'R32', 'BO3', 'ATP')
    monkeypatch.setattr(fb, '_build_player_payload', track)
    monkeypatch.setenv(ml_alone.SWITCH, '0')
    off, _ = fb.assemble_match_feature_snapshot(1)
    formula_probability = price_match_snapshot(off)['model']['player_a_probability']
    assert off['ml_alone_inputs'] is None and len(builds) == 2
    builds.clear()
    monkeypatch.setenv(ml_alone.SWITCH, '1')
    on, _ = fb.assemble_match_feature_snapshot(1)
    assert len(builds) == 2
    assert on == {**off, 'ml_alone_inputs': {**training, 'surface_source': 'match_context'}}
    info = price_match_snapshot(on)['model']['ml_alone']
    assert info['used'] and info['surface_source'] == 'match_context'
    assert info['formula_probability'] == formula_probability

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO player_match_history (provider_match_id,player_id,opponent_id,tour,match_date,surface,tournament_external_id,
                tournament_level,round,format,won,source_provider,raw_response_id,created_at)
            VALUES ('previous-match',1,2,'ATP','2026-12-27','hard','x','CHALLENGER','R32','BO3',1,'jeff_sackmann',0,'2026-12-28T06:00:00Z')
        """)
    builds.clear()
    different, _ = fb.assemble_match_feature_snapshot(1)
    assert builds == ['2026-12-28T12:00:00Z'] * 2 + [None, None]
    assert different['player_a']['fatigue']['rest_days']['value'] == 1
    assert different['ml_alone_inputs'] == {**training, 'surface_source': 'match_context'}

    from tennis_wc.model.features import cross_week_fatigue as fatigue
    from tennis_wc.store.predictions import store_prediction
    monkeypatch.setenv(ml_alone.FATIGUE_SWITCH, '1')
    collected, _ = fb.assemble_match_feature_snapshot(1)
    pricing = price_match_snapshot(collected)
    assert pricing == price_match_snapshot(different)
    assert collected['ml_alone_inputs'] == {
        **different['ml_alone_inputs'], 'fatigue_as_of': clock,
        **dict(zip(fatigue.COLUMNS, (None, 0., 0., 0.)))}
    pred_id = store_prediction(1, collected['feature_set_version'], pricing, feature_snapshot=collected)
    with get_connection() as conn:
        sealed = conn.execute('SELECT pricing_json FROM predictions WHERE id=?', (pred_id,)).fetchone()
    assert json.loads(sealed[0])['feature_snapshot']['ml_alone_inputs'] == collected['ml_alone_inputs']
    monkeypatch.setenv(ml_alone.FATIGUE_SWITCH, '0')
    restored, _ = fb.assemble_match_feature_snapshot(1)
    assert restored == different and price_match_snapshot(restored) == pricing


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_training_builder_imports_the_same_code():
    """訓練表 builder（tennis_official.py／build.py）同每日賽前用同一份 ml_inputs，唔係兩套。"""
    from tennis_wc.model.features import ml_inputs
    patches = ROOT / "docs/experiments/patches"
    official = _load(patches / "dimension_pair_20261224/tennis_official.py", "ml_test_tennis_official")
    assert official.raw_facts is ml_inputs.raw_facts and official.official is ml_inputs.official
    assert tuple(official.COLUMNS[6:]) == ml_inputs.EDGE_COLUMNS
    assert tuple(sys.modules["tennis_replay"].COMPONENTS) == ml_inputs.COMPONENTS
    build = (patches / "dim_confirm_20261226/build.py").read_text(encoding="utf-8")
    assert "from tennis_wc.model.features.ml_inputs import v2_probabilities" in build and "start_of_day_rating(c" not in build


# ---------- 入帳同撤回監察 ----------

@pytest.fixture
def db(tmp_path, monkeypatch):
    from conftest import configure_test_db
    from tennis_wc.store.migrations import init_db
    configure_test_db(tmp_path, monkeypatch)
    monkeypatch.setattr(match, "ELO_VERSION", "v2")
    init_db()
    return monkeypatch


def _store(monkeypatch, mid, inputs, day="2026-12-28"):
    import test_elo_forward_milestone as E
    monkeypatch.setattr(E, "_snapshot", lambda: _snapshot(inputs))
    E._match(monkeypatch, mid, day=day, at=f"{day}T01:00:00+00:00", start=f"{day}T10:00:00+00:00", result_at=f"{day}T13:00:00+00:00")


def test_ledger_keeps_both_probabilities_and_monitors_stay_separate(db, frozen):
    from tennis_wc.select import elo_forward, ml_forward
    from tennis_wc.store.db import get_connection
    _store(db, 1, _row())                     # A 用咗
    _store(db, 2, None)                       # 缺輸入：退返舊公式，唔入 A 監察
    with get_connection() as conn:
        rows = [json.loads(r[0])["pricing"]["model"] for r in conn.execute("SELECT pricing_json FROM predictions ORDER BY match_id")]
        ml = ml_forward.comparison(conn)
        v2 = elo_forward.comparison(conn, "2026-12-28")
    assert rows[0]["ml_alone"]["used"] and "formula_probability" in rows[0]["ml_alone"] and not rows[1]["ml_alone"]["used"]
    a, formula, v1 = rows[0]["player_a_probability"], rows[0]["ml_alone"]["formula_probability"], rows[0]["rollback"]["player_a_probability"]
    assert ml["n"] == 1 and ml["rollback"]["delta"] == pytest.approx(-math.log(a) + math.log(formula))
    assert v2["n"] == 2                       # v2 監察照舊比 v2 公式 vs v1，唔受 A 影響
    expected = (-math.log(formula) + math.log(v1) - math.log(rows[1]["player_a_probability"]) + math.log(rows[1]["rollback"]["player_a_probability"])) / 2
    assert v2["rollback"]["delta"] == pytest.approx(expected)


def test_ml_milestone_freezes_once_and_retries_notification(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from tennis_wc.publish import telegram
    from tennis_wc.select import ml_forward
    from tennis_wc.store import db as store_db
    monkeypatch.setenv(ml_alone.SWITCH, "1")
    monkeypatch.setattr(store_db, "get_connection", lambda: nullcontext(None))
    monkeypatch.setattr(ml_forward, "comparison", lambda conn, limit=None: {
        "n": 3000, "days": 25, "market_n": 10, "rollback": {"delta": .004, "ci": [.001, .007]}, "market": {"delta": .02, "ci": None}})
    sent, ok = [], [False, True]
    monkeypatch.setattr(telegram, "notify", lambda message, audience: sent.append(message) or ok.pop(0))
    assert telegram.ml_forward_milestone(tmp_path) is None and len(sent) == 1        # 判咗但發唔到
    assert telegram.ml_forward_milestone(tmp_path) == "建議撤回"                      # 重發同一句
    assert telegram.ml_forward_milestone(tmp_path) is None and sent[0] == sent[1]
    assert "未證明贏莊家" in sent[0] and "3000 場" in sent[0]
    state = json.loads((tmp_path / telegram.FORWARD_STATE).read_text())
    assert state["ml_alone:3000"]["verdict"] == "建議撤回"
    monkeypatch.setenv(ml_alone.SWITCH, "0")
    assert telegram.ml_forward_milestone(tmp_path / "x") is None


def test_ml_verdict_rule_is_lower_bound_only():
    from tennis_wc.select import ml_forward
    assert ml_forward.MILESTONES == (3000,)
    assert ml_forward.verdict({"days": 25, "rollback": {"ci": [-.001, .003]}}) == "維持試上線"
    assert ml_forward.verdict({"days": 25, "rollback": {"ci": [.0001, .003]}}) == "建議撤回"
    assert ml_forward.verdict({"days": 3, "rollback": {"ci": [.1, .2]}}) is None


@pytest.mark.parametrize('age', [None, {'ok': True, 'hi': 0., 'colab_result_sha256': 'a' * 64},
                                {'ok': True, 'hi': -.01, 'colab_result_sha256': 'b' * 64},
                                {'ok': False, 'hi': -.01, 'colab_result_sha256': 'a' * 64}])
def test_frozen_age_gate_rejects_missing_failed_or_mismatched_evidence(frozen, age):
    frozen(frozen_age=age)
    assert not ml_alone.apply(_row())['used']
    assert '凍結' in ml_alone.apply(_row())['reason']


@pytest.mark.parametrize("fault", [None, "ml", "k253_write", "elo"])
def test_shared_forward_file_freezes_and_retries_only_the_failed_monitor(monkeypatch, tmp_path, fault):
    from contextlib import nullcontext
    from tennis_wc.publish import telegram
    from tennis_wc.select import elo_forward, featured, ml_forward
    from tennis_wc.store import db

    ml_key = f"ml_alone:{ml_forward.MILESTONES[0]}"
    elo_key = f"elo_v2:{elo_forward.MILESTONES[0]}"
    k253_key = featured.K253_FORWARD_KEY
    path = tmp_path / telegram.FORWARD_STATE
    path.write_text(json.dumps({"other": {"keep": True}}))
    monkeypatch.setenv(ml_alone.SWITCH, "1")
    monkeypatch.setattr(match, "ELO_VERSION", "v2")
    monkeypatch.setattr(match, "ELO_V2_SINCE", ml_forward.SINCE)
    monkeypatch.setattr(featured, "RULE", featured.K253_RULE)
    monkeypatch.setattr(db, "get_connection", lambda: nullcontext(None))
    rows = [{"prop_id": i, "result_status": "WON", "unit_profit": 1.0}
            for i in range(featured.K253_FORWARD_TARGET)]
    monkeypatch.setattr(featured, "k253_forward_sample", lambda conn: rows)

    def comparison(n, stage):
        if stage == fault:
            raise sqlite3.OperationalError("locked")
        return {"n": n, "days": elo_forward.MIN_DAYS, "market": {"delta": None},
                "rollback": {"delta": .004, "ci": [.001, .007]}}

    monkeypatch.setattr(ml_forward, "comparison", lambda conn, limit: comparison(limit, "ml"))
    monkeypatch.setattr(elo_forward, "comparison", lambda conn, since, limit:
                        comparison(min(elo_forward.MILESTONES[0], limit), "elo"))
    write = telegram._atomic_json

    def atomic(path, state):
        if fault == "k253_write" and k253_key in state and k253_key not in json.loads(path.read_text()):
            raise OSError("cannot freeze K253")
        write(path, state)

    monkeypatch.setattr(telegram, "_atomic_json", atomic)
    sent = []
    def notify(message, audience):
        assert audience == "primary"
        sent.append(message)
        return True
    monkeypatch.setattr(telegram, "notify", notify)

    all_keys = {ml_key, k253_key, elo_key}
    failed = {"ml": ml_key, "k253_write": k253_key, "elo": elo_key}.get(fault)
    expected = all_keys - {failed}
    verdict = telegram.forward_milestone(tmp_path)
    first = json.loads(path.read_text())
    assert set(first) == expected | {"other"} and first["other"] == {"keep": True}
    assert verdict == first[elo_key if elo_key in expected else k253_key]["verdict"]
    assert set(sent) == {first[k]["message"] for k in expected}
    fault = None
    recovered = telegram.forward_milestone(tmp_path)
    final = json.loads(path.read_text())
    assert recovered == (final[failed]["verdict"] if failed else None)
    assert all(final[k] == first[k] for k in expected | {"other"})
    assert all(final[k]["notification_pending"] is False for k in all_keys)
    assert telegram.forward_milestone(tmp_path) is None
    assert len(sent) == len(set(sent)) == len(all_keys)


def test_experiment_index_has_one_current_ml_result():
    from tennis_wc.select import ml_forward
    entries = [line for line in (ROOT / "docs/experiments/INDEX.md").read_text().splitlines()
               if line.startswith(f"| [{ml_forward.EXPERIMENT}]")]
    assert len(entries) == 1
    delta = ml_alone.manifest()["vs_production"]["delta"]
    assert f"{delta:.6f}".replace("-", "−") in entries[0]


def test_readme_names_featured_series_at_k253_cutover():
    from tennis_wc.select import featured
    readme = (ROOT / "tennis-wong-choi/README.md").read_text()
    assert all(rule in readme for rule in (*featured.K253_RULES, featured.ELO2_RULE))
    assert featured.K253_SINCE in readme
    assert f"{featured.K253_FORWARD_TARGET} 注" in readme and "ROI" in readme
    assert "picks up to 10" not in readme and "≤10 a day" not in readme


def test_forward_guide_registers_ml_rollback():
    from tennis_wc.select import elo_forward, ml_forward
    guide = (ROOT / "docs/agent-guide/forward-tests.md").read_text()
    tennis = guide.split("- **Tennis**", 1)[1].split("- **NBA**", 1)[0]
    assert all(value in tennis for value in (ml_forward.EXPERIMENT, "`ml_alone`", "select/ml_forward.py",
                                             f"{ml_forward.MILESTONES[0]:,} 場", f"{elo_forward.MIN_DAYS} 個賽日"))


def test_k253_failed_notification_receipt_is_still_pending(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from tennis_wc.publish import telegram
    from tennis_wc.select import featured
    from tennis_wc.store import db

    rows = [{"prop_id": i, "result_status": "LOST", "unit_profit": -1.0}
            for i in range(featured.K253_FORWARD_TARGET)]
    monkeypatch.setattr(featured, "RULE", featured.K253_RULE)
    monkeypatch.setattr(featured, "k253_forward_sample", lambda _: rows)
    monkeypatch.setattr(db, "get_connection", lambda: nullcontext(None))
    monkeypatch.setattr(telegram, "notify", lambda *a, **kw: True)
    write = telegram._atomic_json
    def fail_receipt(path, state):
        if not state[featured.K253_FORWARD_KEY]["notification_pending"]:
            raise OSError("cannot persist receipt")
        write(path, state)
    monkeypatch.setattr(telegram, "_atomic_json", fail_receipt)
    assert telegram.forward_milestone(tmp_path) is None
    assert telegram.load_forward_state(tmp_path)[featured.K253_FORWARD_KEY]["notification_pending"]


@pytest.mark.parametrize("raw_round, expected_level, expected_round", [
    ("R32", "UNKNOWN", "R32"), ("QF", "UNKNOWN", "QF"),
    ("ROUND 2", "UNKNOWN", "UNKNOWN"), ("Q1", "ATP_250", "UNKNOWN"),
    ("QUALIFYING", "ATP_250", "UNKNOWN"), ("Qualifying 1st Round", "ATP_250", "UNKNOWN"),
    ("QR2", "ATP_250", "UNKNOWN"), ("", None, None),
])
def test_live_draw_encoding_preserves_raw_round(db, frozen, monkeypatch, raw_round, expected_level, expected_round):
    from tennis_wc.model.features import feature_builder as fb, ml_inputs
    from tennis_wc.model.features.round_labels import normalise_round

    monkeypatch.setattr(ml_inputs, "v2_probabilities", lambda *args: (.6, .55))
    seen = []
    def edges(conn, a, b, day, surface, level, rnd, *args, **kwargs):
        seen.append((level, rnd))
        return [None] * len(ml_inputs.EDGE_COLUMNS)
    monkeypatch.setattr(ml_inputs, "edge_values", edges)
    fixture = dict(player_a_id=1, player_b_id=2, tour="ATP", round=raw_round)
    context = dict(level="ATP_250", round=normalise_round(raw_round), surface="hard")
    for _ in range(2):
        inputs = fb._ml_alone_inputs(fixture, context, date(2026, 12, 28))
        if expected_level is None:
            assert inputs.get("missing") and not ml_alone.apply(inputs)["used"] and not seen
        else:
            assert inputs["tier"] == expected_level and seen[-1] == (expected_level, expected_round)
            assert ml_alone.apply(inputs)["used"]
    contradiction = fb._ml_alone_inputs({**fixture, "tour": "WTA"}, context, date(2026, 12, 28))
    assert contradiction["missing"] and not ml_alone.apply(contradiction)["used"]


def test_live_level_history_matches_frozen_encoding(db, frozen):
    from tennis_wc.model.elo_history import ensure_schema
    from tennis_wc.model.features import ml_inputs
    from tennis_wc.store.db import get_connection

    day = "2026-09-01"
    with get_connection() as c:
        ensure_schema(c)
        for player in (1, 2):
            c.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','test','2020','2020')",
                      (player, str(player)))
            c.execute("INSERT INTO player_elo_history_v2 (player_id,as_of_date,surface,rating) VALUES (?,'2026-08-01','',?)",
                      (player, 1500 + player))
        def history(key, who, level, rnd, won, stamp="2026-07-01", created="2026-07-02"):
            c.execute("""INSERT INTO player_match_history
                (provider_match_id,player_id,opponent_id,tour,match_date,surface,tournament_external_id,
                 tournament_level,round,format,won,source_provider,raw_response_id,created_at,hold_rate,break_rate)
                VALUES (?,?,?,'ATP',?,'hard','test',?,?,'BO3',?,'tennismylife_history',0,?,?,?)""",
                      (key, who, 3-who, stamp, level, rnd, won, created, .5 + .3*won, .2 + .1*won))
        for who in (1, 2):
            history(f"qual{who}", who, "ATP_250", "Q1", who == 2)
            history(f"main{who}", who, "UNKNOWN", "R32", who == 1)
            history(f"masters{who}", who, "ATP_1000", "R32", who == 2)
        history("extra", 1, "UNKNOWN", "R32", 1)
        history("today", 2, "ATP_250", "R32", 0, day)
        history("13days", 2, "ATP_250", "R32", 0, "2026-08-19", day + "T00:00:00Z")
        history("late", 2, "ATP_250", "R32", 0, "2026-08-31", day + "T00:00:00Z")
        c.commit()

        def row(level, rnd):
            return ml_inputs.table_row(c, 1, 2, day, "hard", level, rnd, "BO3", "ATP")
        main = row("UNKNOWN", "R32")
        qual = row("ATP_250", "Q1")
        assert main["z_level_n"] == pytest.approx(math.log(3 / 2))
        assert main["z_level_edge"] is main["z_serve_edge"] is None
        assert main["z_round_edge"] > 0
        for unconfirmed in ("", "ROUND 2", "GROUP STAGE"):
            missing = row("UNKNOWN", unconfirmed)
            assert missing["z_round_edge"] is None and ml_alone.apply(missing)["used"]
            vector = dict(zip(COLS, ml_alone.features(missing, MODEL)))
            assert vector["z_round_edge"] == vector["m_round"] == 0
        assert qual["z_level_edge"] < 0 and qual["z_serve_edge"] < 0
        assert qual["z_round_edge"] is None
        # The reference is the original training builder, including its explicit missing values.
        for actual, level, rnd in ((main, "UNKNOWN", "R32"), (qual, "ATP_250", "UNKNOWN")):
            official = dict(zip(ml_inputs.EDGE_COLUMNS, ml_inputs.edge_values(
                c, 1, 2, day, "hard", level, rnd, "BO3")))
            for col in ("z_level_edge", "z_serve_edge", "z_round_edge", "z_level_n", "z_level_surface_n"):
                assert actual[col] == ml_inputs._g7(official[col])
        c.execute("UPDATE player_match_history SET tournament_level='ATP_250' WHERE tournament_level='UNKNOWN'")
        c.commit()
        assert row("ATP_250", "R32") == main
        assert row("ATP_250", "Q1") == qual
        assert row("UNKNOWN", "R32") == main
        # Same level/round printed on an old snapshot still has the raw-history population.
        for level, raw_round, rnd, expected in (("UNKNOWN", "R32", "R32", main),
                                                 ("ATP_250", "Q1", "UNKNOWN", qual)):
            payloads, _, _ = ml_inputs.official(c, 1, 2, day, "hard", level, rnd, "BO3")
            context = {k: {"value": v} for k, v in dict(level=level, surface="hard", round=rnd, start_time_utc=None).items()}
            snap = dict(player_a=payloads[0], player_b=payloads[1], match_context=context)
            assert ml_inputs.table_row(c, 1, 2, day, "hard", level, raw_round, "BO3", "ATP", snapshot=snap) == expected
        # An unclassified historical draw supplies neither same-level bucket.
        history("unclassified", 2, "ATP_250", "", 0)
        history("wrong-tour", 2, "ATP_250", "Q1", 1)
        c.execute("UPDATE player_match_history SET tour='WTA' WHERE provider_match_id='wrong-tour'")
        c.commit()
        for level, rnd, expected in (("ATP_250", "Q1", qual), ("ATP_250", "R32", main)):
            rebuilt = row(level, rnd)
            for col in ("tier", "z_level_n", "z_level_edge", "z_round_edge", "z_serve_edge"):
                assert rebuilt[col] == expected[col]
