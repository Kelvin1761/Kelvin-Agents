"""EXP-20261220-117. Test measured cumulative speeds only; no future mobile reconstruction."""
from collections import Counter
from datetime import date
import math
from statistics import mean

import numpy as np

import dns_outcomes
from leading_window import TAILS
from mobile_official_clock import intervals
from paired_mobile_clock import CAPTURE
import strict_walk as w


def markers(tree, distance):
    """First-to-marker speed relative to this race's verified finishers with valid splits."""
    raw = {k: {} for k in TAILS}
    distance = int(distance)
    seen = set()
    for horse in tree.findall("./Horses/HorseSummary"):
        if dns_outcomes.state(horse) != "Finished":
            continue
        code = horse.attrib['HorseCode']
        if not code or code in seen:
            raise ValueError("ambiguous horse")
        seen.add(code)
        seq = intervals(horse)
        if not seq or seq[-1]['end_m'] != distance:
            continue
        elapsed = 0.
        for p in seq:
            elapsed += p['seconds']
            remaining = distance-p['end_m']
            if remaining in raw and p['end_m'] >= 100:
                if not math.isfinite(elapsed) or elapsed <= 0:
                    raise ValueError("invalid time")
                raw[remaining][code] = p["end_m"]/elapsed
    values = {code: {} for code in seen}
    for k, speeds in raw.items():
        if len(speeds) < 3:
            continue
        baseline = mean(speeds.values())
        for code, v in speeds.items():
            values[code][str(k)] = v/baseline-1
    return values


def build(root):
    data = dns_outcomes.audit(root/'latest.json', root, expect_capture_sha256=CAPTURE,
                              prior_measure=markers)
    if data['selection_capture_sha256'] != CAPTURE or data['capture_digest_status'] != 'matched_expected':
        raise ValueError('unknown snapshot')
    return data


def eligible(data, tail):
    if type(tail) is not int or tail not in TAILS:
        raise ValueError("invalid window")
    if data.get('selection_capture_sha256') != CAPTURE or data.get('capture_digest_status') != 'matched_expected':
        raise ValueError("unverified source selection")
    rows = w.validate(data, dns=True)
    result = []
    for row in rows:
        if any(row.get(k) is None for k in w.BASE):
            continue
        d = row.get("prior_markers") or {}
        if str(tail) not in d:
            continue
        value = w.number(d[str(tail)])
        if row["prior_distance_m"] < tail+100 or value <= -1:
            raise ValueError("invalid distance or relative speed")
        result.append(dict(row, prior_marker_relative=value))
    return result


def split(rows, day):
    test = [x for x in rows if x["target_day"] == day]
    train = [x for x in rows if x['target_day'] < day
             and w.capture_day(x['target_outcome_capture_utc']) < date.fromisoformat(day)]
    return train, test


def measure(train, test, label, cols):
    y = np.array([r[label] for r in train], dtype=float)
    actual = np.array([r[label] for r in test], dtype=float)
    prob, eta = w.fit_predict(w.features(train, cols), y, w.features(test, cols))
    pairs, concordant = w.compare(test, eta, label)
    return np.array([np.square(prob-actual).sum(), (np.logaddexp(0, eta)-actual*eta).sum(),
                     pairs, concordant], dtype=float)


def walk(data):
    daily, results, included = {}, {}, Counter()
    for k in TAILS:
        rows = eligible(data, k)
        included[k] = len(rows)
        for day in sorted({r["target_day"] for r in rows}):
            train, test = split(rows, day)
            if len(train) < 80 or len({r['target_day'] for r in train}) < 5:
                continue
            for label in w.LABELS:
                if len({r[label] for r in train}) != 2:
                    continue
                for flag in (0, 1):
                    base = w.STAGES[2:] if flag else ()
                    b = measure(train, test, label, base)
                    a = measure(train, test, label, (*base, "prior_marker_relative"))
                    ref = measure(train, test, label, (*base, w.STAGES[0]))
                    if not a[2] == b[2] == ref[2]:
                        raise ValueError("unpaired predictions")
                    key = k, label, flag
                    values = [len(test), b[0], a[0], ref[0], a[1]-b[1], b[2], a[3]-b[3]]
                    results.setdefault(key, []).append(values)
                    daily.setdefault(day, {})[key] = [len(test), round(float(b[0]), 9), round(float(a[0]), 9)]
    keys = [(k, y, f) for k in TAILS for y in w.LABELS for f in (0, 1)]
    summary = []
    for k in keys:
        if not results.get(k):
            summary.append(None)
            continue
        n, b, a, ref, nll, pairs, delta = np.array(results[k]).sum(0)
        summary.append(dict(key=k, cohort=included[k[0]], days=len(results[k]), n=int(n),
                            base=b/n, augmented=a/n, first=ref/n, brier_delta=(a-b)/n,
                            nll_delta=nll/n, pairs=int(pairs), order_delta=delta/pairs if pairs else None))
    if len(results) > 16:
        raise ValueError("unexpected comparison")
    sums = [[v for k in keys for v in row.get(k, (0, 0., 0.))] for _, row in sorted(daily.items())]
    return {"summary": summary, "cohort": dict(included), "daily": sums}
