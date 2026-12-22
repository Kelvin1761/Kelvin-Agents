"""EXP-20261222-02 F: discount positive stability credit from the other surface.

Experimental only. The replay arm explicitly enables this module; live defaults off.
"""
from datetime import date

from . import dimensions
from .surface_move import surface_of, today_surface

ENABLED = False
LAMBDA = 0.5


def _date(value):
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def _kind(surface):
    # Existing history stores canonical labels produced by surface_of.
    canonical = surface if surface in ("谷草", "田草", "泥地") else surface_of(surface)
    return "awt" if canonical == "泥地" else "turf" if canonical in ("谷草", "田草") else None


def fraction(horse, race_context):
    today = _kind(today_surface(race_context or {}))
    cutoff = _date((race_context or {}).get("race_date"))
    if not today or not cutoff or horse.get("is_debut") or horse.get("debut_runner") or horse.get("career_tag") == "DEBUT":
        return 0.0
    data = horse.get("_data") or {}
    eligible = []
    for row in data.get("hk_history") or []:
        if not isinstance(row, dict):
            continue
        day, kind = _date(row.get("date")), _kind(row.get("surface"))
        if not day or day >= cutoff or not kind:
            continue
        # Live enrichment already removes withdrawals. Some historical inputs
        # contain placing; reject explicit non-starters when it is available.
        if row.get("placing_raw") is not None or row.get("placing") is not None:
            from .past_runs import is_actual_start
            raw_placing = str(row.get("placing_raw") or row.get("placing") or "").strip().upper()
            if raw_placing in {"SCR", "TNP", "DNS", "NR", "DID NOT START"} or not is_actual_start(row):
                continue
        eligible.append((day, kind))
    eligible.sort(key=lambda x: x[0], reverse=True)
    recent = eligible[:6]
    return sum(kind != today for _, kind in recent) / len(recent) if recent else 0.0


def apply(horses, race_context):
    if not ENABLED:
        return 0
    from .scoring import compute_grade, to_display_scale
    changed = 0
    for horse in horses.values():
        if not isinstance(horse, dict):
            continue
        auto = horse.get("python_auto")
        if not isinstance(auto, dict) or auto.get("ability_score_raw") is None:
            continue
        s = fraction(horse, race_context)
        stability = float((auto.get("matrix_scores") or {}).get("stability", 60))
        delta = round(-dimensions.weights()["stability"] * LAMBDA * s * max(0, stability - 60), 4)
        auto["surface_credit_s"] = s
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
