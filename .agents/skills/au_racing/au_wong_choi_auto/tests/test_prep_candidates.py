"""`au_racing_engine.prep_candidates` 單元測試：預設全關零飄移、T1／T2／S1 計法、clip accounting、chip/tooltip。"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from au_racing_engine import prep_candidates as pc  # noqa: E402
from au_racing_engine.dimensions import MATRIX_FORMULAS  # noqa: E402
from au_racing_engine.engine_core import RacingEngine  # noqa: E402
from au_racing_engine.renderer import _display_tags, _tag_lines  # noqa: E402
from au_racing_engine.scoring import MATRIX_WEIGHTS  # noqa: E402


def _clear_flags(monkeypatch):
    for env in (pc.TRIAL_PLACE_FRAC_ENV, pc.TRIAL_RECENCY_ENV, pc.SYNTH_ENV):
        monkeypatch.setenv(env, "0")


def _horse(name, num, *, trials=None, last_formal="", career_starts=2, age=4):
    return {
        "horse_name": name,
        "horse_number": str(num),
        "career_race_starts": career_starts,
        "barrier": num,
        "weight": 56.0,
        "rating": 68,
        "age": age,
        "_data": {
            "fg_trials": trials,
            "fg_last_formal_date": last_formal,
            "facts_section": "",
        },
    }


def _ctx(going="Good 4", venue="Randwick", day="2026-11-10"):
    return {
        "race_number": 1,
        "distance": "1200m",
        "going": going,
        "date": day,
        "field_summary": {"count": 2},
        "meeting_intelligence": {"venue": venue, "going": going, "date": day},
    }


def test_default_off_zero_drift_and_clears_stale(monkeypatch):
    _clear_flags(monkeypatch)
    h1 = _horse("Alpha", 1, trials=[{"date": "2026-11-01", "finish_pos": 1, "starters": 8}])
    h2 = _horse("Beta", 2, trials=[{"date": "2026-11-01", "finish_pos": 8, "starters": 8}])
    h1["_data"]["cand_trial_place_frac"] = {"delta_leaf": 99.0}
    h1["_data"]["cand_trial_recency"] = {"delta_leaf": 99.0}
    h1["_data"]["cand_synth_surface"] = {"syn": {"starts": 5, "places": 5}}

    logic = {"race_analysis": _ctx(), "horses": {"1": h1, "2": h2}}
    pc.prepare_field(logic, None, meeting_date="2026-11-10")
    for key in ("cand_trial_place_frac", "cand_trial_recency", "cand_synth_surface"):
        assert key not in h1["_data"]

    auto = RacingEngine(h1, _ctx()).analyze_horse()
    assert "prep_candidate_details" not in auto
    assert not _display_tags(auto) or all("試上線・撤回監察中" not in t.get("why", "") for v in _display_tags(auto).values() for t in v)


def test_t1_matches_exp46_rule_and_does_not_fallback():
    # 最新一課名次不明 → None，唔退去再舊嗰課
    data = {
        "fg_last_formal_date": "2026-10-01",
        "fg_trials": [
            {"date": "2026-11-05", "finish_pos": None, "starters": 8},
            {"date": "2026-10-20", "finish_pos": 1, "starters": 8},
        ],
    }
    assert pc.trial_1_frac_from_data(data) == (None, None)

    # 只計嚴格大過 last_formal_date 嘅課
    old_only = {
        "fg_last_formal_date": "2026-10-01",
        "fg_trials": [{"date": "2026-10-01", "finish_pos": 1, "starters": 8}],
    }
    assert pc.trial_1_frac_from_data(old_only) == (None, None)

    # 同一條規則對照 au_hypothesis_forward._field_trial_1_frac
    import au_hypothesis_forward as hf
    good = {
        "fg_last_formal_date": "2026-10-01",
        "fg_trials": [
            {"date": "2026-10-25", "finish_pos": 2, "starters": 8},
            {"date": "2026-10-10", "finish_pos": 7, "starters": 8},
        ],
    }
    val, meta = pc.trial_1_frac_from_data(good)
    assert val == pytest.approx(hf._field_trial_1_frac({"_data": good}, {}))
    assert meta["pos"] == 2 and meta["starters"] == 8 and meta["n_prep"] == 2


def test_t1_scoring_and_chip_tooltip(monkeypatch):
    _clear_flags(monkeypatch)
    h1 = _horse("FastTrial", 1, trials=[{"date": "2026-11-01", "finish_pos": 1, "starters": 8}], last_formal="2026-09-01")
    h2 = _horse("SlowTrial", 2, trials=[{"date": "2026-11-01", "finish_pos": 8, "starters": 8}], last_formal="2026-09-01")
    base1 = RacingEngine(h1, _ctx()).analyze_horse()
    base2 = RacingEngine(h2, _ctx()).analyze_horse()

    monkeypatch.setenv(pc.TRIAL_PLACE_FRAC_ENV, "1")
    logic = {"race_analysis": _ctx(), "horses": {"1": h1, "2": h2}}
    pc.prepare_field(logic, None, meeting_date="2026-11-10")
    cand1 = RacingEngine(h1, _ctx()).analyze_horse()
    cand2 = RacingEngine(h2, _ctx()).analyze_horse()

    share = dict(MATRIX_FORMULAS["preparation"])["preparation_score"]
    expected_factor = share * MATRIX_WEIGHTS["preparation"]
    leaf_diff = cand1["feature_scores"]["preparation_score"] - base1["feature_scores"]["preparation_score"]
    assert leaf_diff > 0
    assert cand2["feature_scores"]["preparation_score"] - base2["feature_scores"]["preparation_score"] == pytest.approx(-leaf_diff, abs=1e-4)
    assert cand1["ability_score"] - base1["ability_score"] == pytest.approx(leaf_diff * expected_factor, abs=1e-2)

    # Chip + tooltip
    tags = _display_tags(cand1)
    chip = next(t for t in tags["good"] if t.get("key") == "cand_trial_place_frac")
    assert chip["scored"] is True
    assert "試閘名次比例 1/8" in chip["label"]
    assert "試上線・撤回監察中" in chip["why"]
    assert "<span title=" in "".join(_tag_lines(cand1))


def test_t1_single_valid_runner_is_neutral(monkeypatch):
    _clear_flags(monkeypatch)
    monkeypatch.setenv(pc.TRIAL_PLACE_FRAC_ENV, "1")
    h1 = _horse("OnlyOne", 1, trials=[{"date": "2026-11-01", "finish_pos": 1, "starters": 8}])
    h2 = _horse("NoTrial", 2, trials=[])
    pc.prepare_field({"race_analysis": _ctx(), "horses": {"1": h1, "2": h2}}, None, meeting_date="2026-11-10")
    assert "cand_trial_place_frac" not in h1["_data"]


def test_t2_recency_count_brackets_and_scoring(monkeypatch):
    _clear_flags(monkeypatch)
    raw, meta = pc.trial_prep_density_from_data({
        "fg_last_formal_date": "2026-09-01",
        "fg_trials": [
            {"date": "2026-10-27", "finish_pos": 3, "starters": 8},  # 14 days -> +1.0
            {"date": "2026-10-10", "finish_pos": 4, "starters": 8},
        ],
    }, "2026-11-10")
    assert raw == pytest.approx(3.0) and meta["days_1"] == 14 and meta["recency_bonus"] == 1.0

    # Same-day trial rejected
    assert pc.trial_prep_density_from_data({
        "fg_last_formal_date": "2026-09-01",
        "fg_trials": [{"date": "2026-11-10", "finish_pos": 1, "starters": 8}],
    }, "2026-11-10") == (None, None)

    monkeypatch.setenv(pc.TRIAL_RECENCY_ENV, "1")
    h1 = _horse("WellPrepped", 1, trials=[
        {"date": "2026-10-27", "finish_pos": 3, "starters": 8},
        {"date": "2026-10-15", "finish_pos": 2, "starters": 8},
    ], last_formal="2026-09-01")
    h2 = _horse("StaleOne", 2, trials=[
        {"date": "2026-08-20", "finish_pos": 3, "starters": 8},  # >60d -> bonus 0
    ], last_formal="2026-08-01")
    pc.prepare_field({"race_analysis": _ctx(), "horses": {"1": h1, "2": h2}}, None, meeting_date="2026-11-10")
    auto1 = RacingEngine(h1, _ctx()).analyze_horse()
    auto2 = RacingEngine(h2, _ctx()).analyze_horse()
    assert auto1["feature_scores"]["preparation_score"] > auto2["feature_scores"]["preparation_score"]
    assert any(t.get("key") == "cand_trial_recency" for t in _display_tags(auto1)["good"])


def test_synth_candidate_parsing_proven_and_switch(monkeypatch, tmp_path):
    _clear_flags(monkeypatch)
    recs = pc.parse_surface_records("[1] Alpha (1)\nSynth: 10: 2-3-2\nTurf: 5: 0-1-0\n")
    assert recs["syn"] == {"starts": 10, "wins": 2, "seconds": 3, "thirds": 2, "places": 7}
    assert recs["turf"] == {"starts": 5, "wins": 0, "seconds": 1, "thirds": 0, "places": 1}

    meeting = tmp_path / "2026-11-10 Pakenham Synthetic Race 1-2"
    meeting.mkdir()
    facts = meeting / "11-10 Race 1 Facts.md"
    facts.write_text("", encoding="utf-8")
    (meeting / "11-10 Race 1 Formguide.md").write_text(
        "[1] Proven (1)\nSynth: 10: 2-3-2\nTurf: 5: 0-1-0\n"
        "[2] Switcher (2)\nSynth: 0: 0-0-0\nTurf: 8: 1-1-1\n",
        encoding="utf-8",
    )

    h1 = _horse("Proven", 1)
    h2 = _horse("Switcher", 2)
    ctx_syn = _ctx(going="Synthetic", venue="Pakenham Synthetic")
    base1 = RacingEngine(h1, ctx_syn).analyze_horse()
    base2 = RacingEngine(h2, ctx_syn).analyze_horse()

    monkeypatch.setenv(pc.SYNTH_ENV, "1")
    pc.prepare_field({"race_analysis": {**ctx_syn, "race_number": 1}, "horses": {"1": h1, "2": h2}}, facts)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(RacingEngine, "_official_entries", lambda self: [{"venue": "Flemington", "going": "Good 4", "is_trial": False}])
        cand1 = RacingEngine(h1, ctx_syn).analyze_horse()
        cand2 = RacingEngine(h2, ctx_syn).analyze_horse()
        turf_cand2 = RacingEngine(h2, _ctx(going="Good 4", venue="Flemington")).analyze_horse()

    assert cand1["feature_scores"]["track_score"] > base1["feature_scores"]["track_score"]
    assert cand2["feature_scores"]["track_score"] == pytest.approx(base2["feature_scores"]["track_score"] - 2.0, abs=1e-4)
    # 草地日唔郁
    assert "prep_candidate_details" not in turf_cand2
    assert any(t.get("key") == "cand_synth" for t in _display_tags(cand1)["good"])
    assert any(t.get("key") == "cand_synth" for t in _display_tags(cand2)["bad"])


def test_clipping_accounts_exact_delta(monkeypatch):
    _clear_flags(monkeypatch)
    monkeypatch.setenv(pc.TRIAL_PLACE_FRAC_ENV, "1")
    data = {"cand_trial_place_frac": {"pos": 1, "starters": 8, "value": 0.125, "field_mean": 0.5, "field_count": 4, "delta_leaf": 10.0}}
    applied, chips, _ = pc.preparation_adjustments(data, 96.0)
    assert applied == pytest.approx(4.0, abs=1e-4)
    assert chips[0]["delta_leaf"] == pytest.approx(4.0, abs=1e-4)
    expected_factor = dict(MATRIX_FORMULAS["preparation"])["preparation_score"] * MATRIX_WEIGHTS["preparation"]
    assert chips[0]["impact"] == pytest.approx(4.0 * expected_factor, abs=1e-4)
