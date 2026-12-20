"""EXP-20261219-13. Strictly exploratory, isolated from production and forward work."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import math
from pathlib import Path
import re
import statistics as st
import sys

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ft_rerun_b2 import DEV_SHA, _norm, accepted_fields, dev_roster  # noqa: E402
from au_racing_engine import full_time_speed as ft  # noqa: E402

RESULTS_SHA = "e6b007954c4658592361e5c57fd4b667a849fd96ae86add18d0fcf19510a3093"
MIN_PRIORS, MIN_FIELD, WARMUP, BLOCK = 2, 4, 14, 7
ARMS = ("ability", "place_history", "within_race", "context")
# A fixed common mask controls for the simple information that past results exist.


def inputs(pack: Path, raw: Path):
    roster = dev_roster(pack)
    if hashlib.sha256(raw.read_bytes()).hexdigest() != RESULTS_SHA:
        raise ValueError("wrong development results")
    buf = pack.read_bytes()
    if hashlib.sha256(buf).hexdigest() != DEV_SHA:
        raise ValueError("roster changed")
    races = json.loads(buf)["races"]
    counts, sources, events, candidates = Counter(), Counter(), [], defaultdict(list)
    for key, rows, dist, _, times, names, pos, clear in accepted_fields(raw, roster, counts, sources):
        if not clear:
            counts["flagged_fields"] += 1
            continue
        conditions = {ft.condition_key(r["Condition"]) for r in rows}
        if len(conditions) != 1 or not 800 <= dist <= 4000:
            counts["inconsistent_context"] += 1
            continue
        day, track, no = key
        context = (track, day, no, dist)
        candidates[day].extend(names)
        events.append({"date": day, "track": track, "key": context, "distance": dist,
                       "going": conditions.pop(), "total": st.median(times),
                       "rows": [{"horse": name, "distance": dist, "time": t, "pos": p}
                                for name, t, p in zip(names, times, pos)]})
    repeats = {d: {name for name, count in Counter(ns).items() if count > 1} for d, ns in candidates.items()}
    for e in events:
        e["ambiguous"] = repeats[e["date"]]
    counts["duplicate_horse_dates"] = sum(map(len, repeats.values()))
    counts["input_races"] = len(races)
    counts["history_fields"] = len(events)
    return races, events, counts


def history(events, cutoff):
    before = [e for e in events if e["date"] < cutoff]
    lookup, available = ft.context_lookup(before, cutoff)
    runs = defaultdict(list)
    rank, relative = {}, {}
    if not lookup:
        return runs, (rank, relative, lookup), available
    for e in sorted(before, key=lambda x: x["date"], reverse=True):
        for r in e["rows"]:
            name = r["horse"]
            if name in e["ambiguous"]:
                continue
            runs[name].append(e["key"])
            key = (e["key"], name)
            rank[key] = {"A": 1 - (r["pos"]-1) / (len(e["rows"])-1), "going": e["going"]}
            relative[key] = {"A": 1 - r["time"]/e["total"], "going": e["going"]}
    return runs, (rank, relative, lookup), available


def orthogonal(values, mask, ability, position):
    out = np.zeros(len(ability))
    if mask.sum() < MIN_FIELD:
        return out
    controls = np.column_stack((np.ones(len(ability)), ability, position))[mask]
    x = np.asarray(values, dtype=float)[mask]
    residual = x - controls @ np.linalg.lstsq(controls, x, rcond=None)[0]
    if np.std(residual) > 1e-9:
        out[mask] = ft.zscores(residual)
    return out


def projections(ability, signals, reliability):
    """Return four comparable log-strength vectors. Missing horses never get a bonus."""
    mask = np.asarray(reliability) > 0
    baseline = np.array(ability, dtype=float) * .1
    out = np.tile(baseline, (len(ARMS), 1))
    if mask.sum() >= MIN_FIELD:
        pos = np.array(ft.zscores(signals[0]))
        scale = .1 * np.asarray(reliability)
        out[1:] += scale * pos
        for i, column in enumerate(signals[1:], 2):
            out[i] += scale * orthogonal(column, mask, baseline, pos)
    if not np.isfinite(out).all() or np.any(out[:, ~mask] != baseline[~mask]):
        raise ValueError("unexpected contribution")
    return out, int(mask.sum())


def predict(race, state):
    day = race["date"]
    field = race["rows"]
    if len(field) != race["field"] or len(field) < 2:
        raise ValueError("invalid field")
    names = [_norm(r["name"]) for r in field]
    if "" in names or len(set(names)) != len(field):
        raise ValueError("ambiguous horse")
    dist, = {int(re.fullmatch(r"([1-9][0-9]*)m?", str(r["distance"]))[1]) for r in field}
    condition, = {ft.condition_key(r["going"]) for r in field}
    if not 800 <= dist <= 4000:
        raise ValueError("invalid distance")
    runs, tables = state
    signals = [[], [], []]
    reliability = []
    for name in names:
        prior = runs.get(name, [])[:6]
        if any(k[1] >= day for k in prior):
            raise ValueError("future evidence")
        values, weight = [], 0
        if len(prior) >= MIN_PRIORS:
            for table in tables:
                obs, n, cert = ft.aggregate(prior, name, day, dist, condition, table)
                if n != len(prior) or not math.isfinite(obs["A"]):
                    raise ValueError("inconsistent history")
                values.append(obs["A"])
                weight = cert["A"]
        else:
            values = [None] * 3
        for column, value in zip(signals, values):
            column.append(value)
        reliability.append(weight)
    return projections([float(h["ability"]) for h in field], signals, reliability)


def evaluate(race, log_strength):
    # Labels enter only after prediction, never to form a runner's history.
    positions = [r["pos"] for r in race["rows"]]
    if positions.count(1) != 1:
        return None
    winner = positions.index(1)
    leaders = np.argmax(log_strength, axis=1)
    losses = np.logaddexp.reduce(log_strength, axis=1) - log_strength[:, winner]
    wins = (leaders == winner).astype(int)
    placed = np.array([int(positions[n] in (1, 2, 3)) for n in leaders])
    return np.array([losses, wins, placed, (leaders != leaders[0]).astype(int)])


def run(pack, raw):
    races, events, counts = inputs(pack, raw)
    dates = sorted({r["date"] for r in races})
    if len(dates) != 110 or len(races) != 4213:
        raise ValueError("unexpected development population")
    days = []
    for i in range(WARMUP, len(dates), BLOCK):
        runs, tables, size = history(events, dates[i])
        if size < 100 or not runs:
            raise ValueError("missing prior dates")
        for day in dates[i:i+BLOCK]:
            result = np.zeros((2, 4, len(ARMS)))
            n = [0, 0]
            for race in (r for r in races if r["date"] == day):
                rows = race["rows"]
                counts["test_races"] += 1
                try:
                    pred, measured = predict(race, (runs, tables))
                except (ValueError, TypeError, KeyError, AttributeError) as exc:
                    # Malformed fields have to be accounted for, not filled with zeroes.
                    if str(exc) in ("future evidence", "inconsistent history", "unexpected contribution"):
                        raise
                    counts["invalid_field"] += 1
                    continue
                metrics = evaluate(race, pred)
                if metrics is None:
                    counts["no_unique_winner"] += 1
                    continue
                counts["horses"] += len(rows)
                counts["two_prior"] += measured
                n[0] += 1
                result[0] += metrics
                if measured >= MIN_FIELD:
                    n[1] += 1
                    result[1] += metrics
            days.append({"n": n, "metrics": result.tolist()})
        print(f"completed {len(days)} test days", file=sys.stderr, flush=True)
    total = np.sum([d["metrics"] for d in days], axis=0)
    samples = np.sum([d["n"] for d in days], axis=0)
    if len(days) != 96 or samples[0] + counts["invalid_field"] + counts["no_unique_winner"] != counts["test_races"]:
        raise ValueError("incomplete accounting")
    if min(samples) == 0:
        raise ValueError("empty study population")
    return {"arms": ARMS, "counts": dict(counts), "races": samples.tolist(), "days": days,
            "metrics": ["win_log_loss", "top_win", "top_three", "leader_change"],
            "means": (total/samples[:, None, None]).tolist(), "promotion_allowed": False}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dev", type=Path, required=True)
    ap.add_argument("--results", type=Path, required=True)
    args = ap.parse_args()
    print(json.dumps(run(args.dev, args.results), allow_nan=False))
