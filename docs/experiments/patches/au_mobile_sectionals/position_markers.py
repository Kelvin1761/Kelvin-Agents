"""EXP-20261220-120. Official in-run order, evaluated against common baselines."""
from collections import Counter
from math import isfinite
import re

import numpy as np

from marker_prediction import CAPTURE, dns_outcomes, markers, measure, split, w
from rq_split_quality import safe_seconds

ARMS = {
    "position": ("pos800",),
    "elapsed": ("speed800",),
    "position_elapsed": ("pos800", "speed800"),
    "two_positions": ("pos800", "pos400"),
}


def _position(horse, edge):
    chosen = []
    for s in horse.findall('./Sections/SectionSummary'):
        if float(s.attrib["CumulatedDistance"]) == edge:
            chosen.append(s)
    if len(chosen) != 1:
        raise ValueError("ambiguous boundary")
    [p] = chosen
    ranks, clocks = p.findall("./Rank"), p.findall("./IntermediateTime")
    if (len(ranks) != 1 or list(ranks[0]) or ranks[0].attrib
            or not re.fullmatch(r"[1-9][0-9]?", ranks[0].text or "")
            or len(clocks) != 1):
        raise ValueError("missing rank or clock")
    elapsed = safe_seconds(clocks[0].attrib['Time'])
    if not isfinite(elapsed) or elapsed <= 0:
        raise ValueError("invalid intermediate time")
    return int(ranks[0].text), elapsed


def recorded(tree, distance, counts):
    """Prior completed fields only. Do not renumber a partial set of participants."""
    distance = int(distance)
    values = markers(tree, distance)
    counts["examined"] += 1
    if len(values) < 3 or any(not {'400', '800'} <= set(v) for v in values.values()):
        counts['incomplete'] += 1
        return {}
    rows = {h.attrib["HorseCode"]: h for h in tree.findall("./Horses/HorseSummary")
            if dns_outcomes.state(h) == 'Finished'}
    if set(rows) != set(values):
        raise ValueError("inconsistent runner set")
    for k in (800, 400):
        try:
            group = sorted((*_position(h, distance-k), code) for code,h in rows.items())
        except (KeyError, ValueError, OverflowError):
            counts["bad_rank_or_time"] += 1
            return {}
        if [x[0] for x in group] != list(range(1, len(rows)+1)):
            counts['incomplete_order'] += 1
            return {}
        for (_,t1,c1), (_,t2,c2) in zip(group,group[1:]):
            if t1 > t2 or values[c1][str(k)]+1e-12 < values[c2][str(k)]:
                counts['order_conflict'] += 1
                return {}
        for rank, _, code in group:
            values[code]["pos"+str(k)] = (len(rows)-rank)/(len(rows)-1)
    counts['accepted'] += 1
    return values


def build(root):
    counts = Counter()
    data = dns_outcomes.audit(root/'latest.json', root, expect_capture_sha256=CAPTURE,
                              prior_measure=lambda tree, d: recorded(tree, d, counts))
    if data['selection_capture_sha256'] != CAPTURE or data['capture_digest_status'] != 'matched_expected':
        raise ValueError("wrong source")
    return data, dict(counts)


def usable(data):
    if data.get('selection_capture_sha256') != CAPTURE or data.get('capture_digest_status') != 'matched_expected':
        raise ValueError("source")
    out = []
    for row in w.validate(data, dns=True):
        markers = row.get("prior_markers")
        if not markers or any(row.get(k) is None for k in w.BASE):
            continue
        x, y, v = (w.number(markers[k]) for k in ("pos800", "pos400", "800"))
        if row["prior_distance_m"] < 900 or not (0 <= x <= 1 and 0 <= y <= 1 and -1 < v):
            raise ValueError("marker")
        out.append(dict(row, pos800=x, pos400=y, speed800=v))
    # Never let a randomly blinded cluster label determine numerical fit order.
    return sorted(out, key=lambda r: tuple(r[k] for k in (
        "target_day", *w.BASE, *w.STAGES, "pos800", "pos400", "speed800", *w.LABELS)))


def walk(data):
    rows = usable(data)
    keys = [(label, flag, arm) for label in w.LABELS for flag in (0, 1) for arm in ARMS]
    entries = {key: [] for key in keys}
    days = []
    for day in sorted({r["target_day"] for r in rows}):
        train, test = split(rows, day)
        if (len(train) < 80 or len({r['target_day'] for r in train}) < 5
                or any(len({r[label] for r in train}) != 2 for label in w.LABELS)):
            continue
        daily = []
        for label in w.LABELS:
            for flag in (0,1):
                base = w.STAGES[2:] if flag else ()
                b = measure(train, test, label, base)
                for arm, cols in ARMS.items():
                    a = measure(train, test, label, (*base,*cols))
                    if a[2] != b[2]:
                        raise ValueError("not paired")
                    daily.extend([len(test), round(float(b[0]), 9), round(float(a[0]), 9)])
                    entries[label,flag,arm].append([len(test), b[0], a[0], a[1]-b[1], b[2], a[3]-b[3]])
        days.append(daily)
    summary = []
    if days:
        for key,block in entries.items():
            n,b,a,nll,pairs,delta = np.asarray(block).sum(0)
            summary.append(dict(key=key, days=len(days), n=int(n), base=b/n, augmented=a/n,
                                brier_delta=(a-b)/n, nll_delta=nll/n, pairs=int(pairs),
                                order_delta=delta/pairs if pairs else None))
    return dict(cohort=len(rows), summary=summary, daily=days)
