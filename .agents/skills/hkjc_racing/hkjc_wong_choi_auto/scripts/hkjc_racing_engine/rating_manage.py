"""Display-only definitions identical to EXP-20261218-04 coverage.py.

History rows represent starts, with date, rating, lbw, trainer and pos.
All dates must be strictly before the target race; c is unavailable.
"""
from datetime import datetime
import math
from .margins import to_lengths


def _date(value):
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(str(value), fmt).date()
        except (TypeError, ValueError):
            pass
    return None


def _number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _history(entries, today):
    rows = []
    for row in entries or []:
        day = _date(row.get("date") or row.get("race_date_full"))
        if day is not None and day < today:
            rows.append((day, _number(row.get("rating")),
                         to_lengths(row.get("lbw", row.get("margin_raw", row.get("margin_numeric"))), many=8.0)))
    return sorted(rows, key=lambda x: x[0], reverse=True)


def _first(current, history):
    if current is None or len(history) < 7 or any(x[1] is None for x in history[:7]):
        return None
    return current <= max(x[1] for x in history[:6]) - 6 and history[0][1] > max(x[1] for x in history[1:7]) - 6


def observations(current_rating, race_date, entries):
    result = dict.fromkeys(("first_drop", "second_drop", "near_class_floor", "two_large_defeats_drop", "rest_low_rating"))
    today, current = _date(race_date), _number(current_rating)
    if today is None or current is None:
        return result
    past = _history(entries, today)
    result["first_drop"] = _first(current, past)
    result["second_drop"] = _first(past[0][1], past[1:]) if past else None
    if len(past) >= 2 and past[0][1] is not None and all(x[2] is not None for x in past[:2]):
        result["two_large_defeats_drop"] = past[0][2] >= 5 and past[1][2] >= 5 and current < past[0][1]
    if len(past) >= 6 and all(x[1] is not None for x in past[:6]):
        result["rest_low_rating"] = (today - past[0][0]).days >= 60 and current <= max(x[1] for x in past[:6]) - 6
    return result


def trainer_drop_rate(profiles, trainer, race_date):
    """Count the trainer's prior starts after a rating drop, as in coverage.py."""
    today = _date(race_date)
    if today is None or not trainer:
        return None, 0
    outcomes = []
    for entries in profiles:
        rows = [(day, row) for row in entries if (day := _date(row.get("date"))) is not None and day < today]
        rows.sort(key=lambda x: x[0], reverse=True)
        for i, (day, row) in enumerate(rows):
            old = next((r for d, r in rows[i + 1:] if d < day), None)
            rating, prev, pos = _number(row.get("rating")), _number(old.get("rating")) if old else None, _number(row.get("pos", row.get("placing")))
            if row.get("trainer") == trainer and rating is not None and prev is not None and pos is not None and rating < prev:
                outcomes.append(pos == 1)
    n = len(outcomes)
    return (sum(outcomes) / n if n >= 20 else None), n
