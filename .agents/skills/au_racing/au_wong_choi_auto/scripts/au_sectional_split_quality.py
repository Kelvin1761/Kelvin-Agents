"""Shared observed 200m sectional quality checks; no model or data access."""
from collections import Counter
import math

from au_sectional_sentinel import missing_split

MAX_KMH = 85
SEG = {"1000m": (1200, 1000), "800m": (1000, 800), "600m": (800, 600),
       "400m": (600, 400), "200m": (400, 200), "Fnsh": (200, 0)}


def examine(run):
    """Classify observed cells, retaining no imputed values."""
    c = Counter(rows=1)
    distance = run.get('distance')
    if type(distance) is not int or not 800 <= distance <= 4000:
        c['invalid_distance'] += 1
        return c
    c['distance_not_multiple_200'] += distance % 200 != 0
    c['distance_at_most_1200'] += distance <= 1200
    c['distance_above_1200'] += distance > 1200
    valid = {}
    split, speed = run.get('split'), run.get('kmh')
    if (split is not None and not isinstance(split, dict)) or (speed is not None and not isinstance(speed, dict)):
        c['invalid_cell_map'] += 1
        return c
    split, speed = split or {}, speed or {}
    for label, (start, end) in SEG.items():
        t, k = split.get(label), speed.get(label)
        placeholder = missing_split(t, k)
        if (t is None and k is None) or placeholder:
            c['placeholder_' + label] += int(placeholder)
            c['blank_' + label] += 1
            continue
        c['observed_' + label] += 1
        if start > distance:
            c['outside_or_partial_' + label] += 1
            continue
        if type(t) not in (float, int) or not math.isfinite(t) or t <= 0:
            c['nonpositive_or_invalid_' + label] += 1
            continue
        if type(k) not in (float, int) or not math.isfinite(k) or k <= 0:
            c['invalid_speed_' + label] += 1
            continue
        if not 30 <= k <= MAX_KMH or abs(t - 720 / k) > .07:
            c['time_speed_mismatch_' + label] += 1
            continue
        valid[label] = t
        c['valid_' + label] += 1
        if start == distance:
            c['exact_first_200'] += 1
        if start + end == distance and start != distance and end != 0:
            c['exact_middle_200'] += 1
        if end == 0:
            c['exact_last_200'] += 1
    total = run.get('time')
    if type(total) in (int, float) and math.isfinite(total) and total > 0:
        c['partial_sum_exceeds_total'] += bool(valid and sum(valid.values()) > total + .07)
        expected = [label for label, (start, end) in SEG.items() if start <= distance]
        if distance <= 1200 and distance % 200 == 0 and len(valid) == distance // 200 and all(x in valid for x in expected):
            err = sum(valid.values()) - total
            c['complete_sum_compared'] += 1
            c['complete_sum_within_0_5s'] += abs(err) <= .5
            c['complete_sum_over_0_5s'] += abs(err) > .5
            c['complete_sum_exceeds_total_0_5s'] += err > .5
    vals = [split.get(label) for label in SEG]
    if (all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in vals)
            and not any(c['placeholder_' + label] for label in SEG)):
        c['all_six_observed'] += 1
        c['all_six_strictly_increasing'] += all(a < b for a, b in zip(vals, vals[1:]))
        c['all_six_strictly_decreasing'] += all(a > b for a, b in zip(vals, vals[1:]))
    return c



# Fixed in EXP-20261220-113, the lengths below refer to distance *remaining*.
TAILS = (400, 600, 800, 1000)


def segments(run, *, quality=None):
    """Directly observed full 200m cells only, with no subtraction or imputation."""
    if not isinstance(run.get('split'), dict) or not isinstance(run.get('kmh'), dict):
        return {}
    checks = examine(run) if quality is None else quality
    return {label: bounds for label, bounds in SEG.items() if checks['valid_' + label]}


def consistent_speeds(run):
    """Shared cell checks plus row-level consistency of the measured total."""
    empty = (None,) * len(SEG)
    if not all(isinstance(run.get(k), dict) for k in ('split', 'kmh')):
        return empty
    total = run.get('time')
    if total is not None and (type(total) not in (int, float) or not math.isfinite(total) or total <= 0):
        return empty
    q = examine(run)
    if q['complete_sum_over_0_5s'] or (q['partial_sum_exceeds_total'] and not q['complete_sum_compared']):
        return empty
    valid = segments(run, quality=q)
    return tuple(run['kmh'][k] if k in valid else None for k in SEG)


def cumulative_start(run, tail, *, quality=None):
    """Estimate the time up to an actual distance from the start, never a measured split."""
    if type(tail) is not int or tail not in TAILS:
        raise ValueError("untested boundary")
    d, t = run.get('distance'), run.get('time')
    if (type(d) is not int or not 800 <= d <= 4000 or type(t) not in (int, float)
            or not math.isfinite(t) or t <= 0):
        return 'invalid_total', None
    if d <= tail:
        return 'outside', None
    quality = examine(run) if quality is None else quality
    observed = segments(run, quality=quality)
    times = {bounds: run['split'][label] for label, bounds in observed.items()}
    needed = [(n, n-200) for n in range(tail, 0, -200)]
    if not all(key in times for key in needed):
        return 'missing_mobile', None
    estimate = t - sum(times[key] for key in needed)
    if not 0 < estimate < t:
        return 'nonpositive', None
    # Subtraction can be positive yet demand an impossible leading speed.
    # Reuse the ceiling applied to direct observations; slow starts stay possible.
    if (quality.get("partial_sum_exceeds_total") or d * 3.6 > MAX_KMH * t
            or (d - tail) * 3.6 > MAX_KMH * estimate):
        return 'invalid_total', None
    return 'estimated', (d - tail, estimate)
