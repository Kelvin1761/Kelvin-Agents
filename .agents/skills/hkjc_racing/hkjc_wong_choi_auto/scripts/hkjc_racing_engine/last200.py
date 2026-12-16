"""Frozen L200C shadow feature; never changes the production score."""
from __future__ import annotations

import math
from decimal import Decimal, InvalidOperation
from statistics import median

K = 2.184


def valid_sub200(section: dict) -> tuple[float, float] | None:
    """Validate the final 400m split using decimal arithmetic at the 0.02 boundary."""
    sub = section.get("sub200") or []
    if len(sub) != 2:
        return None
    try:
        a, b = (Decimal(str(v)) for v in sub)
        total = Decimal(str(section.get("time")))
        if not all(v.is_finite() and v > 0 for v in (a, b, total)):
            return None
        if abs(a + b - total) > Decimal("0.02"):
            return None
        return float(a), float(b)
    except (InvalidOperation, ValueError, TypeError):
        return None


def race_features(horses: list[dict], distance: int | None = None) -> dict[str, dict]:
    """Return a record for every identified runner, including missing observations."""
    observations = {}
    for horse in horses:
        code = horse.get("code")
        if not code:
            continue
        sections = horse.get("sections") or []
        # Historical parsers omitted empty cells: require the expected section count.
        expected = (distance + 399) // 400 if isinstance(distance, int) and distance >= 400 else None
        split = valid_sub200(sections[-1]) if sections and (distance is None or (expected is not None and len(sections) == expected)) else None
        observations[code] = split
    diffs = [a - b for split in observations.values() if split for a, b in [split]]
    centre = median(diffs) if len(diffs) >= 6 else None
    return {code: {"sub200": list(split) if split else None,
                   "d": split[0] - split[1] if split and centre is not None else None,
                   "c": max(-1.0, min(1.0, split[0] - split[1] - centre))
                   if split and centre is not None else None}
            for code, split in observations.items()}


def latest_feature(records: list[dict], as_of: str, last_run_date: str | None) -> dict | None:
    """Only use a matching independently established last HK start, strictly prior to as_of."""
    if not last_run_date or last_run_date >= as_of:
        return None
    matches = [r for r in records if r.get("date") == last_run_date and r.get("date", "") < as_of]
    return matches[-1] if len(matches) == 1 else None


def deltas(features: dict[str, float | None]) -> dict[str, float]:
    valid = {key: float(v) for key, v in features.items()
             if v is not None and math.isfinite(float(v))}
    mean = sum(valid.values()) / len(valid) if valid else 0.0
    return {key: max(-2.0, min(2.0, K * (valid[key] - mean))) if key in valid else 0.0
            for key in features}


def shadow_features(horses: dict, race_date: str, table: dict) -> dict:
    """Calculate shadow values from independently established HK start history.

    Missing history or a missing observation for the latest start is neutral;
    never fall back to an older sectional observation.
    """
    from .market_history import horse_code

    features = {}
    for number, horse in horses.items():
        history = (horse.get("_data") or {}).get("hk_history") or []
        dates = [str(run.get("date") or "") for run in history if isinstance(run, dict)]
        prior = [date for date in dates if len(date) == 10 and date < race_date]
        last_date = max(prior) if prior else None
        records = (table.get("horses") or {}).get(horse_code(horse)) or []
        record = latest_feature(records, race_date, last_date)
        features[str(number)] = record
    adjustments = deltas({number: record.get("c") if record else None
                          for number, record in features.items()})
    return {number: {"last200": record, "l200c_delta": adjustments[number]}
            for number, record in features.items()}
