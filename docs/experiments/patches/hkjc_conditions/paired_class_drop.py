"""EXP-216. Same-race matched residuals, no pricing, rating change or odds fitting."""
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

import numpy as np

import class_probability as rules
import dataset
import handicap
import straight

COMPARISONS = {"same_two": (True, True), "same_any": (False, True),
               "all_two": (True, False), "all_any": (False, False)}


def comparable(e, r, two):
    prev = r.get("prev")
    return bool(e["grade"] and prev and prev.get("grade") == e["grade"]
                and (not two or rules._two_drops(r)))


def pair(e, targets, two, capped):
    controls = [r for r in e["runners"] if comparable(e, r, two)]
    by_number = {r["n"]: r for r in e["runners"]}
    def distance(a, b):
        return max(a, b) / min(a, b)
    matches = sorted((distance(t["p"], c["p"]), t["n"], c["n"]) for t in targets for c in controls)
    used = set()
    for ratio, a, b in matches:
        if capped and ratio > rules.HIGH:
            break
        if a in used or b in used:
            continue
        used.update((a, b))
        yield by_number[a], by_number[b]


def record(e, t, c):
    tw, cw = int(t["finish"] == 1), int(c["finish"] == 1)
    return dict(date=e["date"], race=e["race"], season=handicap._season(e["date"]),
                rank="first" if t["rank"] == 1 else ("next_two" if t["rank"] <= 3 else "rest"),
                tp=t["p"], cp=c["p"], tw=tw, cw=cw,
                relative=(tw + cw) * (t["p"] / (t["p"] + c["p"])),
                diff=tw - t["p"] - (cw - c["p"]))


def summary(rows):
    n = len(rows)
    return dict(n=n, races=len({(r["date"], r["race"]) for r in rows}),
                days=len({r["date"] for r in rows}),
                expected=[math.fsum(r[col] for r in rows) for col in ("tp", "cp")],
                wins=[sum(r[col] for r in rows) for col in ("tw", "cw")],
                conditional_expected=math.fsum(r["relative"] for r in rows),
                diff=math.fsum(r["diff"] for r in rows) / n if n else None)


def calendar_ci(days, samples, trials=20000, block=8):
    """Paired circular day blocks within seasons, preserving empty days."""
    keys = tuple(samples)
    days = sorted(days)
    if len(set(days)) != len(days) or not days or min(block, trials) < 1:
        raise ValueError("invalid calendar")
    offsets = {d: i for i, d in enumerate(days)}
    by_day = np.zeros((len(days), len(keys), 2), dtype=np.float64)
    for col, key in enumerate(keys):
        for r in samples[key]:
            if r["date"] not in offsets or not math.isfinite(r["diff"]):
                raise ValueError("invalid matched observation")
            by_day[offsets[r["date"]], col] += [r["diff"], 1]
    groups = defaultdict(list)
    for day, index in offsets.items():
        groups[handicap._season(day)].append(index)
    rng = np.random.default_rng(20261220)
    values = []
    for start in range(0, trials, 256):
        n = min(256, trials - start)
        totals = np.zeros((n, len(keys), 2))
        for group in groups.values():
            m = len(group)
            ix = rng.integers(m, size=(n, math.ceil(m / block), 1))
            indices = ((ix + np.arange(block)) % m).reshape(n, -1)[:, :m]
            totals += by_day[np.asarray(group)[indices]].sum(axis=1)
        values.append(np.divide(totals[:, :, 0], totals[:, :, 1],
                                out=np.full((n, len(keys)), np.nan), where=totals[:, :, 1] > 0))
    values = np.concatenate(values)
    tail = .025 / len(keys)
    return {k: np.quantile(values[:, i], [tail, 1-tail]).tolist()
            if np.isfinite(values[:, i]).all() else None for i, k in enumerate(keys)}


def analyse(days, events):
    events = handicap._validate(events)
    eligible = [d for d in days if d >= dataset.replay.TARGET_START]
    samples = {k: [] for k in COMPARISONS}
    total = 0
    for event in events:
        if event["date"] < dataset.replay.TARGET_START:
            continue
        _, probs = straight._validate(event)
        if probs is None or event["date"] not in eligible:
            raise ValueError("missing probabilities or calendar day")
        targets = [r for r in event["runners"] if rules._drop(event, r) and rules._two_drops(r)]
        total += len(targets)
        for label, flags in COMPARISONS.items():
            samples[label].extend(record(event, t, c) for t, c in pair(event, targets, *flags))
    if len(eligible) != 264 or total != 1154:
        raise ValueError("cohort changed")
    intervals = calendar_ci(eligible, samples)
    result = {}
    for label, rows in samples.items():
        sections = {col: {val: summary([r for r in rows if r[col] == val])
                          for val in sorted({r[col] for r in rows})} for col in ["season", "rank"]}
        result[label] = dict(summary(rows), interval=intervals[label], **sections)
    return dict(n=total, eligible_for_promotion=False, contrasts=result)


def run(root):
    days, pack, events, _ = dataset.load_inputs(root)
    if (len(days) != 352 or len(events) != 3156 or len(pack) != 3156 or
            dataset.monthly_probabilities(events, pack) != 33):
        raise ValueError("changed development inventory")
    return analyse(days, events)


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True, allow_nan=False))
