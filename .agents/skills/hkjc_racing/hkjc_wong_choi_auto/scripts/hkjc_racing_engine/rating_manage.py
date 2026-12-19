"""Display-only definitions identical to EXP-20261218-04 coverage.py.

History rows represent starts, with date, rating, lbw, trainer and pos.
All dates must be strictly before the target race; c is unavailable.
"""
from datetime import datetime
import math
import re
from .margins import to_lengths


def valid_profile_id(value):
    return bool(re.fullmatch(r"HK_\d{4}_[A-HJ-Z]\d{3}", value))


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


def recent_rating_rows(data):
    """Decode the dated local starts on older cards lacking profile_runs."""
    ratings = re.split(r"\s*→\s*", str(data.get("rating_trend") or ""))
    ratings = [int(v) if v.isdigit() else None for v in ratings]
    runs = []
    for part in str(data.get("recent_6_detail") or "").split("|"):
        m = re.search(r"第(\d+)仗\((\d{2}/\d{2}/\d{4})[^)]*\):\s*(\S+?)名\s*([^\s]*)", part)
        if not m:
            continue
        i = int(m.group(1)) - 1
        runs.append({"date": m.group(2), "rating": ratings[i] if i < len(ratings) else None,
                     "lbw": "0" if m.group(3) == "1" else m.group(4)})
    return runs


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


def trainer_drop_rates(profiles, race_date):
    """Group prior rating-drop starts in one pass; ambiguous days invalidate later views."""
    today = _date(race_date)
    if today is None:
        return {}
    counts = {}
    for entries in profiles:
        if not isinstance(entries, list):
            continue
        rows = [(day, row) for row in entries if isinstance(row, dict)
                and (day := _date(row.get("date"))) is not None and day < today]
        rows.sort(key=lambda x: x[0], reverse=True)
        known_days = [day for day, _ in rows]
        if len(set(known_days)) != len(known_days):
            continue
        for i, (day, row) in enumerate(rows[:-1]):
            old = rows[i + 1][1]
            rating, prev = _number(row.get("rating")), _number(old.get("rating"))
            pos = _number(row.get("pos", row.get("placing")))
            trainer = row.get("trainer")
            if isinstance(trainer, str) and trainer and rating is not None and prev is not None and pos is not None and rating < prev:
                wins, n, latest = counts.get(trainer, (0, 0, day))
                counts[trainer] = (wins + (pos == 1), n + 1, max(latest, day))
    return {trainer: (wins / n if n >= 20 else None, n, latest.isoformat())
            for trainer, (wins, n, latest) in counts.items()}


def trainer_drop_rate(profiles, trainer, race_date):
    """Compatibility API for the trainer's prior rating-drop starts."""
    return trainer_drop_rates(profiles, race_date).get(trainer, (None, 0, None))[:2]
