"""EXP-20261214-01: point-in-time interaction primitives (not wired to scoring)."""
from __future__ import annotations

from datetime import date
import math

from . import draw_style

J1_ENABLED = False
D1_ENABLED = False


def _day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def interaction(rows, race_date, distance, *, jockey=None, jockey_unique=False,
                group=None, draw=None, kind):
    """Calculate z from already walk-forward-calibrated historical runner rows.

    Each row supplies date, distance, position and p_base, plus jockey or
    group/draw. Invalid dates and uncalibrated rows are excluded. Callers must
    establish that a jockey identifier uniquely identifies the rider.
    """
    cutoff = _day(race_date)
    if cutoff is None or not isinstance(distance, int) or distance <= 0:
        return 0.0
    if kind == "J1":
        if not jockey or not jockey_unique:
            return 0.0
        thresholds, ks = (20, 80), (60, 120)
    elif kind == "D1":
        if not group or group.startswith("STR") or not isinstance(draw, int) or draw <= 0:
            return 0.0
        thresholds, ks = (80, 80), (120, 120)
    else:
        raise ValueError("unknown interaction")
    counts = [0, 0]
    sums = [0.0, 0.0]
    for row in rows:
        day = _day(row.get("date"))
        if day is None or day >= cutoff:
            continue
        if kind == "J1":
            if row.get("jockey") != jockey or row.get("jockey_unique") is not True:
                continue
        else:
            d = row.get("draw")
            if row.get("group") != group or not isinstance(d, int) or d <= 0 or draw_style.draw_band(d) != draw_style.draw_band(draw):
                continue
        dist, pos, probability = row.get("distance"), row.get("position"), row.get("p_base")
        if not isinstance(dist, int) or dist <= 0 or not isinstance(pos, int) or pos <= 0:
            continue
        if not isinstance(probability, (int, float)) or not math.isfinite(probability) or not 0 <= probability <= 1:
            continue
        idx = 0 if dist == distance else 1
        counts[idx] += 1
        sums[idx] += (pos <= 3) - probability
    if any(n < threshold for n, threshold in zip(counts, thresholds)):
        return 0.0
    return sums[0] / (counts[0] + ks[0]) - sums[1] / (counts[1] + ks[1])


def centered_adjustments(values, beta):
    """Centre over the field, then cap each raw-score adjustment at +/-2."""
    if not values:
        return {}
    if not math.isfinite(beta) or any(not math.isfinite(v) for v in values.values()):
        raise ValueError("non-finite interaction or coefficient")
    mean = sum(values.values()) / len(values)
    return {key: max(-2.0, min(2.0, beta * (value - mean))) for key, value in values.items()}
