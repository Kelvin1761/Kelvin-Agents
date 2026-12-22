"""異場穩定分折扣（EXP-20261222-02 F50；Kelvin 2026-12-23 批准試上線，forward 監察中）。

近六仗有幾多仗喺另一種跑道（草地／泥地）跑，就將穩定分高過 60 嘅部分按比例打折：
raw' = raw − 穩定性權重 × LAMBDA × 異場比例 × max(0, 穩定分 − 60)。只扣唔加。
只喺今仗跑草地先入分（`SCORED_TODAY`）：四季回放 325 場泥地因為場地寫「沙田AWT」一場都冇扣過，草地馬跑泥地未驗證。
初出、外隊、未知跑道、冇合資格往績 = 中性。撤回 = `ENABLED = False`（forward 退回 arm 用）。
"""
from datetime import date

from . import dimensions
from .starts import is_valid_start
from . import foreign_scored, visitor

ENABLED = True
LAMBDA = 0.5
SCORED_TODAY = ("turf",)


def _date(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def _history_kind(row):
    # The shared surface_of accepts overseas AWT and unknown ST courses; require
    # the original venue/course rather than trusting its lossy canonical label.
    raw = str(row.get("venue_track") or "").strip()
    if raw.startswith("沙田") and ("全天候" in raw or "泥地" in raw):
        return "awt"
    if raw.startswith(("沙田", "跑馬地")) and "草地" in raw:
        return "turf"
    return None


def _today_kind(context):
    venue = str(context.get("venue") or "").strip()
    track = str(context.get("track") or context.get("surface") or "").strip()
    if venue in ("沙田", "沙田AWT") and ("全天候" in track or "泥地" in track or track.upper() == "AWT"):
        return "awt"
    if venue in ("沙田", "跑馬地") and ("草地" in track or track in ("谷草", "田草") or track.upper() == "TURF"):
        return "turf"
    return None


def _eligible_horse(horse):
    trackwork = horse.get("trackwork") or {}
    return bool(horse.get("hkjc_horse_id") or (trackwork.get("horseid") if isinstance(trackwork, dict) else None)) and not (
        visitor.is_foreign(horse) or foreign_scored._is_target(horse, foreign_scored.FOREIGN_HK_STANDARD))


def counts(horse, race_context):
    """→ (近六仗入面喺另一種跑道嘅仗數, 近六仗仗數)。"""
    today = _today_kind(race_context or {})
    cutoff = _date((race_context or {}).get("race_date"))
    if (not today or not cutoff or not _eligible_horse(horse) or horse.get("is_debut")
            or horse.get("debut_runner") or horse.get("career_tag") == "DEBUT"):
        return 0, 0
    data = horse.get("_data") or {}
    eligible = []
    for row in data.get("hk_history") or []:
        if not isinstance(row, dict):
            continue
        day, kind = _date(row.get("date")), _history_kind(row)
        if not day or day >= cutoff or not kind:
            continue
        # Live enrichment already removes withdrawals. Some historical inputs
        # contain placing; reject explicit non-starters when it is available.
        placing = str(row.get("placing_raw") or row.get("placing") or "").strip().upper()
        if placing in {"TNP", "SCR"} or not is_valid_start(placing):
            continue
        eligible.append((day, kind))
    eligible.sort(key=lambda x: x[0], reverse=True)
    recent = eligible[:6]
    return sum(kind != today for _, kind in recent), len(recent)


def fraction(horse, race_context):
    other, total = counts(horse, race_context)
    return other / total if total else 0.0


def apply(horses, race_context):
    if not ENABLED or _today_kind(race_context or {}) not in SCORED_TODAY:
        return 0
    from .scoring import compute_grade, to_display_scale
    changed = 0
    for horse in horses.values():
        if not isinstance(horse, dict) or not _eligible_horse(horse):
            continue
        auto = horse.get("python_auto")
        if not isinstance(auto, dict) or auto.get("ability_score_raw") is None:
            continue
        other, total = counts(horse, race_context)
        s = other / total if total else 0.0
        stability = float((auto.get("matrix_scores") or {}).get("stability", 60))
        delta = round(-dimensions.weights()["stability"] * LAMBDA * s * max(0, stability - 60), 4)
        auto["surface_credit_s"] = s
        auto["surface_credit_runs"] = {"other": other, "total": total, "today": _today_kind(race_context or {})}
        auto["surface_credit_delta"] = delta
        raw = round(float(auto["ability_score_raw"]) + delta, 4)
        auto["ability_score_raw"] = raw
        auto["ability_score"] = round(to_display_scale(raw), 2)
        auto["grade"] = compute_grade(auto["ability_score"])
        for shadow in (auto.get("shadow_profiles") or {}).values():
            try:
                shadow_raw = round(float(shadow.get("ability_score_raw")) + delta, 4)
            except (TypeError, ValueError):
                continue
            score = round(to_display_scale(shadow_raw), 2)
            shadow.update(ability_score_raw=shadow_raw, ability_score=score, grade=compute_grade(score),
                          ability_delta=round(score - auto["ability_score"], 2))
            shadow.setdefault("sip_flags", []).append({"reason": "surface_credit", "boost": delta, "boost_scale": "raw"})
        changed += delta != 0
    return changed
