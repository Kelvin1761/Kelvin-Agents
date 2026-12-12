"""Shared pre-race J1 feature definition for the HKJC shadow arms."""
import re

ENABLED = False
BETA = {"ride_q": 1.66, "wide2": 1.03, "blocked2": 0.77, "slow": 0.64, "rb_placed": 1.21, "rb_any": 0.29,
        "drop_rb": 2.68, "old_won": -4.13, "gear_off": 0.76, "gear_on": -0.32, "dist_down": 0.09,
        "class_pos": -0.30, "backup10": 0.20}
BAND_HIGH = {"第三班": 80, "第四班": 60, "第五班": 40}


def _num(v):
    m = re.search(r"-?\d+(?:\.\d+)?", str(v or ""))
    return float(m.group()) if m else None


def features(h, state, table, gear_codes):
    from hkjc_racing_engine import incident_history as ih
    from hkjc_racing_engine.form_patterns import _finishes, flags
    from hkjc_racing_engine.market_history import horse_code
    data = h.get("_data") if isinstance(h.get("_data"), dict) else {}
    auto = h.get("python_auto") or {}
    f = dict.fromkeys(BETA, 0.0)
    code, d = horse_code(h), state["date"]
    if table and code and d:
        last, two = ih.prev_two(code, d, table)
        if last is not None:
            f["ride_q"] = float("R" in last)
            f["wide2"] = float(two is not None and "W" in two and "W" not in last)
            f["blocked2"] = float("B" in last or (two is not None and "B" in two))
            f["slow"] = float("S" in last)
    fp = flags(h, state["cls"], d)
    r, w = fp.get("rating"), fp.get("win_rating")
    back = r is not None and w is not None and r <= w
    fin = _finishes(h)
    f["rb_any"] = float(back and not fp["classdrop_rating_back"])
    f["rb_placed"] = float(f["rb_any"] and bool(fin) and fin[0] is not None and fin[0] <= 3)
    f["drop_rb"] = float(fp["classdrop_rating_back"])
    f["old_won"] = float(fp["old_won_last"])
    f["gear_off"] = float(any(str(g).strip().endswith("-") for g in gear_codes))
    f["gear_on"] = float(any(re.fullmatch(r"[A-Z]+1", str(g).strip().upper()) for g in gear_codes))
    prev, today = _num(data.get("prev_distance")), _num(state["dist"])
    f["dist_down"] = float(bool(prev and today and prev - today >= 400))
    rating = _num(data.get("current_rating"))
    band = next((v for k, v in BAND_HIGH.items() if k in str(state["cls"] or "")), None)
    f["class_pos"] = (rating - band) / 10.0 if (rating is not None and band is not None) else 0.0
    days = auto.get("days_since_last", data.get("days_since_last"))
    f["backup10"] = float(isinstance(days, (int, float)) and 0 < days <= 10)
    return f


def apply_j1(horses, race_file, input_context):
    """Apply the original J1 arm immediately after SIP."""
    from hkjc_racing_engine import incident_history
    from hkjc_racing_engine.scoring import compute_grade, to_display_scale
    from hkjc_racing_engine.tags import load_gear

    if any(not isinstance(h, dict) or (h.get("python_auto") or {}).get("ability_score_raw") is None
           for h in horses.values()):
        return
    items = list(horses.items())
    if not items:
        return
    state = {"cls": input_context.get("race_class"),
             "date": str(input_context.get("race_date") or "")[:10] or None,
             "dist": input_context.get("distance"), "dir": race_file.parent,
             "race": input_context.get("race_number")}
    try:
        table = incident_history.load_table()
    except Exception:
        table = None
    gear = load_gear(state["dir"], state["race"])
    values = [features(h, state, table, gear.get(str(no), [])) for no, h in items]
    means = {k: sum(f[k] for f in values) / len(values) for k in BETA}
    for (_, h), f in zip(items, values):
        add = round(sum(BETA[k] * (f[k] - means[k]) for k in BETA), 4)
        if not add:
            continue
        auto = h["python_auto"]
        auto["ability_score_raw"] = round(float(auto["ability_score_raw"]) + add, 4)
        auto["ability_score"] = round(to_display_scale(auto["ability_score_raw"]), 2)
        auto["grade"] = compute_grade(auto["ability_score"])
        flag = {"reason": "joint_signals_shadow", "boost": add, "boost_scale": "raw"}
        auto.setdefault("sip_flags", []).append(flag)
        for shadow in (auto.get("shadow_profiles") or {}).values():
            try:
                raw = round(float(shadow["ability_score_raw"]) + add, 4)
            except (KeyError, TypeError, ValueError):
                continue
            shadow["ability_score_raw"] = raw
            shadow["ability_score"] = round(to_display_scale(raw), 2)
            shadow["grade"] = compute_grade(shadow["ability_score"])
            shadow["ability_delta"] = round(shadow["ability_score"] - auto["ability_score"], 2)
            shadow.setdefault("sip_flags", []).append(dict(flag))


def apply_lock2(horses, j1_horses):
    """Assign baseline score slots in J1 order without crossing locked ranks."""
    from hkjc_racing_engine.scoring import compute_grade, to_display_scale

    if any(not isinstance(h, dict) or (h.get("python_auto") or {}).get("ability_score_raw") is None
           for h in horses.values()):
        return
    items = list(horses.items())
    for no, _ in items:
        if no not in j1_horses or (j1_horses[no].get("python_auto") or {}).get("ability_score_raw") is None:
            raise ValueError("J1 replay missing baseline horse score")
    ranked = sorted(items, key=lambda item: (-float(item[1]["python_auto"]["ability_score_raw"]), int(item[0])))
    if len(ranked) < 3:
        return
    middle = ranked[2:6]
    slots = [float(h["python_auto"]["ability_score_raw"]) for _, h in middle]
    if (len(set(slots)) != len(slots)
            or float(ranked[1][1]["python_auto"]["ability_score_raw"]) == slots[0]
            or (len(ranked) > 6 and float(ranked[6][1]["python_auto"]["ability_score_raw"]) == slots[-1])):
        return
    original_rank = {no: rank for rank, (no, _) in enumerate(ranked, 1)}
    desired = sorted(middle, key=lambda item: (-float(j1_horses[item[0]]["python_auto"]["ability_score_raw"]), int(item[0])))
    for rank, ((no, h), raw) in enumerate(zip(desired, slots), 3):
        auto = h["python_auto"]
        old = float(auto["ability_score_raw"])
        if raw == old:
            continue
        auto["ability_score_raw"] = raw
        auto["ability_score"] = round(to_display_scale(raw), 2)
        auto["grade"] = compute_grade(auto["ability_score"])
        auto.setdefault("sip_flags", []).append({"reason": "joint_signals_lock2_shadow", "boost": round(raw - old, 4), "boost_scale": "raw"})
        auto["joint_lock2"] = {"original_rank": original_rank[no], "new_rank": rank,
                               "baseline_raw": old, "j1_raw": float(j1_horses[no]["python_auto"]["ability_score_raw"]),
                               "assigned_raw": raw}
        for shadow in (auto.get("shadow_profiles") or {}).values():
            try:
                shadow["ability_delta"] = round(float(shadow["ability_score"]) - auto["ability_score"], 2)
            except (KeyError, TypeError, ValueError):
                continue



def register_live_activation(race_date, marker, *, enabled, live):
    """Atomically record the first actual live race date in a separate marker."""
    if not enabled or not live:
        return
    import json
    import os
    import tempfile
    from datetime import date
    from pathlib import Path
    date.fromisoformat(race_date)
    marker = Path(marker)
    marker.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=marker.parent, prefix='.joint-lock2-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump({'joint_lock2_post_live': race_date}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(temporary, marker)
        except FileExistsError:
            pass
    finally:
        os.unlink(temporary)
