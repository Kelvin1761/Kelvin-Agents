"""Tests for HKJC replay ruler v5.2 guardrails (護欄 2 & 護欄 4) single reusable entry point."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import hkjc_replay_compare_v5 as v5  # noqa: E402


def _race(day: str, race_no: int, raws: list[float], placings: list[int]) -> dict:
    return {
        "date": day,
        "meeting": f"{day}_ShaTin",
        "race": race_no,
        "horses": [
            {"n": idx + 1, "pos": placings[idx], "raw": float(raws[idx])}
            for idx in range(len(raws))
        ],
    }


def test_v52_guardrail_verdict_thresholds_and_fail_closed():
    ok = v5.v52_guardrail_verdict(
        auc_ci_low=v5.AUC_GUARD + 1e-4,
        gold_delta_pp=v5.GOLD_GOOD_GUARD_PP + 0.1,
        good_delta_pp=v5.GOLD_GOOD_GUARD_PP + 0.1,
        top2_pl_ci_low=v5.TOP2_PL_GUARD,
    )
    assert ok["passed"] is True
    assert ok["guardrail_2"] is True
    assert ok["guardrail_4"] is True

    # Guardrail 2 strict > boundaries
    assert v5.v52_guardrail_verdict(
        auc_ci_low=v5.AUC_GUARD, gold_delta_pp=0.0, good_delta_pp=0.0, top2_pl_ci_low=0.0
    )["guardrail_2"] is False
    assert v5.v52_guardrail_verdict(
        auc_ci_low=0.0, gold_delta_pp=v5.GOLD_GOOD_GUARD_PP, good_delta_pp=0.0, top2_pl_ci_low=0.0
    )["guardrail_2"] is False
    assert v5.v52_guardrail_verdict(
        auc_ci_low=0.0, gold_delta_pp=0.0, good_delta_pp=v5.GOLD_GOOD_GUARD_PP, top2_pl_ci_low=0.0
    )["guardrail_2"] is False

    # Guardrail 4 <= 0 boundary
    g4_fail = v5.v52_guardrail_verdict(
        auc_ci_low=0.0, gold_delta_pp=0.0, good_delta_pp=0.0, top2_pl_ci_low=1e-4
    )
    assert g4_fail["guardrail_2"] is True
    assert g4_fail["guardrail_4"] is False
    assert g4_fail["passed"] is False

    # Non-finite or boolean inputs fail closed
    for bad in (float("nan"), float("inf"), True):
        res = v5.v52_guardrail_verdict(
            auc_ci_low=bad, gold_delta_pp=0.0, good_delta_pp=0.0, top2_pl_ci_low=0.0
        )
        assert res["passed"] is False
        assert res["guardrail_2"] is False
        assert res["guardrail_4"] is False


def test_evaluate_v52_guardrails_aa_and_guardrail_failures():
    placings = [1, 2, 3, 4, 5, 6]
    base_raws = [65.0, 60.0, 55.0, 50.0, 40.0, 35.0]
    days = [f"2026-12-{d:02d}" for d in range(1, 7)]
    base = [_race(day, 1, base_raws, placings) for day in days]

    # A/A: zero deltas -> both guardrails pass
    aa = v5.evaluate_v52_guardrails(base, base, top2_beta=(0.5, 0.5), bootstrap=200)
    assert aa["status"] == "available"
    assert aa["passed"] is True
    assert aa["guardrail_2"] is True
    assert aa["guardrail_4"] is True
    assert aa["races"] == 6 and aa["days"] == 6
    assert aa["metrics"]["auc_delta"] == 0.0
    assert aa["metrics"]["gold_delta_pp"] == 0.0
    assert aa["metrics"]["good_delta_pp"] == 0.0
    assert aa["metrics"]["top2_pl_delta"] == 0.0

    # Guardrail 2 + 4 fail when ranking is inverted
    inv = [_race(day, 1, list(reversed(base_raws)), placings) for day in days]
    bad = v5.evaluate_v52_guardrails(base, inv, top2_beta=(0.5, 0.5), bootstrap=200)
    assert bad["status"] == "available"
    assert bad["guardrail_2"] is False
    assert bad["guardrail_4"] is False
    assert bad["passed"] is False

    # Guardrail 4 fails alone when top-3 set is preserved (AUC/Gold/Good unchanged)
    # but actual 1st (horse 1) is demoted below horse 3 inside contender top-4.
    swap_1_3 = [_race(day, 1, [55.0, 60.0, 65.0, 50.0, 40.0, 35.0], placings) for day in days]
    g4_only = v5.evaluate_v52_guardrails(base, swap_1_3, top2_beta=(0.5, 0.5), bootstrap=200)
    assert g4_only["status"] == "available"
    assert g4_only["guardrail_2"] is True
    assert g4_only["guardrail_4"] is False
    assert g4_only["passed"] is False
    assert g4_only["metrics"]["top2_pl_ci"][0] > 0.0


def test_evaluate_v52_guardrails_requires_beta_and_handles_small_fields():
    base = [_race("2026-12-01", 1, [60.0, 50.0], [1, 2])]
    with pytest.raises(ValueError, match="top2_beta"):
        v5.evaluate_v52_guardrails(base, base)
    small = v5.evaluate_v52_guardrails(base, base, top2_beta=(1.0, 1.0), bootstrap=100)
    assert small["status"] == "unavailable"
    assert small["passed"] is False
    assert small["guardrail_2"] is False
    assert small["guardrail_4"] is False


def test_venue_coverage_flags_silently_dead_surface():
    def row(venue, awt, raw):
        return {"venue": venue, "awt": awt, "horses": [{"n": 1, "raw": raw}]}
    base = {1: row("沙田", False, 60), 2: row("沙田AWT", True, 60), 3: row("跑馬地", False, 60)}
    cand = {1: row("沙田", False, 59), 2: row("沙田AWT", True, 60), 3: row("跑馬地", False, 59)}
    cov = v5.venue_coverage(base, cand, [1, 2, 3])
    assert cov == {"沙田草地": (1, 1), "泥地": (0, 1), "跑馬地": (1, 1)}
    lines = v5.coverage_lines(cov)
    assert len(lines) == 2 and "泥地 一場都冇改分" in lines[1]
    cand[2] = row("沙田AWT", True, 58)
    assert len(v5.coverage_lines(v5.venue_coverage(base, cand, [1, 2, 3]))) == 1
    assert v5.coverage_lines({}) == []
