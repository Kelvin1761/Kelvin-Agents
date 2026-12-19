"""EXP-20261220-21 local verification and aggregate builder."""
from collections import defaultdict
import math
import numpy as np

import rq_early_repeat as sample
from rq_resample import validate, METRICS


def aggregate(paired):
    groups = defaultdict(list)
    for _, previous, current in paired:
        groups[current["day"]].append((previous["values"], current["values"]))
    rows = []
    for _, group in sorted(groups.items()):
        row = [len(group)]
        for i in range(3):
            values = [(a[i], b[i]) for a, b in group]
            row += [math.fsum(a for a, _ in values), math.fsum(b for _, b in values),
                    math.fsum(a*a for a, _ in values), math.fsum(b*b for _, b in values),
                    math.fsum(a*b for a, b in values)]
        rows.append(row)
    return rows


def direct(pairs):
    return [stage["correlation"] for stage in sample.describe(pairs).values()]


def coefficients(sums):
    n = sums[:, 0]
    stages = []
    for j in (1, 6, 11):
        sx, sy, xx, yy, xy = sums[:, j:j+5].T
        vx, vy = n*xx - sx*sx, n*yy - sy*sy
        with np.errstate(divide="ignore", invalid="ignore"):
            r = (n*xy-sx*sy)/(np.sqrt(vx)*np.sqrt(vy))
        stages.append(np.where((vx > 1e-14*n) & (vy > 1e-14*n), r, np.nan))
    a, b, c = stages
    return np.asarray([a, b, c, a-b, a-c, b-c]).T


def cpu(rows, draws=32768):
    validate(rows)
    x = np.asarray(rows, dtype=np.float64)
    rng = np.random.default_rng(20261221)
    result = {}
    for length in (1, 3):
        blocks = sum(np.roll(x, -i, axis=0) for i in range(length))
        counts = rng.multinomial(len(rows)//length, np.full(len(rows), 1/len(rows)), size=draws)
        sampled = coefficients(counts @ blocks)
        result[str(length)] = {
            k: {"quantiles": np.nanquantile(values, [.025, .50, .975]).tolist(),
                "missing": int(sum(~np.isfinite(values)))}
            for k, values in zip(METRICS, sampled.T)}
    return result


def check(metadata, root):
    pairs, counts, _ = sample._read_pairs(metadata, root)
    required = {"verified_zips": 118, "events": 883, "valid_records": 8172,
                "pairs": 105, "horses": 102, "next_days": 18, "previous_days": 16}
    if any(counts[k] != v for k, v in required.items()):
        raise ValueError("unexpected population")
    rows = aggregate(pairs)
    validate(rows)
    seen = {}
    for p in sorted(pairs, key=lambda p:p[2]["day"]):
        seen.setdefault(p[0], p)
    loo = [direct([p for p in pairs if p[2]["day"] != day]) for day in sorted({p[2]["day"] for p in pairs})]
    if not np.allclose(direct(pairs), coefficients(np.sum(rows, axis=0)[None, :])[0, :3],
                       rtol=0, atol=1e-10):
        raise ValueError("paired observation mismatch")
    return rows, {"n": len(pairs), "days": len(rows), "min_per_day": min(r[0] for r in rows),
                  "max_per_day": max(r[0] for r in rows),
                  "full": direct(pairs), "one_per_horse": direct(list(seen.values())),
                  "loo_min": np.min(loo, axis=0).tolist(), "loo_max": np.max(loo, axis=0).tolist(),
                  "cpu": cpu(rows)}
