"""Pure calculation for EXP-20261208-02; input provenance must be checked by caller.

No data collection, persistence, tracker or scheduler integration is provided here.
"""
from collections import defaultdict
import math

import numpy as np

START = "2026-12-09"
TARGET_HORSES = 2100
TARGET_DAYS = 60


def evaluate(rows, *, draws=10000, seed=20261208):
    """Analyse the first complete day reaching both thresholds, or return None.

    Rows require date, tagged (bool), p_top3, p_win, position. The caller must
    supply only verified, unique pre-race predictions and completed race days.
    """
    if draws < 1:
        raise ValueError("draws must be positive")
    days = defaultdict(list)
    for row in rows:
        if row["date"] < START:
            continue
        if type(row["tagged"]) is not bool:
            raise ValueError("missing tag status")
        if (type(row["position"]) is not int or row["position"] < 1
                or any(not isinstance(row[k], (int, float)) or not math.isfinite(row[k])
                       or not 0 <= row[k] <= 1 for k in ("p_top3", "p_win"))):
            raise ValueError("invalid prediction or result")
        days[row["date"]].append(row)
    count = 0
    chosen = []
    for day in sorted(days):
        chosen.append(day)
        count += sum(r["tagged"] for r in days[day])
        if len(chosen) >= TARGET_DAYS and count >= TARGET_HORSES:
            break
    else:
        return None
    rng = np.random.default_rng(seed)
    result = {"cutoff": chosen[-1], "days": len(chosen), "tagged_horses": count, "groups": {}}
    for name, tagged in (("tagged", True), ("control", False)):
        group = [[r for r in days[d] if r["tagged"] is tagged] for d in chosen]
        if not any(group):
            raise ValueError(f"empty {name} group")
        outcomes = {}
        for label, threshold, key in (("top3", 3, "p_top3"), ("win", 1, "p_win")):
            nums = np.array([sum((r["position"] <= threshold) - r[key] for r in rs) for rs in group])
            den = np.array([len(rs) for rs in group])
            indices = rng.integers(0, len(chosen), size=(draws, len(chosen)))
            totals = den[indices].sum(axis=1)
            if np.any(totals == 0):
                raise ValueError(f"bootstrap has empty {name} samples")
            ci = np.quantile(nums[indices].sum(axis=1) / totals, [0.025, 0.975]).tolist()
            flat = [r for rs in group for r in rs]
            outcomes[label] = {"n": len(flat), "actual": sum(r["position"] <= threshold for r in flat) / len(flat),
                               "model": sum(r[key] for r in flat) / len(flat),
                               "residual": float(nums.sum() / den.sum()), "ci95": ci}
        result["groups"][name] = outcomes
    lo, hi = result["groups"]["tagged"]["top3"]["ci95"]
    result["verdict"] = "supported" if hi < 0 else "rejected" if lo > 0 else "undecided"
    return result
