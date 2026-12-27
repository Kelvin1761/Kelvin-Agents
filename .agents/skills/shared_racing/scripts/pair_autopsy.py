#!/usr/bin/env python3
"""逐對深入覆盤（自學循環 L1.5 Phase P1–P2，設計 docs/plans/2026-11-27-deep-autopsy.md §1）。

只做診斷：回答「大熱贏但排第 2（Case a）」、「大場頭兩揀上名但第三匹漏出前四（Case b）」、
「冷門上名漏出前四（Case c）」，以及全部配對嘅部件排啱／排錯分母同反事實單項追分。
絕對唔會改模型、調權重、或者揀 leaf。

輸出：
  select_case_a(race_rows, results) -> (cases, counters)
  select_case_b(race_rows, results) -> (cases, counters)
  select_case_c(race_rows, results, longshot_sp=10.0) -> (cases, counters)
  decompose_au(pa_top, pa_win, decision_trace=None) -> dict
  decompose_hkjc(pa_top, pa_win, field_pas=None) -> dict
  counterfactual(platform, pa_below, target_score, decomposition=None) -> dict
  component_ledger(platform, race_logic, race_results) -> dict
  ledger_day(platform, day, root=None) -> dict
  autopsy_meeting(platform, meeting_dir) -> dict
  autopsy_day(platform, day, root=None) -> dict
  render_md(result) -> str

    python3 pair_autopsy.py --platform au|hkjc --date YYYY-MM-DD [--meeting DIR] [--json]
"""
from __future__ import annotations

import argparse
from itertools import combinations
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent
REPO = HERE.parents[3]
AU_SCRIPTS = REPO / ".agents" / "skills" / "au_racing" / "au_wong_choi_auto" / "scripts"
HKJC_SCRIPTS = REPO / ".agents" / "skills" / "hkjc_racing" / "hkjc_wong_choi_auto" / "scripts"

for _p in (str(HERE), str(SHARED), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

VERSION = "pair-autopsy-v2"
VERSION_GUARD_TOL = 0.05
RESIDUAL_UNEXPLAINED_TOL = 0.05
DEFAULT_60_TOL = 0.005

AU_OVERLAY_KEYS = (
    "wet_form_feature",
    "proven_class_feature",
    "full_time_speed_feature",
    "draw_feature",
    "old_horse_feature",
    "trainer_residual_feature",
    "people_prize_feature",
    "winning_time_speed_feature",
)

AU_OVERLAY_FALLBACK_LABELS = {
    "wet_form_feature": "濕地往績調整",
    "proven_class_feature": "班次證明",
    "full_time_speed_feature": "逐駒全程速度",
    "draw_feature": "大場次檔位",
    "old_horse_feature": "老馬調整",
    "trainer_residual_feature": "練馬師剩餘表現",
    "people_prize_feature": "騎練總獎金",
    "winning_time_speed_feature": "頭馬時間速度分",
}

HKJC_DERIVED_LABELS = {
    "formline_strength_score": "賽績線強度分",
    "margin_trend_score": "輸距趨勢分",
    "same_distance_signal_score": "同程訊號分",
    "trackwork_trend_score": "晨操趨勢分",
    "race_shape_context_score": "檔位走位情境分",
    "distance_fit_score": "同程表現分",
}

HKJC_DELTA_FIELDS = (
    ("market_history", "market_history_delta"),
    ("draw_style", "draw_style_delta"),
    ("incident_history", "incident_history_delta"),
    ("distance_move", "distance_move_delta"),
    ("surface_move", "surface_move_delta"),
    ("same_distance_venue", "same_distance_venue_delta"),
    ("horse_age", "horse_age_delta"),
    ("excuse_streak", "excuse_streak_delta"),
    ("thin_evidence", "thin_evidence_delta"),
    ("performance_figure", "performance_figure_delta"),
    ("debut_trainer", "debut_trainer_delta"),
    ("trial_score", "trial_score_delta"),
    ("straight_figure", "straight_figure_delta"),
)

HKJC_EXTRA_ADJUSTMENT_LABELS = {
    "overlays": "情境修正",
    "sip_boost": "shadow／SIP 調整",
    "trial_score": "試閘名次＋時間",
}

WEAK_EVIDENCE_STATES = frozenset({"missing", "fallback"})
WEAK_PROVENANCE_TOKENS = ("missing", "neutral", "fallback", "disabled", "no_spread", "career_tag", "unknown")


# ---------------------------------------------------------------- Engine loaders

def _ensure_sys_path(path: Path) -> None:
    s = str(path)
    if s not in sys.path:
        sys.path.insert(0, s)


def _au_engine():
    _ensure_sys_path(AU_SCRIPTS)
    from au_racing_engine import dimensions, matrix_mapper, renderer, scoring
    return dimensions, matrix_mapper, renderer, scoring


def _hkjc_engine():
    _ensure_sys_path(HKJC_SCRIPTS)
    from hkjc_racing_engine import dimensions, matrix_mapper, renderer, scoring
    return dimensions, matrix_mapper, renderer, scoring


def _core():
    _ensure_sys_path(SHARED / "race_reflector" / "scripts")
    import unified_reflector_core as core
    return core


def _labels(platform: str) -> dict[str, str]:
    if platform == "au":
        dim, _mm, ren, _sco = _au_engine()
        out = dict(AU_OVERLAY_FALLBACK_LABELS)
        for _k, field, label, _d in getattr(ren, "OVERLAYS", ()):
            out[field] = label
        for spec in dim.DIMENSION_SPECS:
            out[spec.key] = spec.label
        out.update(dim.FEATURE_LABELS)
        return out
    dim, _mm, ren, sco = _hkjc_engine()
    out = dict(HKJC_DERIVED_LABELS)
    out.update(HKJC_EXTRA_ADJUSTMENT_LABELS)
    for item in getattr(sco, "RANKING_ADJUSTMENTS", ()):
        out[item["key"]] = item["label"]
    out.update(dim.labels())
    out.update(getattr(ren, "FEATURE_LABELS", {}))
    return out


# ---------------------------------------------------------------- Numeric / field helpers

def _float_or_none(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(str(value).replace("$", "").strip())
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _sp_or_none(value: Any) -> float | None:
    f = _float_or_none(value)
    return f if f is not None and f > 0.0 else None


def _int_or_none(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _published_rank(row: dict[str, Any]) -> int | None:
    rk = _int_or_none(row.get("rank"))
    if rk is not None and 0 < rk < 999:
        return rk
    drk = _int_or_none(row.get("derived_rank"))
    if drk is not None and 0 < drk < 999:
        return drk
    return None


def _unwrap_pa(obj: dict[str, Any]) -> dict[str, Any]:
    if isinstance(obj, dict) and "python_auto" in obj and "matrix_scores" not in obj:
        return obj.get("python_auto") or {}
    return obj or {}


def _empty_counters() -> dict[str, Any]:
    return {
        "races_with_results": 0,
        "fav_won": 0,
        "fav_won_rank1": 0,
        "fav_won_rank2": 0,
        "fav_won_rank3plus": 0,
        "sp_missing": 0,
        "winner_unranked": 0,
        "dead_heat": [],
        "notes": [],
    }


def _empty_b_counters() -> dict[str, Any]:
    return {
        "b_races": 0,
        "b_third_unranked": 0,
        "b_top2_placed": 0,
        "b_third_rank3": 0,
        "b_third_rank4": 0,
        "b_third_rank5plus": 0,
        "dead_heat": [],
        "notes": [],
    }


def _empty_c_counters() -> dict[str, Any]:
    return {
        "c_races": 0,
        "c_longshot_placers": 0,
        "c_in_top4": 0,
        "c_missed": 0,
        "c_missed_unranked": 0,
        "notes": [],
    }


def _empty_ledger() -> dict[str, Any]:
    return {
        "pairs": 0,
        "right": 0,
        "components": {},
    }


def _prov_is_weak(prov: Any) -> bool:
    if not prov:
        return False
    low = str(prov).strip().lower()
    return any(tok in low for tok in WEAK_PROVENANCE_TOKENS)


def _leaf_evidence(pa: dict[str, Any], leaf_key: str, leaf_value: float, *, has_evidence_state: bool) -> dict[str, Any]:
    prov = (pa.get("score_provenance") or {}).get(leaf_key)
    state = (pa.get("feature_evidence_state") or {}).get(leaf_key) if has_evidence_state else None
    if state is not None:
        weak_source = state in WEAK_EVIDENCE_STATES
        state_label = state
    else:
        weak_source = _prov_is_weak(prov)
        state_label = prov
    default_60 = bool(weak_source and abs(float(leaf_value) - 60.0) <= DEFAULT_60_TOL)
    return {
        "state": state_label,
        "provenance": prov,
        "default_60": default_60,
        "weak": bool(weak_source or default_60),
    }


def _ev_is_weak(ev: Any) -> bool:
    if not isinstance(ev, dict):
        return False
    return bool(ev.get("default_60") or ev.get("weak") or ev.get("state") in WEAK_EVIDENCE_STATES)


# ---------------------------------------------------------------- Shared race-selection helpers

def _race_sort_key(k: Any) -> tuple[int, str]:
    ik = _int_or_none(k)
    return (ik if ik is not None else 999999, str(k))


def _started_rows(res_entry: Any) -> list[dict[str, Any]]:
    raw_rows = res_entry.get("results") if isinstance(res_entry, dict) else res_entry
    scratched = (
        {_int_or_none(h) for h in (res_entry.get("scratched_horse_numbers") or []) if _int_or_none(h) is not None}
        if isinstance(res_entry, dict)
        else set()
    )
    return [
        r for r in (raw_rows or [])
        if isinstance(r, dict)
        and not r.get("is_scratched")
        and _int_or_none(r.get("horse_no")) is not None
        and _int_or_none(r.get("horse_no")) not in scratched
    ]


def _row_sp(row: dict[str, Any] | None) -> float | None:
    if not isinstance(row, dict):
        return None
    raw_sp = row.get("odds") if row.get("odds") is not None else row.get("sp")
    return _sp_or_none(raw_sp)


def _published_ranks(race_rows: dict[Any, list[dict[str, Any]]], race_num: int) -> dict[int, int]:
    preds = race_rows.get(race_num)
    if preds is None:
        preds = race_rows.get(str(race_num)) or []
    published: dict[int, int] = {}
    for p in preds:
        hno = _int_or_none(p.get("horse_no"))
        rk = _published_rank(p)
        if hno is not None and rk is not None:
            published[hno] = rk
    return published


def _effective_ranks(published: dict[int, int], starter_nos: set[int]) -> tuple[dict[int, int], dict[int, int]]:
    """只計真係有跑嘅馬：賽前靠前馬匹臨場退出時，改用有跑嘅馬入面嘅次序（Hydrogen 2026-11-27）。"""
    starters = sorted((rk, h) for h, rk in published.items() if h in starter_nos)
    rank_by_horse = {h: i + 1 for i, (_rk, h) in enumerate(starters)}
    horse_by_rank = {i + 1: h for i, (_rk, h) in enumerate(starters)}
    return rank_by_horse, horse_by_rank


def _raw_runner_info(hno: int, rank: int | None, res_row: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "no": hno,
        "rank": rank,
        "sp": _row_sp(res_row),
        "pos": _int_or_none((res_row or {}).get("placing")),
    }


# ---------------------------------------------------------------- Case A / B / C selection

def select_case_a(race_rows: dict[Any, list[dict[str, Any]]], results: dict[Any, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """揀出「大熱贏但模型排第 2」嘅場次（Case A）同當日統計計數。"""
    counters = _empty_counters()
    cases: list[dict[str, Any]] = []

    for race_key in sorted(results, key=_race_sort_key):
        race_num = _int_or_none(race_key)
        if race_num is None:
            continue
        started = _started_rows(results[race_key])
        if not started:
            continue

        counters["races_with_results"] += 1

        winners = [r for r in started if _int_or_none(r.get("placing")) == 1]
        if len(winners) > 1:
            counters["dead_heat"].append(race_num)
            counters["notes"].append({"race": race_num, "note": "dead_heat"})
            continue
        if len(winners) == 0:
            continue

        winner = winners[0]
        winner_no = _int_or_none(winner.get("horse_no"))

        sp_by_horse: dict[int, float] = {}
        missing_any = False
        for r in started:
            hno = _int_or_none(r.get("horse_no"))
            sp_val = _row_sp(r)
            if hno is None or sp_val is None:
                missing_any = True
                break
            sp_by_horse[hno] = sp_val

        if missing_any or not sp_by_horse:
            counters["sp_missing"] += 1
            continue

        min_sp = min(sp_by_horse.values())
        favs = [h for h, sp in sp_by_horse.items() if abs(sp - min_sp) <= 1e-9]
        fav_tied = len(favs) > 1
        if winner_no not in favs:
            continue

        published = _published_ranks(race_rows, race_num)
        rank_by_horse, horse_by_rank = _effective_ranks(published, set(sp_by_horse))
        if rank_by_horse.get(winner_no) is None:
            counters["winner_unranked"] += 1
            continue
        if any(published[h] != rank_by_horse[h] for h in rank_by_horse if rank_by_horse[h] <= 2):
            counters["notes"].append({"race": race_num, "note": "rank_shifted_by_scratching"})
        top_pick_no = horse_by_rank.get(1)
        counters["fav_won"] += 1
        winner_rank = rank_by_horse[winner_no]
        if winner_rank == 1:
            counters["fav_won_rank1"] += 1
        elif winner_rank == 2:
            counters["fav_won_rank2"] += 1
            cases.append({
                "race": race_num,
                "field_size": len(started),
                "winner_no": winner_no,
                "winner_sp": sp_by_horse[winner_no],
                "top_pick_no": top_pick_no,
                "fav_tied": fav_tied,
            })
        else:
            counters["fav_won_rank3plus"] += 1

    return cases, counters


def select_case_b(race_rows: dict[Any, list[dict[str, Any]]], results: dict[Any, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """揀出「≥9 匹、模型有效第 1 同第 2 都入前三，而第三匹上名馬排第 5 或之後」嘅場次（Case B）。"""
    counters = _empty_b_counters()
    cases: list[dict[str, Any]] = []

    for race_key in sorted(results, key=_race_sort_key):
        race_num = _int_or_none(race_key)
        if race_num is None:
            continue
        started = _started_rows(results[race_key])
        if len(started) < 9:
            continue

        counters["b_races"] += 1

        placers = [
            r for r in started
            if (p := _int_or_none(r.get("placing"))) is not None and 1 <= p <= 3
        ]
        third_count = sum(1 for r in placers if _int_or_none(r.get("placing")) == 3)
        if len(placers) > 3 or third_count > 1:
            counters["dead_heat"].append(race_num)
            counters["notes"].append({"race": race_num, "note": "dead_heat"})
            continue
        if len(placers) < 3:
            counters["notes"].append({"race": race_num, "note": "incomplete_placers"})
            continue

        res_by_horse = {_int_or_none(r.get("horse_no")): r for r in started if _int_or_none(r.get("horse_no")) is not None}
        published = _published_ranks(race_rows, race_num)
        rank_by_horse, horse_by_rank = _effective_ranks(published, set(res_by_horse))
        h1, h2 = horse_by_rank.get(1), horse_by_rank.get(2)
        placer_nos = {_int_or_none(r.get("horse_no")) for r in placers}
        if h1 is None or h2 is None or h1 not in placer_nos or h2 not in placer_nos:
            continue

        r_nos = placer_nos - {h1, h2}
        if len(r_nos) != 1:
            continue
        r_no = next(iter(r_nos))
        if r_no is None:
            continue
        r_rank = rank_by_horse.get(r_no)
        counters["b_top2_placed"] += 1
        if r_rank is None:
            # 冇排名（冇賽前預測）都係「我哋冇揀中佢」：入分母，另計，唔可以靜靜跌出（Sol 2026-11-29）
            counters["b_third_unranked"] += 1
            counters["notes"].append({"race": race_num, "horse_no": r_no, "note": "placer_unranked"})
            continue
        if r_rank == 3:
            counters["b_third_rank3"] += 1
        elif r_rank == 4:
            counters["b_third_rank4"] += 1
        else:
            counters["b_third_rank5plus"] += 1
            r_info = _raw_runner_info(r_no, r_rank, res_by_horse.get(r_no))
            h3, h4 = horse_by_rank.get(3), horse_by_rank.get(4)
            m3_info = _raw_runner_info(h3, 3, res_by_horse.get(h3)) if h3 is not None else None
            m4_info = _raw_runner_info(h4, 4, res_by_horse.get(h4)) if h4 is not None else None
            pairs: list[dict[str, Any]] = []
            if m3_info is not None:
                pairs.append({"above": m3_info, "below": r_info})
            if m4_info is not None:
                pairs.append({"above": m4_info, "below": r_info})
            cases.append({
                "race": race_num,
                "field_size": len(started),
                "remaining_placer": r_info,
                "model_3": m3_info,
                "model_4": m4_info,
                "pairs": pairs,
            })

    return cases, counters


def select_case_c(
    race_rows: dict[Any, list[dict[str, Any]]],
    results: dict[Any, Any],
    longshot_sp: float = 10.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """揀出「冷門上名（pos 1–3，SP ≥ longshot_sp）但漏出模型前四」嘅場次（Case C）。"""
    counters = _empty_c_counters()
    cases: list[dict[str, Any]] = []

    for race_key in sorted(results, key=_race_sort_key):
        race_num = _int_or_none(race_key)
        if race_num is None:
            continue
        started = _started_rows(results[race_key])
        if not started:
            continue

        counters["c_races"] += 1

        res_by_horse = {_int_or_none(r.get("horse_no")): r for r in started if _int_or_none(r.get("horse_no")) is not None}
        published = _published_ranks(race_rows, race_num)
        rank_by_horse, horse_by_rank = _effective_ranks(published, set(res_by_horse))

        longshots = sorted(
            (
                (p, _int_or_none(r.get("horse_no")), r)
                for r in started
                if (p := _int_or_none(r.get("placing"))) is not None
                and 1 <= p <= 3
                and (sp := _row_sp(r)) is not None
                and sp >= float(longshot_sp)
            ),
            key=lambda item: (item[0], item[1] or 0),
        )
        for _pos, ls_no, ls_row in longshots:
            if ls_no is None:
                continue
            ls_rank = rank_by_horse.get(ls_no)
            counters["c_longshot_placers"] += 1
            if ls_rank is None:
                # 冇排名嘅冷門上名馬一樣係漏咗：入分母同 c_missed，另計 c_missed_unranked（冇得拆分）（Sol 2026-11-29）
                counters["c_missed"] += 1
                counters["c_missed_unranked"] += 1
                counters["notes"].append({"race": race_num, "horse_no": ls_no, "note": "longshot_unranked"})
                continue
            if ls_rank <= 4:
                counters["c_in_top4"] += 1
                continue

            counters["c_missed"] += 1
            top4 = []
            for rk in (1, 2, 3, 4):
                hno = horse_by_rank.get(rk)
                if hno is None:
                    continue
                pos = _int_or_none((res_by_horse.get(hno) or {}).get("placing"))
                pos_key = pos if (pos is not None and 1 <= pos < 99) else 999
                top4.append({"rank": rk, "no": hno, "pos_key": pos_key})
            if not top4:
                counters["notes"].append({"race": race_num, "horse_no": ls_no, "note": "missing_top4_gatekeeper"})
                continue
            gk = min(top4, key=lambda item: (-item["pos_key"], item["rank"]))
            gk_no = gk["no"]
            cases.append({
                "race": race_num,
                "field_size": len(started),
                "above": _raw_runner_info(gk_no, gk["rank"], res_by_horse.get(gk_no)),
                "below": _raw_runner_info(ls_no, ls_rank, ls_row),
                "model_4_no": horse_by_rank.get(4),
            })

    return cases, counters


# ---------------------------------------------------------------- Decomposition

def _finalize_decomposition(
    *,
    parts: list[dict[str, Any]],
    total_gap: float,
    official_gap: float | None,
    leaf_rounding: dict[str, float],
    leaf_level_valid: bool,
    nonlinear: bool,
    swap: dict[str, Any] | None,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    dim_sum = sum(p["contribution"] for p in parts if p["kind"] == "dimension")
    adj_sum = sum(p["contribution"] for p in parts if p["kind"] in ("overlay", "adjustment"))
    residual = total_gap - dim_sum - adj_sum
    unexplained = abs(residual) > RESIDUAL_UNEXPLAINED_TOL

    sorted_parts = sorted(parts, key=lambda p: (-abs(p["contribution"]), p["kind"], p["key"]))
    driver_kinds = ("leaf", "overlay", "adjustment") if leaf_level_valid else ("dimension", "overlay", "adjustment")
    drivers = [p for p in sorted_parts if p["kind"] in driver_kinds]

    top_reasons = [p for p in drivers if p["contribution"] > 1e-9][:3]
    against = [p for p in drivers if p["contribution"] < -1e-9][:3]
    weak_evidence_reasons = [
        p for p in drivers
        if p["contribution"] > 1e-9
        and (_ev_is_weak(p.get("top_evidence")) or _ev_is_weak(p.get("win_evidence")))
    ]

    out = {
        "total_gap": total_gap,
        "official_gap": official_gap,
        "parts": sorted_parts,
        "leaf_rounding": leaf_rounding,
        "top_reasons": top_reasons,
        "against": against,
        "weak_evidence_reasons": weak_evidence_reasons,
        "leaf_level_valid": leaf_level_valid,
        "unexplained": unexplained,
        "residual": residual,
        "nonlinear": nonlinear,
        "swap": swap,
    }
    if extra:
        out.update(extra)
    return out


def _au_version_guard(pa: dict[str, Any], au_mm: Any) -> tuple[bool, dict[str, float]]:
    raw_feats = pa.get("feature_scores") or {}
    feats = au_mm.with_form_quality(raw_feats)
    snap_matrix = pa.get("matrix_scores") or {}
    if not isinstance(snap_matrix, dict) or not snap_matrix:
        return False, feats
    recomputed = au_mm.map_features_to_matrix_scores(feats)
    for dim_key, rec_val in recomputed.items():
        if dim_key in snap_matrix:
            snap_val = _float_or_none(snap_matrix[dim_key])
        elif dim_key == "pace_perf" and "sectional" in snap_matrix:
            snap_val = _float_or_none(snap_matrix["sectional"])
        else:
            continue
        if snap_val is None or abs(rec_val - snap_val) > VERSION_GUARD_TOL:
            return False, feats
    return True, feats


def _snapshot_weights(pa: dict[str, Any]) -> dict[str, float]:
    """快照自己計分嗰陣用嘅維度權重（grade_transparency.rows[].weight）。
    引擎權重會變（AU 2026-11-27 pace_perf ×1.64、HKJC 11-14 外層權重），用現行權重拆舊快照會對唔返數；
    每匹馬嘅 rows 亦已經反映佢自己（初出馬）嘅權重。冇就返空，由 caller 退返現行引擎權重。"""
    out: dict[str, float] = {}
    rows = ((pa.get("grade_transparency") or {}).get("rows")) or []
    for row in rows:
        if isinstance(row, dict) and row.get("key") and not row.get("retired"):
            w = _float_or_none(row.get("weight"))
            if w is not None:
                out[str(row["key"])] = w
    return out


def decompose_au(
    pa_top: dict[str, Any],
    pa_win: dict[str, Any],
    decision_trace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """拆解 AU 模型首選（#1）同大熱（#2）之間嘅分數差距。"""
    au_dim, au_mm, _au_ren, au_sco = _au_engine()
    top = _unwrap_pa(pa_top)
    win = _unwrap_pa(pa_win)

    top_score = float(top.get("final_rank_score") if top.get("final_rank_score") is not None else top.get("ability_score", 60.0))
    win_score = float(win.get("final_rank_score") if win.get("final_rank_score") is not None else win.get("ability_score", 60.0))
    total_gap = top_score - win_score
    top_off = top.get("ability_score") if top.get("ability_score") is not None else top_score
    win_off = win.get("ability_score") if win.get("ability_score") is not None else win_score
    official_gap = float(top_off) - float(win_off)

    valid_top, top_feats = _au_version_guard(top, au_mm)
    valid_win, win_feats = _au_version_guard(win, au_mm)
    leaf_level_valid = valid_top and valid_win

    top_matrix = top.get("matrix_scores") or {}
    win_matrix = win.get("matrix_scores") or {}

    parts: list[dict[str, Any]] = []
    leaf_rounding: dict[str, float] = {}

    snap_top, snap_win = _snapshot_weights(top), _snapshot_weights(win)
    weights_source = "snapshot" if snap_top and snap_win else "engine"
    dim_keys = list(au_dim.MATRIX_WEIGHTS)
    if weights_source == "snapshot":   # 舊快照可能有已退役維度、或者未有新維度：以快照為準，冇就當 0（Hydrogen 2026-11-27）
        dim_keys = list(dict.fromkeys([*snap_top, *snap_win]))
    for dim_key in dim_keys:
        coeff = au_dim.MATRIX_WEIGHTS.get(dim_key, 0.0)
        ct = float(snap_top.get(dim_key, 0.0)) if weights_source == "snapshot" else float(coeff)
        cw = float(snap_win.get(dim_key, 0.0)) if weights_source == "snapshot" else float(coeff)
        dim_top = au_mm.matrix_score(top_matrix, dim_key)
        dim_win = au_mm.matrix_score(win_matrix, dim_key)
        dim_contrib = ct * (dim_top - 60.0) - cw * (dim_win - 60.0)
        parts.append({
            "kind": "dimension",
            "key": dim_key,
            "dimension": dim_key,
            "contribution": dim_contrib,
            "top_value": dim_top,
            "win_value": dim_win,
            "top_evidence": None,
            "win_evidence": None,
        })
        if leaf_level_valid:
            leaf_sum = 0.0
            for leaf_key, leaf_w in au_dim.MATRIX_FORMULAS.get(dim_key, ()):
                lw = float(leaf_w)
                tv = au_sco.clip_score(top_feats.get(leaf_key, 60.0))
                wv = au_sco.clip_score(win_feats.get(leaf_key, 60.0))
                lc = ct * lw * (tv - 60.0) - cw * lw * (wv - 60.0)
                leaf_sum += lc
                parts.append({
                    "kind": "leaf",
                    "key": leaf_key,
                    "dimension": dim_key,
                    "contribution": lc,
                    "top_value": tv,
                    "win_value": wv,
                    "top_evidence": _leaf_evidence(top, leaf_key, tv, has_evidence_state=True),
                    "win_evidence": _leaf_evidence(win, leaf_key, wv, has_evidence_state=True),
                })
            leaf_rounding[dim_key] = dim_contrib - leaf_sum

    for ov_key in AU_OVERLAY_KEYS:
        top_ov = float(top.get(ov_key) or 0.0)
        win_ov = float(win.get(ov_key) or 0.0)
        contrib = top_ov - win_ov
        if abs(contrib) > 1e-12 or abs(top_ov) > 1e-12 or abs(win_ov) > 1e-12:
            parts.append({
                "kind": "overlay",
                "key": ov_key,
                "dimension": None,
                "contribution": contrib,
                "top_value": top_ov,
                "win_value": win_ov,
                "top_evidence": None,
                "win_evidence": None,
            })

    swap = dict(decision_trace) if isinstance(decision_trace, dict) and decision_trace.get("changed") else None
    return dict(weights_source=weights_source, **_finalize_decomposition(
        parts=parts,
        total_gap=total_gap,
        official_gap=official_gap,
        leaf_rounding=leaf_rounding,
        leaf_level_valid=leaf_level_valid,
        nonlinear=False,
        swap=swap,
    ))


def _hkjc_is_debut(pa: dict[str, Any]) -> bool:
    if pa.get("is_debut") or pa.get("debut_runner"):
        return True
    for field in ("reason_codes", "risk_flags"):
        if any("debut" in str(code).lower() for code in (pa.get(field) or [])):
            return True
    return False


def _hkjc_all_features(pa: dict[str, Any], hkjc_sco: Any) -> dict[str, float]:
    merged: dict[str, float] = {}
    for src in (pa.get("feature_scores") or {}, pa.get("derived_feature_scores") or {}):
        if isinstance(src, dict):
            for k, v in src.items():
                fv = _float_or_none(v)
                if fv is not None:
                    merged[k] = fv
    if "distance_fit_score" not in merged:
        dist_w = float((hkjc_sco.CENTRED_MATRIX_WEIGHTS or {}).get("distance_fit") or 0.0)
        adj = pa.get("distance_suitability_adjustment")
        if isinstance(adj, dict) and adj.get("raw_adjustment") is not None and dist_w:
            merged["distance_fit_score"] = 60.0 + float(adj["raw_adjustment"]) / dist_w
        elif isinstance(pa.get("matrix_scores"), dict) and "distance_fit" in pa["matrix_scores"]:
            df = _float_or_none(pa["matrix_scores"]["distance_fit"])
            if df is not None:
                merged["distance_fit_score"] = df
    return merged


def _hkjc_version_guard(pa: dict[str, Any], is_debut: bool, hkjc_mm: Any, hkjc_sco: Any) -> tuple[bool, dict[str, float]]:
    feats = _hkjc_all_features(pa, hkjc_sco)
    snap_matrix = pa.get("matrix_scores") or {}
    if not isinstance(snap_matrix, dict) or not snap_matrix:
        return False, feats
    recomputed = hkjc_mm.map_features_to_matrix_scores(feats, debut=is_debut)
    rsr = pa.get("race_shape_robustness")
    for dim_key, rec_val in recomputed.items():
        if dim_key not in snap_matrix:
            continue
        if dim_key == "race_shape" and isinstance(rsr, dict) and rsr.get("applied") and rsr.get("base_race_shape") is not None:
            snap_val = _float_or_none(rsr.get("base_race_shape"))
        else:
            snap_val = _float_or_none(snap_matrix[dim_key])
        if snap_val is None or abs(rec_val - snap_val) > VERSION_GUARD_TOL:
            return False, feats
    return True, feats


def _hkjc_adjustments_map(pa: dict[str, Any]) -> dict[str, float]:
    adj: dict[str, float] = {}
    sip = sum(float(flag.get("boost", 0) or 0) for flag in (pa.get("sip_flags") or []) if isinstance(flag, dict))
    if abs(sip) > 1e-12:
        adj["sip_boost"] = sip
    ov = sum(
        float((item or {}).get("applied_delta", 0.0) or 0.0)
        for item in (pa.get("overlays") or {}).values()
    )
    if abs(ov) > 1e-12:
        adj["overlays"] = ov
    for key, field in HKJC_DELTA_FIELDS:
        if field in pa and pa.get(field) is not None:
            adj[key] = float(pa.get(field) or 0.0)
    gt = pa.get("grade_transparency") or {}
    for item in gt.get("adjustments") or []:
        if isinstance(item, dict) and item.get("key") and item["key"] not in adj:
            val = _float_or_none(item.get("raw"))
            if val is not None:
                adj[str(item["key"])] = val
    return adj


def decompose_hkjc(
    pa_top: dict[str, Any],
    pa_win: dict[str, Any],
    field_pas: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """拆解 HKJC 模型首選（#1）同大熱（#2）之間嘅分數差距（原始分尺 ability_score_raw）。"""
    hkjc_dim, hkjc_mm, _hkjc_ren, hkjc_sco = _hkjc_engine()
    top = _unwrap_pa(pa_top)
    win = _unwrap_pa(pa_win)

    top_raw = float(top.get("ability_score_raw") if top.get("ability_score_raw") is not None else top.get("ability_score", 60.0))
    win_raw = float(win.get("ability_score_raw") if win.get("ability_score_raw") is not None else win.get("ability_score", 60.0))
    total_gap = top_raw - win_raw

    top_off = _float_or_none(top.get("official_ranking_score", top.get("ability_score")))
    win_off = _float_or_none(win.get("official_ranking_score", win.get("ability_score")))
    official_gap = (top_off - win_off) if (top_off is not None and win_off is not None) else None

    top_debut = _hkjc_is_debut(top)
    win_debut = _hkjc_is_debut(win)

    valid_top, top_feats = _hkjc_version_guard(top, top_debut, hkjc_mm, hkjc_sco)
    valid_win, win_feats = _hkjc_version_guard(win, win_debut, hkjc_mm, hkjc_sco)
    leaf_level_valid = valid_top and valid_win

    w_base_top = hkjc_sco.DEBUT_MATRIX_WEIGHTS if top_debut else hkjc_sco.MATRIX_WEIGHTS
    w_base_win = hkjc_sco.DEBUT_MATRIX_WEIGHTS if win_debut else hkjc_sco.MATRIX_WEIGHTS
    w_cent = hkjc_sco.CENTRED_MATRIX_WEIGHTS
    f_top = hkjc_mm.DEBUT_MATRIX_FORMULAS if top_debut else hkjc_mm.MATRIX_FORMULAS
    f_win = hkjc_mm.DEBUT_MATRIX_FORMULAS if win_debut else hkjc_mm.MATRIX_FORMULAS

    top_matrix = top.get("matrix_scores") or {}
    win_matrix = win.get("matrix_scores") or {}

    parts: list[dict[str, Any]] = []
    leaf_rounding: dict[str, float] = {}

    snap_top, snap_win = _snapshot_weights(top), _snapshot_weights(win)
    weights_source = "snapshot" if snap_top and snap_win else "engine"
    for dim_key in hkjc_dim.all_keys():
        wt = float(w_base_top.get(dim_key, 0.0)) + (0.0 if top_debut else float(w_cent.get(dim_key, 0.0)))
        ww = float(w_base_win.get(dim_key, 0.0)) + (0.0 if win_debut else float(w_cent.get(dim_key, 0.0)))
        if weights_source == "snapshot":
            wt = snap_top.get(dim_key, 0.0)
            ww = snap_win.get(dim_key, 0.0)
        if wt == 0.0 and ww == 0.0:
            continue
        dim_top = float(top_matrix.get(dim_key, 60.0))
        dim_win = float(win_matrix.get(dim_key, 60.0))
        # 因 MATRIX_WEIGHTS 同 DEBUT_MATRIX_WEIGHTS 總和都係 1.0，全場置中 (dim - 60)
        # 加總等價於 w_top*dim_top - w_win*dim_win，而單維度喺 60 分時剛好歸零。
        dim_contrib = wt * (dim_top - 60.0) - ww * (dim_win - 60.0)
        parts.append({
            "kind": "dimension",
            "key": dim_key,
            "dimension": dim_key,
            "contribution": dim_contrib,
            "top_value": dim_top,
            "win_value": dim_win,
            "top_evidence": None,
            "win_evidence": None,
        })
        if leaf_level_valid:
            leaf_map_top = dict(f_top.get(dim_key, ()))
            leaf_map_win = dict(f_win.get(dim_key, ()))
            leaf_keys = list(dict.fromkeys([*leaf_map_top.keys(), *leaf_map_win.keys()]))
            leaf_sum = 0.0
            for lk in leaf_keys:
                lw_t = float(leaf_map_top.get(lk, 0.0))
                lw_w = float(leaf_map_win.get(lk, 0.0))
                if lk == "distance_fit_score":
                    tv = float(top_feats.get(lk, 60.0))
                    wv = float(win_feats.get(lk, 60.0))
                else:
                    tv = hkjc_sco.clip_score(top_feats.get(lk, 60.0))
                    wv = hkjc_sco.clip_score(win_feats.get(lk, 60.0))
                lc = wt * lw_t * (tv - 60.0) - ww * lw_w * (wv - 60.0)
                leaf_sum += lc
                parts.append({
                    "kind": "leaf",
                    "key": lk,
                    "dimension": dim_key,
                    "contribution": lc,
                    "top_value": tv,
                    "win_value": wv,
                    "top_evidence": _leaf_evidence(top, lk, tv, has_evidence_state=False),
                    "win_evidence": _leaf_evidence(win, lk, wv, has_evidence_state=False),
                })
            if dim_key == "race_shape":
                # 全場走位分封頂（median ± 10）會原地改 matrix_scores["race_shape"]，leaf 仲係未封頂嘅值：
                # 封頂差額獨立列一項，唔好收埋喺 leaf_rounding 入面（Hydrogen 2026-11-27）
                def _cap(pa: dict[str, Any]) -> float:
                    rsr = pa.get("race_shape_robustness")
                    if isinstance(rsr, dict) and rsr.get("applied") and rsr.get("base_race_shape") is not None:
                        return float(pa["matrix_scores"].get("race_shape", 60.0)) - float(rsr["base_race_shape"])
                    return 0.0
                cap_c = wt * _cap(top) - ww * _cap(win)
                if abs(cap_c) > 1e-12:
                    leaf_sum += cap_c
                    parts.append({"kind": "leaf", "key": "race_shape_robustness", "label": "走位分全場封頂",
                                  "dimension": dim_key, "contribution": cap_c, "top_value": _cap(top),
                                  "win_value": _cap(win), "top_evidence": None, "win_evidence": None})
            leaf_rounding[dim_key] = dim_contrib - leaf_sum

    top_adj = _hkjc_adjustments_map(top)
    win_adj = _hkjc_adjustments_map(win)
    all_adj_keys = list(dict.fromkeys([*top_adj.keys(), *win_adj.keys()]))
    for ak in all_adj_keys:
        tv = float(top_adj.get(ak, 0.0))
        wv = float(win_adj.get(ak, 0.0))
        contrib = tv - wv
        if abs(contrib) > 1e-12 or abs(tv) > 1e-12 or abs(wv) > 1e-12:
            parts.append({
                "kind": "adjustment",
                "key": ak,
                "dimension": None,
                "contribution": contrib,
                "top_value": tv,
                "win_value": wv,
                "top_evidence": None,
                "win_evidence": None,
            })

    thin_top = float(top_adj.get("thin_evidence", 0.0))
    thin_win = float(win_adj.get("thin_evidence", 0.0))
    nonlinear = bool(
        abs(thin_top) > 1e-9
        or abs(thin_win) > 1e-9
        or top.get("thin_evidence")
        or win.get("thin_evidence")
    )

    extra: dict[str, Any] = {
        "top_debut": top_debut,
        "win_debut": win_debut,
    }
    if field_pas:
        raws = [_float_or_none(_unwrap_pa(p).get("ability_score_raw")) for p in field_pas]
        valid_raws = [r for r in raws if r is not None]
        if valid_raws:
            extra["field_mean_raw"] = sum(valid_raws) / len(valid_raws)

    return _finalize_decomposition(
        parts=parts,
        total_gap=total_gap,
        official_gap=official_gap,
        leaf_rounding=leaf_rounding,
        leaf_level_valid=leaf_level_valid,
        nonlinear=nonlinear,
        swap=None,
        extra=dict(extra, weights_source=weights_source),
    )


# ---------------------------------------------------------------- Counterfactual & Ledger

def _runner_model_score(platform: str, pa: dict[str, Any]) -> float:
    pa = _unwrap_pa(pa)
    if platform == "au":
        val = pa.get("final_rank_score") if pa.get("final_rank_score") is not None else pa.get("ability_score")
    else:
        val = pa.get("ability_score_raw") if pa.get("ability_score_raw") is not None else pa.get("ability_score")
    f = _float_or_none(val)
    return 60.0 if f is None else f


def _decompose_pair(
    platform: str,
    pa_above: dict[str, Any],
    pa_below: dict[str, Any],
    *,
    logic: dict[str, Any] | None = None,
    field_pas: list[dict[str, Any]] | None = None,
    above_rank: int | None = None,
    above_no: int | None = None,
    below_no: int | None = None,
) -> dict[str, Any]:
    if platform == "au":
        dtrace = None
        if isinstance(logic, dict) and above_rank is not None and above_rank <= 2:
            raw_dt = (logic.get("python_auto_verdict") or {}).get("decision_trace")
            if isinstance(raw_dt, dict) and raw_dt.get("changed"):
                ts = raw_dt.get("thin_evidence_swap") or {}
                involved = {_int_or_none(ts.get("demoted")), _int_or_none(ts.get("promoted"))}
                if not ts or above_no in involved or below_no in involved:
                    dtrace = raw_dt
        return decompose_au(pa_above, pa_below, decision_trace=dtrace)
    return decompose_hkjc(pa_above, pa_below, field_pas)


def _attach_labels(decomp: dict[str, Any], labels: dict[str, str]) -> None:
    for key in ("parts", "top_reasons", "against", "weak_evidence_reasons"):
        for p in decomp.get(key) or []:
            p.setdefault("label", labels.get(p.get("key"), p.get("key")))


def counterfactual(
    platform: str,
    pa_below: dict[str, Any],
    target_score: float,
    decomposition: dict[str, Any] | None = None,
    *,
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """反事實單項追分：固定其他輸入，淨改落後馬邊一個 leaf 先夠將總分推上 target_score。"""
    below = _unwrap_pa(pa_below)
    below_score = _runner_model_score(platform, below)
    target = float(target_score)
    gap_to_target = target - below_score
    approx = platform == "hkjc"

    leaf_level_valid = True if decomposition is None else bool(decomposition.get("leaf_level_valid", True))
    if not leaf_level_valid:
        return {
            "feasible": False,
            "leaf_level_valid": False,
            "target_score": target,
            "below_score": below_score,
            "gap_to_target": gap_to_target,
            "approx": approx,
            "candidates": [],
            "top_feasible": [],
            "cheapest_is_weak_evidence": False,
        }

    label_map = labels if labels is not None else _labels(platform)
    snap_w = _snapshot_weights(below)
    candidates: list[dict[str, Any]] = []

    if platform == "au":
        au_dim, au_mm, _au_ren, au_sco = _au_engine()
        feats = au_mm.with_form_quality(below.get("feature_scores") or {})
        dim_keys = list(dict.fromkeys([*snap_w, *au_dim.MATRIX_WEIGHTS])) if snap_w else list(au_dim.MATRIX_WEIGHTS)
        for dim_key in dim_keys:
            dim_w = float(snap_w.get(dim_key, 0.0)) if snap_w else float(au_dim.MATRIX_WEIGHTS.get(dim_key, 0.0))
            if dim_w <= 1e-12:
                continue
            components = au_dim.MATRIX_FORMULAS.get(dim_key, ())
            if not components:
                continue
            dim_raw = 60.0 + sum((au_sco.clip_score(feats.get(n, 60.0)) - 60.0) * float(w) for n, w in components)
            for leaf_key, leaf_w in components:
                lw = float(leaf_w)
                k = dim_w * lw
                if k <= 1e-12:
                    continue
                cur_val = au_sco.clip_score(feats.get(leaf_key, 60.0))
                delta = ((target - below_score + 1e-6) / k) if below_score <= target else 0.0
                needed_val = cur_val + delta
                new_dim_raw = dim_raw + lw * delta
                if needed_val < -1e-9 or needed_val > 100.0 + 1e-9 or (delta > 0 and needed_val > 100.0):
                    is_feasible, reason = False, "leaf_out_of_range"
                elif new_dim_raw < -1e-9 or new_dim_raw > 100.0 + 1e-9 or (delta > 0 and new_dim_raw > 100.0):
                    is_feasible, reason = False, "dimension_clipped"
                else:
                    is_feasible, reason = True, None
                ev = _leaf_evidence(below, leaf_key, cur_val, has_evidence_state=True)
                candidates.append({
                    "key": leaf_key,
                    "label": label_map.get(leaf_key, leaf_key),
                    "dimension": dim_key,
                    "coefficient": k,
                    "current_value": cur_val,
                    "needed_value": needed_val,
                    "delta": delta,
                    "feasible": is_feasible,
                    "infeasible_reason": reason,
                    "current_evidence": ev,
                })
    else:
        hkjc_dim, hkjc_mm, _hkjc_ren, hkjc_sco = _hkjc_engine()
        below_debut = _hkjc_is_debut(below)
        feats = _hkjc_all_features(below, hkjc_sco)
        w_base = hkjc_sco.DEBUT_MATRIX_WEIGHTS if below_debut else hkjc_sco.MATRIX_WEIGHTS
        w_cent = hkjc_sco.CENTRED_MATRIX_WEIGHTS
        formulas = hkjc_mm.DEBUT_MATRIX_FORMULAS if below_debut else hkjc_mm.MATRIX_FORMULAS
        for dim_key in hkjc_dim.all_keys():
            dim_w = (
                float(snap_w.get(dim_key, 0.0))
                if snap_w
                else (float(w_base.get(dim_key, 0.0)) + (0.0 if below_debut else float(w_cent.get(dim_key, 0.0))))
            )
            if dim_w <= 1e-12:
                continue
            components = formulas.get(dim_key, ())
            if not components:
                continue
            dim_raw = sum(
                (float(feats.get(n, 60.0)) if n == "distance_fit_score" else hkjc_sco.clip_score(feats.get(n, 60.0)))
                * float(w)
                for n, w in components
            )
            for leaf_key, leaf_w in components:
                lw = float(leaf_w)
                k = dim_w * lw
                if k <= 1e-12:
                    continue
                cur_val = (
                    float(feats.get(leaf_key, 60.0))
                    if leaf_key == "distance_fit_score"
                    else hkjc_sco.clip_score(feats.get(leaf_key, 60.0))
                )
                delta = ((target - below_score + 1e-6) / k) if below_score <= target else 0.0
                needed_val = cur_val + delta
                new_dim_raw = dim_raw + lw * delta
                if needed_val < -1e-9 or needed_val > 100.0 + 1e-9 or (delta > 0 and needed_val > 100.0):
                    is_feasible, reason = False, "leaf_out_of_range"
                elif new_dim_raw < -1e-9 or new_dim_raw > 100.0 + 1e-9 or (delta > 0 and new_dim_raw > 100.0):
                    is_feasible, reason = False, "dimension_clipped"
                elif dim_key == "race_shape":
                    # 走位分會再被全場封頂（場內中位數 ±10），線性估算會話「可行」但實際分數唔郁（Sol 2026-11-29）→ 唔當可行
                    is_feasible, reason = False, "field_capped_race_shape"
                else:
                    is_feasible, reason = True, None
                ev = _leaf_evidence(below, leaf_key, cur_val, has_evidence_state=False)
                candidates.append({
                    "key": leaf_key,
                    "label": label_map.get(leaf_key, leaf_key),
                    "dimension": dim_key,
                    "coefficient": k,
                    "current_value": cur_val,
                    "needed_value": needed_val,
                    "delta": delta,
                    "feasible": is_feasible,
                    "infeasible_reason": reason,
                    "current_evidence": ev,
                })

    candidates.sort(key=lambda c: (not c["feasible"], abs(c["delta"]), c["key"]))
    top_feasible = [c for c in candidates if c["feasible"]][:3]
    cheapest_weak = bool(top_feasible and _ev_is_weak(top_feasible[0]["current_evidence"]))
    return {
        "feasible": bool(top_feasible),
        "leaf_level_valid": True,
        "target_score": target,
        "below_score": below_score,
        "gap_to_target": gap_to_target,
        "approx": approx,
        "candidates": candidates,
        "top_feasible": top_feasible,
        "cheapest_is_weak_evidence": cheapest_weak,
    }


def _logic_ranks(platform: str, race_logic: dict[str, Any], horses: dict[int, dict[str, Any]]) -> dict[int, int]:
    """由 Race_X_Logic.json 還原模型先後次序（優先讀 python_auto.rank，否則用 verdict / 正式分）。"""
    verdict_order: dict[int, int] = {}
    ranking = ((race_logic.get("python_auto_verdict") or {}).get("ranking")) or []
    for idx, item in enumerate(ranking, start=1):
        if isinstance(item, dict):
            hno = _int_or_none(item.get("horse_number") or item.get("horse_no"))
            if hno is not None:
                verdict_order[hno] = idx

    items: list[tuple[int, int, float, int]] = []
    for hno, h in horses.items():
        pa = h.get("python_auto")
        if not isinstance(pa, dict):
            continue
        rk = _int_or_none(pa.get("rank"))
        rk_key = rk if (rk is not None and 0 < rk < 999) else 999999
        v_key = verdict_order.get(hno, 999999)
        if platform == "au":
            sc = _runner_model_score(platform, pa)
        else:
            off = _float_or_none(pa.get("official_ranking_score", pa.get("ability_score")))
            sc = off if off is not None else _runner_model_score(platform, pa)
        items.append((rk_key, v_key, -sc, hno))

    items.sort()
    return {hno: idx for idx, (_rk, _vk, _sc, hno) in enumerate(items, start=1)}


def _merge_ledger(dst: dict[str, Any], src: dict[str, Any]) -> None:
    dst["pairs"] += int(src.get("pairs") or 0)
    dst["right"] += int(src.get("right") or 0)
    dst_comps = dst.setdefault("components", {})
    for key, s_comp in (src.get("components") or {}).items():
        d_comp = dst_comps.get(key)
        if d_comp is None:
            dst_comps[key] = dict(s_comp)
        else:
            for field in (
                "helped_right",
                "helped_wrong",
                "against_right",
                "against_wrong",
                "decisive_right",
                "decisive_wrong",
            ):
                d_comp[field] += int(s_comp.get(field) or 0)


def component_ledger(
    platform: str,
    race_logic: dict[str, Any],
    race_results: Any,
    *,
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """統計單場所有有效完賽馬對（排除平頭同未完賽）嘅部件排啱／排錯分母帳本。"""
    started = _started_rows(race_results)
    pos_by_horse: dict[int, int] = {}
    for r in started:
        hno = _int_or_none(r.get("horse_no"))
        pos = _int_or_none(r.get("placing"))
        if hno is not None and pos is not None and 1 <= pos < 99:
            pos_by_horse[hno] = pos

    horses = _horses_by_no(race_logic or {})
    pa_by_horse: dict[int, dict[str, Any]] = {
        hno: h["python_auto"]
        for hno, h in horses.items()
        if hno in pos_by_horse and isinstance(h.get("python_auto"), dict)
    }
    if len(pa_by_horse) < 2:
        return _empty_ledger()

    ranks = _logic_ranks(platform, race_logic or {}, horses)
    eligible = sorted(hno for hno in pa_by_horse if hno in ranks)
    label_map = labels if labels is not None else _labels(platform)
    field_pas = (
        [h["python_auto"] for h in horses.values() if isinstance(h.get("python_auto"), dict)]
        if platform == "hkjc"
        else None
    )

    pairs = 0
    right_count = 0
    components: dict[str, dict[str, Any]] = {}

    for h1, h2 in combinations(eligible, 2):
        if pos_by_horse[h1] == pos_by_horse[h2]:
            continue  # 同場平頭名次：呢一對唔計
        a_no, b_no = (h1, h2) if ranks[h1] < ranks[h2] else (h2, h1)
        right = pos_by_horse[a_no] < pos_by_horse[b_no]
        pairs += 1
        if right:
            right_count += 1

        decomp = _decompose_pair(
            platform,
            pa_by_horse[a_no],
            pa_by_horse[b_no],
            logic=race_logic,
            field_pas=field_pas,
            above_rank=ranks[a_no],
            above_no=a_no,
            below_no=b_no,
        )
        total_gap = float(decomp["total_gap"])
        seen_in_pair: set[str] = set()
        for p in decomp.get("parts") or []:
            c_k = float(p.get("contribution") or 0.0)
            if abs(c_k) <= 1e-9:
                continue
            key = str(p["key"])
            if key in seen_in_pair:
                continue
            seen_in_pair.add(key)
            entry = components.get(key)
            if entry is None:
                entry = {
                    "label": p.get("label") or label_map.get(key, key),
                    "kind": p.get("kind"),
                    "helped_right": 0,
                    "helped_wrong": 0,
                    "against_right": 0,
                    "against_wrong": 0,
                    "decisive_right": 0,
                    "decisive_wrong": 0,
                }
                components[key] = entry
            if c_k > 1e-9:
                if right:
                    entry["helped_right"] += 1
                    if total_gap >= 0.0 and c_k > total_gap:
                        entry["decisive_right"] += 1
                else:
                    entry["helped_wrong"] += 1
                    if total_gap >= 0.0 and c_k > total_gap:
                        entry["decisive_wrong"] += 1
            elif c_k < -1e-9:
                if right:
                    entry["against_right"] += 1
                else:
                    entry["against_wrong"] += 1

    return {
        "pairs": pairs,
        "right": right_count,
        "components": components,
    }


def _iter_day_meetings(platform: str, day: str, root: Path | str | None = None) -> list[Path]:
    import model_probability as M

    data_root = Path(root) if root is not None else M.default_root(platform)
    out: list[Path] = []
    for m in sorted(M.meeting_list(platform, data_root), key=lambda p: p.name):
        if m.name[:10] != day:
            continue
        try:   # 已知無效嘅 live 紀錄（例如 2026-10-07 跑馬地）一律剔走，同 model_probability 一樣（Hydrogen 2026-11-27）
            from live_record_exclusions import is_excluded
            if is_excluded(platform, m.name):
                continue
        except ImportError:
            pass
        out.append(m)
    return out


def _open_meeting_prerace(platform: str, meeting_dir: Path) -> tuple[str | None, dict[Any, Any] | None, Path | None]:
    from sealed_snapshot import SealedSnapshot, SnapshotCorrupt
    from wongchoi_paths import SnapshotArchiveOffline

    core = _core()
    results_file = (
        (sorted(meeting_dir.glob("*全日賽果.json")) or [None])[0]
        if platform == "hkjc"
        else core.find_existing_results_file(platform, meeting_dir)
    )
    if not results_file:
        return "no_results", None, None

    results = core.load_structured_results(platform, Path(results_file))
    try:
        snapshot, _created, cutoff = core.select_prerace_snapshot(meeting_dir, platform)
        if snapshot is not None:
            SealedSnapshot(snapshot).verify()
    except SnapshotArchiveOffline:
        return "offline", results, None
    except SnapshotCorrupt as exc:
        return f"封存快照壞咗：{exc}", results, None
    if cutoff is None:
        return "缺開跑時間", results, None
    if snapshot is None:
        from post_review import snapshot_reason
        try:
            diagnosis = snapshot_reason(meeting_dir, core, cutoff)
        except SnapshotArchiveOffline:
            return "offline", results, None
        except SnapshotCorrupt as exc:
            return f"封存快照壞咗：{exc}", results, None
        return diagnosis['reason'], results, None
    return None, results, Path(snapshot)


def ledger_day(platform: str, day: str, root: Path | str | None = None) -> dict[str, Any]:
    """跨日彙總所有場次嘅部件排啱／排錯分母帳本（遵守 live_record_exclusions，只讀賽前快照）。"""
    day_ledger = _empty_ledger()
    labels = _labels(platform)
    for m in _iter_day_meetings(platform, day, root):
        reason, results, snapshot_dir = _open_meeting_prerace(platform, m)
        if reason or results is None or snapshot_dir is None:
            continue
        for race_key in sorted(results, key=_race_sort_key):
            race_num = _int_or_none(race_key)
            if race_num is None:
                continue
            logic = _load_logic_race(snapshot_dir, race_num)
            if not logic:
                continue
            _merge_ledger(day_ledger, component_ledger(platform, logic, results[race_key], labels=labels))
    return {
        "version": VERSION,
        "platform": platform,
        "date": day,
        **day_ledger,
    }


# ---------------------------------------------------------------- Meeting / Day IO

def _load_logic_race(snapshot_dir: Path, race_num: int) -> dict[str, Any] | None:
    p = snapshot_dir / f"Race_{race_num}_Logic.json"
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _horses_by_no(logic_data: dict[str, Any]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for key, h in (logic_data.get("horses") or {}).items():
        if not isinstance(h, dict):
            continue
        n = _int_or_none(h.get("horse_number") or key)
        if n is not None:
            out[n] = h
    return out


def _result_lookup(race_res: Any) -> dict[int, dict[str, Any]]:
    raw_rows = race_res.get("results") if isinstance(race_res, dict) else race_res
    out: dict[int, dict[str, Any]] = {}
    for r in raw_rows or []:
        if not isinstance(r, dict):
            continue
        n = _int_or_none(r.get("horse_no"))
        if n is not None:
            out[n] = r
    return out


def _pred_lookup(preds: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    for p in preds or []:
        n = _int_or_none(p.get("horse_no"))
        if n is not None:
            out[n] = p
    return out


def _runner_summary(
    horse_no: int | None,
    *,
    rank: int | None,
    pa: dict[str, Any] | None,
    horse_obj: dict[str, Any] | None,
    pred_row: dict[str, Any] | None,
    res_row: dict[str, Any] | None,
    platform: str,
) -> dict[str, Any]:
    name = (
        (horse_obj or {}).get("horse_name")
        or (pred_row or {}).get("horse_name")
        or (res_row or {}).get("horse_name")
        or (f"#{horse_no}" if horse_no is not None else "未知")
    )
    score = None
    official_score = None
    if pa:
        if platform == "au":
            score = _float_or_none(pa.get("final_rank_score") if pa.get("final_rank_score") is not None else pa.get("ability_score"))
            official_score = _float_or_none(pa.get("ability_score"))
        else:
            score = _float_or_none(pa.get("ability_score_raw") if pa.get("ability_score_raw") is not None else pa.get("ability_score"))
            official_score = _float_or_none(pa.get("official_ranking_score", pa.get("ability_score")))
    sp = _sp_or_none((res_row or {}).get("odds") if (res_row or {}).get("odds") is not None else (res_row or {}).get("sp"))
    pos = _int_or_none((res_row or {}).get("placing"))
    return {
        "no": horse_no,
        "name": str(name).strip(),
        "rank": rank,
        "score": score,
        "official_score": official_score,
        "sp": sp,
        "pos": pos,
    }


def _build_b_cases(
    platform: str,
    raw_cases_b: list[dict[str, Any]],
    counters_b: dict[str, Any],
    *,
    get_logic: Any,
    preds: dict[Any, list[dict[str, Any]]],
    results: dict[Any, Any],
    labels: dict[str, str],
) -> list[dict[str, Any]]:
    detailed: list[dict[str, Any]] = []
    for case in raw_cases_b:
        race_num = int(case["race"])
        logic = get_logic(race_num)
        if not logic:
            counters_b["notes"].append({"race": race_num, "note": "missing_logic_json"})
            continue

        horses = _horses_by_no(logic)
        pred_map = _pred_lookup(preds.get(race_num) or preds.get(str(race_num)) or [])
        res_map = _result_lookup(results.get(race_num) or results.get(str(race_num)) or {})
        field_pas = (
            [h["python_auto"] for h in horses.values() if isinstance(h.get("python_auto"), dict)]
            if platform == "hkjc"
            else None
        )

        r_info = case["remaining_placer"]
        r_no, r_rank = r_info["no"], r_info["rank"]
        r_h = horses.get(r_no)
        pa_r = (r_h or {}).get("python_auto")
        if not isinstance(pa_r, dict):
            counters_b["notes"].append({"race": race_num, "note": "missing_python_auto"})
            continue
        r_summary = _runner_summary(
            r_no, rank=r_rank, pa=pa_r, horse_obj=r_h,
            pred_row=pred_map.get(r_no), res_row=res_map.get(r_no), platform=platform,
        )

        summaries_by_rank: dict[int, dict[str, Any] | None] = {3: None, 4: None}
        detailed_pairs: list[dict[str, Any]] = []
        for pair in case.get("pairs") or []:
            ab_info = pair["above"]
            ab_no, ab_rank = ab_info["no"], ab_info["rank"]
            ab_h = horses.get(ab_no)
            pa_ab = (ab_h or {}).get("python_auto")
            if not isinstance(pa_ab, dict):
                continue
            ab_summary = _runner_summary(
                ab_no, rank=ab_rank, pa=pa_ab, horse_obj=ab_h,
                pred_row=pred_map.get(ab_no), res_row=res_map.get(ab_no), platform=platform,
            )
            if ab_rank in summaries_by_rank:
                summaries_by_rank[ab_rank] = ab_summary
            decomp = _decompose_pair(
                platform, pa_ab, pa_r, logic=logic, field_pas=field_pas,
                above_rank=ab_rank, above_no=ab_no, below_no=r_no,
            )
            _attach_labels(decomp, labels)
            cf = (
                counterfactual(platform, pa_r, ab_summary["score"], decomp, labels=labels)
                if ab_summary.get("score") is not None
                else None
            )
            detailed_pairs.append({
                "above": ab_summary,
                "below": r_summary,
                **decomp,
                "counterfactual": cf,
            })

        if not detailed_pairs:
            counters_b["notes"].append({"race": race_num, "note": "missing_python_auto"})
            continue

        cf_vs_4 = next((p["counterfactual"] for p in detailed_pairs if (p.get("above") or {}).get("rank") == 4), None)
        cf_vs_3 = next((p["counterfactual"] for p in detailed_pairs if (p.get("above") or {}).get("rank") == 3), None)
        detailed.append({
            "race": race_num,
            "field_size": case["field_size"],
            "remaining_placer": r_summary,
            "model_3": summaries_by_rank[3],
            "model_4": summaries_by_rank[4],
            "pairs": detailed_pairs,
            "counterfactual": cf_vs_4,
            "counterfactual_vs_3": cf_vs_3,
        })
    return detailed


def _build_c_cases(
    platform: str,
    raw_cases_c: list[dict[str, Any]],
    counters_c: dict[str, Any],
    *,
    get_logic: Any,
    preds: dict[Any, list[dict[str, Any]]],
    results: dict[Any, Any],
    labels: dict[str, str],
) -> list[dict[str, Any]]:
    detailed: list[dict[str, Any]] = []
    for case in raw_cases_c:
        race_num = int(case["race"])
        logic = get_logic(race_num)
        if not logic:
            counters_c["notes"].append({"race": race_num, "note": "missing_logic_json"})
            continue

        horses = _horses_by_no(logic)
        pred_map = _pred_lookup(preds.get(race_num) or preds.get(str(race_num)) or [])
        res_map = _result_lookup(results.get(race_num) or results.get(str(race_num)) or {})
        field_pas = (
            [h["python_auto"] for h in horses.values() if isinstance(h.get("python_auto"), dict)]
            if platform == "hkjc"
            else None
        )

        ab_no, ab_rank = case["above"]["no"], case["above"]["rank"]
        bl_no, bl_rank = case["below"]["no"], case["below"]["rank"]
        ab_h, bl_h = horses.get(ab_no), horses.get(bl_no)
        pa_ab = (ab_h or {}).get("python_auto")
        pa_bl = (bl_h or {}).get("python_auto")
        if not isinstance(pa_ab, dict) or not isinstance(pa_bl, dict):
            counters_c["notes"].append({"race": race_num, "note": "missing_python_auto"})
            continue

        ab_summary = _runner_summary(
            ab_no, rank=ab_rank, pa=pa_ab, horse_obj=ab_h,
            pred_row=pred_map.get(ab_no), res_row=res_map.get(ab_no), platform=platform,
        )
        bl_summary = _runner_summary(
            bl_no, rank=bl_rank, pa=pa_bl, horse_obj=bl_h,
            pred_row=pred_map.get(bl_no), res_row=res_map.get(bl_no), platform=platform,
        )
        m4_no = case.get("model_4_no")
        m4_h = horses.get(m4_no) if m4_no is not None else None
        pa_m4 = (m4_h or {}).get("python_auto")
        m4_summary = (
            _runner_summary(
                m4_no, rank=4, pa=pa_m4 if isinstance(pa_m4, dict) else None, horse_obj=m4_h,
                pred_row=pred_map.get(m4_no), res_row=res_map.get(m4_no), platform=platform,
            )
            if m4_no is not None
            else None
        )

        decomp = _decompose_pair(
            platform, pa_ab, pa_bl, logic=logic, field_pas=field_pas,
            above_rank=ab_rank, above_no=ab_no, below_no=bl_no,
        )
        _attach_labels(decomp, labels)
        target_score = (
            m4_summary["score"]
            if m4_summary and m4_summary.get("score") is not None
            else ab_summary.get("score")
        )
        cf = (
            counterfactual(platform, pa_bl, target_score, decomp, labels=labels)
            if target_score is not None
            else None
        )
        detailed.append({
            "race": race_num,
            "field_size": case["field_size"],
            "above": ab_summary,
            "below": bl_summary,
            "model_4": m4_summary,
            **decomp,
            "counterfactual": cf,
        })
    return detailed


def autopsy_meeting(platform: str, meeting_dir: Path | str) -> dict[str, Any]:
    """對單個賽日場次執行 Case A / B / C 逐對拆解同部件分母帳本（只讀賽前快照）。"""
    meeting_dir = Path(meeting_dir)
    reason, results, snapshot_dir = _open_meeting_prerace(platform, meeting_dir)
    if reason or results is None or snapshot_dir is None:
        return {
            "meeting": meeting_dir.name,
            "reason": reason or "no_snapshot",
            "counters": _empty_counters(),
            "cases": [],
            "case_b": {"counters": _empty_b_counters(), "cases": []},
            "case_c": {"counters": _empty_c_counters(), "cases": []},
            "component_ledger": _empty_ledger(),
        }

    core = _core()
    preds = core.official_prediction_rows(snapshot_dir, platform)   # 賽後剖析跟已發佈排名
    labels = _labels(platform)

    logic_cache: dict[int, dict[str, Any] | None] = {}

    def _get_logic(race_num: int) -> dict[str, Any] | None:
        if race_num not in logic_cache:
            logic_cache[race_num] = _load_logic_race(snapshot_dir, race_num)
        return logic_cache[race_num]

    raw_cases, counters = select_case_a(preds, results)
    detailed_cases: list[dict[str, Any]] = []
    for case in raw_cases:
        race_num = int(case["race"])
        logic = _get_logic(race_num)
        if not logic:
            counters["notes"].append({"race": race_num, "note": "missing_logic_json"})
            continue

        horses = _horses_by_no(logic)
        top_no = case["top_pick_no"]
        win_no = case["winner_no"]
        top_h = horses.get(top_no) if top_no is not None else None
        win_h = horses.get(win_no)
        pa_top = (top_h or {}).get("python_auto")
        pa_win = (win_h or {}).get("python_auto")
        if not isinstance(pa_top, dict) or not isinstance(pa_win, dict):
            counters["notes"].append({"race": race_num, "note": "missing_python_auto"})
            continue

        if platform == "au":
            dtrace = (logic.get("python_auto_verdict") or {}).get("decision_trace")
            decomp = decompose_au(pa_top, pa_win, decision_trace=dtrace)
        else:
            field_pas = [
                h["python_auto"] for h in horses.values()
                if isinstance(h.get("python_auto"), dict)
            ]
            decomp = decompose_hkjc(pa_top, pa_win, field_pas)

        pred_map = _pred_lookup(preds.get(race_num) or preds.get(str(race_num)) or [])
        res_map = _result_lookup(results.get(race_num) or results.get(str(race_num)) or {})

        top_summary = _runner_summary(
            top_no, rank=1, pa=pa_top, horse_obj=top_h,
            pred_row=pred_map.get(top_no), res_row=res_map.get(top_no), platform=platform,
        )
        win_summary = _runner_summary(
            win_no, rank=2, pa=pa_win, horse_obj=win_h,
            pred_row=pred_map.get(win_no), res_row=res_map.get(win_no), platform=platform,
        )

        detailed_cases.append({
            "race": race_num,
            "field_size": case["field_size"],
            "fav_tied": case["fav_tied"],
            "top_pick": top_summary,
            "winner": win_summary,
            **decomp,
        })

    raw_cases_b, counters_b = select_case_b(preds, results)
    detailed_cases_b = _build_b_cases(
        platform, raw_cases_b, counters_b,
        get_logic=_get_logic, preds=preds, results=results, labels=labels,
    )

    raw_cases_c, counters_c = select_case_c(preds, results)
    detailed_cases_c = _build_c_cases(
        platform, raw_cases_c, counters_c,
        get_logic=_get_logic, preds=preds, results=results, labels=labels,
    )

    meeting_ledger = _empty_ledger()
    for race_key in sorted(results, key=_race_sort_key):
        race_num = _int_or_none(race_key)
        if race_num is None:
            continue
        logic = _get_logic(race_num)
        if logic:
            _merge_ledger(meeting_ledger, component_ledger(platform, logic, results[race_key], labels=labels))

    return {
        "meeting": meeting_dir.name,
        "reason": None,
        "counters": counters,
        "cases": detailed_cases,
        "case_b": {"counters": counters_b, "cases": detailed_cases_b},
        "case_c": {"counters": counters_c, "cases": detailed_cases_c},
        "component_ledger": meeting_ledger,
    }


def autopsy_day(platform: str, day: str, root: Path | str | None = None) -> dict[str, Any]:
    """對指定日期所有場次執行 Case A / B / C 逐對拆解同部件分母帳本。"""
    meetings_out: list[dict[str, Any]] = []
    total_counters = _empty_counters()
    all_cases: list[dict[str, Any]] = []

    total_b_counters = _empty_b_counters()
    all_b_cases: list[dict[str, Any]] = []

    total_c_counters = _empty_c_counters()
    all_c_cases: list[dict[str, Any]] = []

    total_ledger = _empty_ledger()

    for m in _iter_day_meetings(platform, day, root):
        res = autopsy_meeting(platform, m)
        meetings_out.append(res)
        c = res["counters"]
        for k in ("races_with_results", "fav_won", "fav_won_rank1", "fav_won_rank2", "fav_won_rank3plus", "sp_missing"):
            total_counters[k] += int(c.get(k) or 0)
        for r in c.get("dead_heat") or []:
            total_counters["dead_heat"].append({"meeting": res["meeting"], "race": r})
        for n in c.get("notes") or []:
            total_counters["notes"].append({"meeting": res["meeting"], **n})
        for case in res["cases"]:
            all_cases.append({"meeting": res["meeting"], **case})

        cb_wrap = res.get("case_b") or {}
        cb = cb_wrap.get("counters") or {}
        for k in ("b_races", "b_top2_placed", "b_third_rank3", "b_third_rank4", "b_third_rank5plus", "b_third_unranked"):
            total_b_counters[k] += int(cb.get(k) or 0)
        for r in cb.get("dead_heat") or []:
            total_b_counters["dead_heat"].append({"meeting": res["meeting"], "race": r})
        for n in cb.get("notes") or []:
            total_b_counters["notes"].append({"meeting": res["meeting"], **n})
        for case in cb_wrap.get("cases") or []:
            all_b_cases.append({"meeting": res["meeting"], **case})

        cc_wrap = res.get("case_c") or {}
        cc = cc_wrap.get("counters") or {}
        for k in ("c_races", "c_longshot_placers", "c_in_top4", "c_missed", "c_missed_unranked"):
            total_c_counters[k] += int(cc.get(k) or 0)
        for n in cc.get("notes") or []:
            total_c_counters["notes"].append({"meeting": res["meeting"], **n})
        for case in cc_wrap.get("cases") or []:
            all_c_cases.append({"meeting": res["meeting"], **case})

        _merge_ledger(total_ledger, res.get("component_ledger") or {})

    labels = _labels(platform)
    for case in all_cases:
        _attach_labels(case, labels)
    for case in all_b_cases:
        for pair in case.get("pairs") or []:
            _attach_labels(pair, labels)
    for case in all_c_cases:
        _attach_labels(case, labels)

    return {
        "version": VERSION,
        "platform": platform,
        "date": day,
        "counters": total_counters,
        "meetings": meetings_out,
        "cases": all_cases,
        "case_b": {"counters": total_b_counters, "cases": all_b_cases},
        "case_c": {"counters": total_c_counters, "cases": all_c_cases},
        "component_ledger": total_ledger,
    }


# ---------------------------------------------------------------- Markdown rendering

def _venue_label(meeting_name: str) -> str:
    if not meeting_name:
        return "未知場地"
    s = re.sub(r"^\d{4}-\d{2}-\d{2}[_\s]*", "", meeting_name).strip()
    s = re.sub(r"\s+Race\s+\d+(?:-\d+)?$", "", s, flags=re.IGNORECASE).strip()
    return s or meeting_name


def _fmt_sp(sp: Any) -> str:
    f = _sp_or_none(sp)
    if f is None:
        return "缺"
    return f"{f:.2f}".rstrip("0").rstrip(".") if f >= 10 else f"{f:.2f}"


def _fmt_part(p: dict[str, Any], labels: dict[str, str]) -> str:
    name = labels.get(p["key"], p["key"])
    return f"{name} {p['contribution']:+.2f}"


def _fmt_weak_part(
    p: dict[str, Any],
    labels: dict[str, str],
    *,
    top_label: str = "首選",
    win_label: str = "大熱",
) -> str:
    name = labels.get(p["key"], p["key"])
    tags = []
    for who, ev in ((top_label, p.get("top_evidence")), (win_label, p.get("win_evidence"))):
        if _ev_is_weak(ev):
            if ev.get("default_60"):
                tags.append(f"{who}預設60")
            else:
                tags.append(f"{who}{ev.get('state') or '缺資料'}")
    suffix = f"（{'、'.join(tags)}）" if tags else ""
    return f"{name} {p['contribution']:+.2f}{suffix}"


def _fmt_flags(case: dict[str, Any], *, include_fav_tied: bool = False) -> str:
    flags: list[str] = []
    if include_fav_tied and case.get("fav_tied"):
        flags.append("並列大熱")
    swap = case.get("swap")
    if isinstance(swap, dict) and swap.get("changed"):
        ts = swap.get("thin_evidence_swap") or {}
        if ts:
            flags.append(f"⚠️ 安全欄對調（原首選 #{ts.get('demoted')} 有 {ts.get('default_leaf_count')} 個預設 60，同 #{ts.get('promoted')} 互換）")
        else:
            flags.append(f"⚠️ 排名曾對調（{swap.get('reason') or 'decision_trace'}）")
    if case.get("nonlinear"):
        flags.append("⚠️ 含薄證據乘數收窄（非線性）")
    if not case.get("leaf_level_valid", True):
        flags.append("舊版快照（僅維度層）")
    if case.get("unexplained"):
        flags.append(f"⚠️ 未解釋殘差 {float(case.get('residual', 0.0)):+.2f}")
    return (" [" + "；".join(flags) + "]") if flags else ""


def _fmt_gap(case: dict[str, Any], platform: str) -> str:
    gap_str = f"{float(case['total_gap']):+.2f}"
    if platform == "hkjc" and case.get("official_gap") is not None:
        gap_str += f"（顯示尺 {float(case['official_gap']):+.2f}）"
    return gap_str


def _fmt_counterfactual(cf: dict[str, Any] | None, labels: dict[str, str], *, goal_label: str = "追過") -> str:
    if not isinstance(cf, dict):
        return ""
    if not cf.get("leaf_level_valid", True):
        return "反事實：舊版快照無法拆至 leaf。"
    top_f = cf.get("top_feasible") or []
    approx_txt = "（近似，未計全場置中修正）" if cf.get("approx") else ""
    if not top_f:
        return f"反事實{goal_label}{approx_txt}：單改一個 leaf 追唔到（差 {float(cf.get('gap_to_target') or 0.0):+.2f}）。"
    parts = [
        f"{labels.get(c['key'], c['key'])} {float(c['current_value']):.1f}→{float(c['needed_value']):.1f}（{float(c['delta']):+.1f}）"
        for c in top_f
    ]
    weak_note = " ⚠️ 最平項現屬預設60／弱證據（數據缺口）" if cf.get("cheapest_is_weak_evidence") else ""
    return f"反事實{goal_label}{approx_txt}：{'；'.join(parts)}。{weak_note}"


def _detect_platform(result: dict[str, Any]) -> str:
    if result.get("platform") in ("au", "hkjc"):
        return result["platform"]
    candidates = list(result.get("cases") or [])
    candidates.extend((result.get("case_c") or {}).get("cases") or [])
    for cb in (result.get("case_b") or {}).get("cases") or []:
        candidates.extend(cb.get("pairs") or [])
    for case in candidates:
        if "top_debut" in case or ("nonlinear" in case and case.get("official_gap") != case.get("total_gap")):
            return "hkjc"
        if isinstance(case.get("counterfactual"), dict) and case["counterfactual"].get("approx"):
            return "hkjc"
    return "au"


def render_md(result: dict[str, Any]) -> str:
    """輸出香港粵語 Markdown 逐對拆解報告。"""
    platform = _detect_platform(result)
    labels = _labels(platform)
    plat_title = {"au": "AU", "hkjc": "HKJC"}.get(platform, platform.upper())

    if "meetings" in result:
        title_tail = result.get("date") or ""
        cases = result.get("cases") or []
        skipped = [m for m in result.get("meetings") or [] if m.get("reason")]
        default_meeting = ""
    else:
        title_tail = result.get("meeting") or ""
        cases = [dict(c, meeting=result.get("meeting", "")) for c in (result.get("cases") or [])]
        skipped = [result] if result.get("reason") else []
        default_meeting = result.get("meeting") or ""

    c = result.get("counters") or {}
    dh_count = len(c.get("dead_heat") or [])
    lines = [
        f"# {plat_title} 逐對深入覆盤（Case A：大熱贏但模型排第 2）{title_tail}".strip(),
        "",
        (
            f"統計：有賽果 {c.get('races_with_results', 0)} 場；"
            f"大熱贏 {c.get('fav_won', 0)} 場"
            f"（模型第 1：{c.get('fav_won_rank1', 0)}、"
            f"第 2：{c.get('fav_won_rank2', 0)}、"
            f"第 3+：{c.get('fav_won_rank3plus', 0)}）；"
            f"缺 SP {c.get('sp_missing', 0)} 場；平頭冠軍 {dh_count} 場。"
        ),
        "",
    ]

    for m in skipped:
        lines.append(f"- 略過 {m.get('meeting', '?')}：{m.get('reason')}")
    if skipped:
        lines.append("")

    if not cases:
        lines.append("今期冇符合 Case A（大熱贏但模型排第 2）嘅場次。")
    else:
        for case in cases:
            venue = _venue_label(str(case.get("meeting") or default_meeting))
            top = case.get("top_pick") or {}
            win = case.get("winner") or {}
            win_sp = _fmt_sp(win.get("sp"))
            top_sp = _fmt_sp(top.get("sp"))
            top_pos = f"第 {top['pos']}" if top.get("pos") else "無名次"
            gap_str = _fmt_gap(case, platform)

            top_r = "、".join(_fmt_part(p, labels) for p in (case.get("top_reasons") or [])) or "無"
            agn_r = "、".join(_fmt_part(p, labels) for p in (case.get("against") or [])) or "無"
            weak_r = "、".join(_fmt_weak_part(p, labels) for p in (case.get("weak_evidence_reasons") or [])) or "無"
            flag_txt = _fmt_flags(case, include_fav_tied=True)
            block = (
                f"R{case['race']} {venue}：大熱 {win.get('name', '?')}（SP {win_sp}，模型第 2）贏；"
                f"我哋首選 {top.get('name', '?')}（SP {top_sp}，{top_pos}）。"
                f"分差 {gap_str}。拉高首選：{top_r}；幫大熱：{agn_r}；證據薄：{weak_r}。{flag_txt}"
            )
            lines.append(f"- {block}")

    if "case_b" in result:
        cb_wrap = result.get("case_b") or {}
        cb = cb_wrap.get("counters") or {}
        b_cases = cb_wrap.get("cases") or []
        lines.extend([
            "",
            "## 個案 b（≥9 匹頭兩揀上名，第三匹上名馬）",
            "",
            (
                f"統計：≥9 匹有賽果 {cb.get('b_races', 0)} 場；"
                f"頭兩揀都上名 {cb.get('b_top2_placed', 0)} 場"
                f"（第三匹上名馬排第 3：{cb.get('b_third_rank3', 0)}、"
                f"第 4：{cb.get('b_third_rank4', 0)}、"
                f"第 5+：{cb.get('b_third_rank5plus', 0)}；"
                f"平頭：{len(cb.get('dead_heat') or [])} 場）。"
            ),
            "",
        ])
        if not b_cases:
            lines.append("今期冇符合個案 b（≥9 匹頭兩揀上名而第三匹上名馬排第 5 或之後）嘅場次。")
        else:
            for case in b_cases:
                venue = _venue_label(str(case.get("meeting") or default_meeting))
                rp = case.get("remaining_placer") or {}
                lines.append(
                    f"- R{case['race']} {venue}（{case['field_size']} 匹）："
                    f"#1、#2 已上名，第三匹上名馬 {rp.get('name', '?')}"
                    f"（第 {rp.get('pos', '?')} 名，SP {_fmt_sp(rp.get('sp'))}，模型第 {rp.get('rank', '?')}）。"
                )
                for pair in case.get("pairs") or []:
                    ab = pair.get("above") or {}
                    ab_pos = f"第 {ab['pos']} 名" if ab.get("pos") else "無名次"
                    gap_str = _fmt_gap(pair, platform)
                    top_r = "、".join(_fmt_part(p, labels) for p in (pair.get("top_reasons") or [])) or "無"
                    agn_r = "、".join(_fmt_part(p, labels) for p in (pair.get("against") or [])) or "無"
                    weak_r = "、".join(
                        _fmt_weak_part(p, labels, top_label=f"#{ab.get('rank', '?')}", win_label="上名馬")
                        for p in (pair.get("weak_evidence_reasons") or [])
                    ) or "無"
                    goal = "（入前四）" if ab.get("rank") == 4 else f"（過 #{ab.get('rank', '?')}）"
                    cf_txt = _fmt_counterfactual(pair.get("counterfactual"), labels, goal_label=goal)
                    flag_txt = _fmt_flags(pair)
                    lines.append(
                        f"  - 對模型 #{ab.get('rank', '?')} {ab.get('name', '?')}（{ab_pos}，SP {_fmt_sp(ab.get('sp'))}）："
                        f"分差 {gap_str}。拉高排前：{top_r}；幫上名馬：{agn_r}；證據薄：{weak_r}。{cf_txt}{flag_txt}"
                    )

    if "case_c" in result:
        cc_wrap = result.get("case_c") or {}
        cc = cc_wrap.get("counters") or {}
        c_cases = cc_wrap.get("cases") or []
        lines.extend([
            "",
            "## 個案 c（冷門上名 SP ≥10）",
            "",
            (
                f"統計：冷門上名 {cc.get('c_longshot_placers', 0)} 匹"
                f"（入模型前四：{cc.get('c_in_top4', 0)}、漏出前四：{cc.get('c_missed', 0)}）。"
            ),
            "",
        ])
        if not c_cases:
            lines.append("今期冇符合個案 c（冷門上名漏出模型前四）嘅場次。")
        else:
            for case in c_cases:
                venue = _venue_label(str(case.get("meeting") or default_meeting))
                ab = case.get("above") or {}
                bl = case.get("below") or {}
                ab_pos = f"第 {ab['pos']} 名" if ab.get("pos") else "無名次"
                gap_str = _fmt_gap(case, platform)
                top_r = "、".join(_fmt_part(p, labels) for p in (case.get("top_reasons") or [])) or "無"
                agn_r = "、".join(_fmt_part(p, labels) for p in (case.get("against") or [])) or "無"
                weak_r = "、".join(
                    _fmt_weak_part(p, labels, top_label="守門員", win_label="冷門")
                    for p in (case.get("weak_evidence_reasons") or [])
                ) or "無"
                cf_txt = _fmt_counterfactual(case.get("counterfactual"), labels, goal_label="（入前四）")
                flag_txt = _fmt_flags(case)
                lines.append(
                    f"- R{case['race']} {venue}（{case['field_size']} 匹）："
                    f"冷門 {bl.get('name', '?')}（SP {_fmt_sp(bl.get('sp'))}，第 {bl.get('pos', '?')} 名，模型第 {bl.get('rank', '?')}）漏出前四；"
                    f"守門員 #{ab.get('rank', '?')} {ab.get('name', '?')}（SP {_fmt_sp(ab.get('sp'))}，{ab_pos}）。"
                    f"分差 {gap_str}。拉高守門員：{top_r}；幫冷門：{agn_r}；證據薄：{weak_r}。{cf_txt}{flag_txt}"
                )

    if "component_ledger" in result:
        lg = result.get("component_ledger") or {}
        pairs = int(lg.get("pairs") or 0)
        right = int(lg.get("right") or 0)
        acc_str = f"{(right / pairs * 100):.1f}%" if pairs else "—"
        lines.extend([
            "",
            "## 部件排啱／排錯（分母）",
            "",
            f"整體配對準確率（基準率）：{right}/{pairs}（{acc_str}）。",
            "⚠️ 注意：以下數字只作診斷參考，嚴禁用作調權重或者揀 leaf（EXP-20261013-01）。",
            "",
        ])
        comps = lg.get("components") or {}
        active = [
            (k, v) for k, v in comps.items()
            if (v.get("helped_right", 0) + v.get("helped_wrong", 0) + v.get("against_right", 0) + v.get("against_wrong", 0)) > 0
        ]
        if not active:
            lines.append("今期未有足夠配對紀錄。")
        else:
            kind_cn = {"dimension": "維度", "leaf": "leaf", "overlay": "overlay", "adjustment": "調整"}
            active.sort(key=lambda kv: (-(kv[1].get("helped_wrong", 0) + kv[1].get("helped_right", 0)), kv[0]))
            lines.extend([
                "| 部件 | 類型 | 排錯 (N) | 排啱 (M) | 足以翻位(錯/啱) | 反向(啱/錯) |",
                "|---|---|---:|---:|---:|---:|",
            ])
            for k, v in active:
                lbl = v.get("label") or labels.get(k, k)
                knd = kind_cn.get(str(v.get("kind") or ""), str(v.get("kind") or ""))
                lines.append(
                    f"| {lbl} | {knd} | {v.get('helped_wrong', 0)} | {v.get('helped_right', 0)} | "
                    f"{v.get('decisive_wrong', 0)}/{v.get('decisive_right', 0)} | "
                    f"{v.get('against_right', 0)}/{v.get('against_wrong', 0)} |"
                )

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--platform", choices=("au", "hkjc"), required=True)
    ap.add_argument("--date", help="YYYY-MM-DD（冇 --meeting 時必填）")
    ap.add_argument("--meeting", help="指定單一場次資料夾")
    ap.add_argument("--data-root", help="自訂資料根目錄")
    ap.add_argument("--json", action="store_true", help="輸出 JSON")
    args = ap.parse_args(argv)

    if args.meeting:
        res = autopsy_meeting(args.platform, Path(args.meeting))
        res.setdefault("platform", args.platform)
    else:
        if not args.date:
            ap.error("要有 --date 或者 --meeting")
        res = autopsy_day(args.platform, args.date, root=args.data_root)

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    else:
        print(render_md(res), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
