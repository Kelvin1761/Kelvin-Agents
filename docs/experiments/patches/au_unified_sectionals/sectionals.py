"""Offline AU 200m features. Input observations must already be visible to this target."""

from collections import defaultdict
from datetime import date, timedelta
import math
from pathlib import Path
from statistics import median
import sys

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
sys.path[:0] = list(
    map(
        str,
        (
            REPO,
            REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts",
            HERE.parent / "au_mobile_sectionals",
        ),
    )
)
from au_lpos_common import _norm, valid_prerace_snapshot, venue_key
from au_racing_engine.full_time_speed import aggregate, condition_key
from au_sectional_split_quality import SEG, consistent_speeds as cells

COLS = tuple(SEG)
ARMS = {"A": COLS[2:], "B": COLS}


def timely(page, event_id, day, score, jump):
    return (
        score is not None
        and jump is not None
        and score.utcoffset() is not None
        and jump.utcoffset() is not None
        and score < jump
        and valid_prerace_snapshot(page, event_id=event_id, race_day=day, scored_at=score, jump_at=jump)
    )


def identity(r):
    # A thoroughbred cannot start twice on one date in these form histories.
    # Different tracks, distances, positions or heats on that date are conflicts.
    return _norm(r["name"]), r["date"]


def unique(rows, target_day):
    date.fromisoformat(target_day)
    seen, bad = {}, set()
    for row in rows:
        try:
            key = identity(row)
            if not key[0] or date.fromisoformat(key[1]).isoformat() != key[1] or key[1] >= target_day:
                continue
        except (ValueError, TypeError, KeyError):
            continue
        if key in bad:
            continue
        if key in seen:
            old = seen[key]
            if old == row:
                continue
            # A second, otherwise identical card can supply the missing position witness.
            if dict(old, guide=None) == dict(row, guide=None) and (
                old.get("guide") is None or row.get("guide") is None
            ):
                seen[key] = old if old.get("guide") is not None else row
            else:
                bad.add(key)
                del seen[key]
        else:
            seen[key] = row
    return seen, bad


def feature_names(arm):
    labels = ARMS[arm]
    names = [prefix + k for prefix in ("relative_", "day_", "peer_") for k in labels]
    names += [
        "peak_kmh",
        "peak",
        "acceleration",
        "finish_change",
        "late_minus_early",
        "position",
        "same_distance_peak",
        "same_going_peak",
    ]
    return names + (["missing_" + k for k in labels] if arm == "B" else [])


def speeds(row):
    return row["_speeds"] if "_speeds" in row else dict(zip(COLS, cells(row)))


def context(row):
    return venue_key(row["track"]), row["distance"], condition_key(row.get("condition"))


def heat_context(rows, panel, arm):
    """One historical track/day. Only independently identified heats get peers or a variant."""
    heat_speeds, residuals = defaultdict(dict), defaultdict(list)
    for row in rows:
        k, ctx, heat = identity(row), context(row), row.get("race")
        if heat is None:
            continue
        for label in ARMS[arm]:
            v = speeds(row)[label]
            if v is not None:
                heat_speeds[ctx, heat, label][k] = v
            z = panel[k]["relative_" + label]
            if z is not None:
                residuals[label, heat].append(z)
    medians = {k: median(v) for k, v in residuals.items()}
    for row in rows:
        k, ctx, heat = identity(row), context(row), row.get("race")
        f = panel[k]
        for label in ARMS[arm]:
            f["peer_" + label] = f["day_" + label] = None
            v = speeds(row)[label]
            if v is None or heat is None:
                continue
            rivals = [speed for other, speed in heat_speeds[ctx, heat, label].items() if other != k]
            others = [z for (seg, h), z in medians.items() if seg == label and h != heat]
            if rivals:
                f["peer_" + label] = v - median(rivals)
            if others and f["relative_" + label] is not None:
                f["day_" + label] = f["relative_" + label] - median(others)


def profiles(rows, target_day, arm):
    """Fit par through the preceding historical day; group opposing starts by verified heat."""
    unique_rows, _ = unique(rows, target_day)
    by_day = defaultdict(list)
    for key, row in sorted(unique_rows.items()):
        by_day[row["date"]].append(row)
    result, history = {}, defaultdict(lambda: [0, 0.0, 0.0])
    labels = ARMS[arm]
    for day, starts in sorted(by_day.items()):
        tracks = defaultdict(list)
        for row in starts:
            ctx = context(row)
            raw = speeds(row)
            f = result[identity(row)] = dict.fromkeys(feature_names(arm))
            for label in labels:
                v = raw[label]
                if arm == "B":
                    f["missing_" + label] = int(v is None)
                n, total, squares = history[ctx, label]
                if v is not None and n >= 5 and ctx[2] in ("firm", "good", "soft", "heavy", "synthetic"):
                    sd = math.sqrt(max(0.0, squares / n - (total / n) ** 2))
                    if sd > 1e-6:
                        f["relative_" + label] = (v - total / n) / sd
            f["peak_kmh"] = max((raw[k] for k in labels if raw[k] is not None), default=None)
            f["peak"] = max((f["relative_" + k] for k in labels if f["relative_" + k] is not None), default=None)
            f["acceleration"] = max(
                (raw[b] - raw[a] for a, b in zip(labels, labels[1:]) if raw[a] is not None and raw[b] is not None),
                default=None,
            )
            for k, name in ((labels[-2], "finish_change"), (labels[0], "late_minus_early")):
                if raw[labels[-1]] is not None and raw[k] is not None:
                    f[name] = raw[labels[-1]] - raw[k]
            tracks[ctx[0]].append(row)
        for group in tracks.values():
            heat_context(group, result, arm)
        for row in starts:
            ctx, raw = context(row), speeds(row)
            for label in labels:
                v = raw[label]
                if v is not None:
                    m = history[ctx, label]
                    m[0] += 1
                    m[1] += v
                    m[2] += v * v
    return result


def history_at(priors, target):
    cutoff = (date.fromisoformat(target) - timedelta(days=3)).isoformat()
    return sorted((r for r in priors if r["date"] <= cutoff), key=lambda r: r["date"], reverse=True)


def recent(priors, profiles_by_key, horse, target, distance, going, arm):
    """Aggregate only measured features with the engine's relative observation weights."""
    columns = feature_names(arm)
    rows = []
    for r in sorted(priors, key=lambda x: x["date"], reverse=True):
        ident = identity(r)
        if ident[0] == horse and ident in profiles_by_key and r["date"] < target:
            rows.append(r)
        if len(rows) == 6:
            break
    if not rows or not distance:
        return dict.fromkeys(columns)
    keys = [(venue_key(r["track"]), r["date"], r.get("race"), r["distance"]) for r in rows]
    lookup = {(k, horse): {"going": condition_key(r["condition"]), "A": 0.0} for k, r in zip(keys, rows)}
    totals, weights = defaultdict(float), defaultdict(float)
    for k, r in zip(keys, rows):
        # aggregate of a one-hot observation gives its normalized engine weight.
        lookup[k, horse]["A"] = 1.0
        weight = aggregate(keys, horse, target, distance, going, lookup)[0]["A"]
        lookup[k, horse]["A"] = 0.0
        f = dict(profiles_by_key[identity(r)])
        if k[3] == distance:
            f["same_distance_peak"] = f["peak_kmh"]
        if going and lookup[k, horse]["going"] == going:
            f["same_going_peak"] = f["peak_kmh"]
        for label, value in f.items():
            if value is not None:
                totals[label] += weight * value
                weights[label] += weight
    return {k: totals[k] / weights[k] if weights[k] else None for k in columns}
