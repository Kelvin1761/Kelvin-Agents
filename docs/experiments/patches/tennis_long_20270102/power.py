"""Design sensitivity from sealed dev covariates and historical day totals only."""
import json
import math
import sys
from collections import Counter
from pathlib import Path
from statistics import NormalDist

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tennis_event_reuse_20261230"))
from incumbent import MODEL, RESULTS, SCRATCH, gate, sha

FIRST, LAST = "2023-04-10", "2025-12-17"
MAIN = {"ATP_250", "ATP_500", "ATP_1000", "ATP_FINALS", "GRAND_SLAM"}
EFFECT = .001
DRAWS, SEED = 5000, 20261229


def cohorts(table, scoring):
    """Use only the sealed match identity, date, tour and tier; outcomes are unnecessary."""
    meta = {}
    for mid, day, tour, tier in table:
        if mid in meta:
            raise ValueError(f"duplicate table identity {mid}")
        meta[mid] = day, tour, tier
    counts = {name: Counter() for name in ("all", "all_atp", "primary", "challenger", "wta")}
    seen = set()
    for mid, day in scoring:
        if mid in seen or mid not in meta or meta[mid][0] != day or not FIRST <= day <= LAST:
            raise ValueError(f"duplicate, missing or inconsistent scoring identity/date {mid} {day}")
        seen.add(mid)
        _, tour, tier = meta[mid]
        counts["all"][day] += 1
        if tour == "WTA":
            counts["wta"][day] += 1
        elif tour == "ATP":
            counts["all_atp"][day] += 1
            if tier in MAIN or tier == "CHALLENGER":
                counts["primary"][day] += 1
            if tier == "CHALLENGER":
                counts["challenger"][day] += 1
        else:
            raise ValueError(f"unexpected tour for {mid}")
    return counts


def historical_se(delta, counts):
    """Resample published day totals directly; row-level M was never archived."""
    sums = np.asarray(delta, dtype=float)
    n = np.asarray(counts)
    if (sums.shape != n.shape or sums.ndim != 1 or n.size < 2 or
            not np.isfinite(sums).all() or not np.issubdtype(n.dtype, np.integer) or (n <= 0).any()):
        raise ValueError("incomplete historical daily totals")
    draws = np.random.default_rng(SEED).integers(0, n.size, (DRAWS, n.size))
    averages = sums[draws].sum(axis=1) / n[draws].sum(axis=1)
    return float(averages.std())


def sensitivity(reference, target, se):
    def effective(n):
        return sum(n) ** 2 / sum(v * v for v in n)
    if (len(reference) != len(target) or sum(v > 0 for v in target) < 2 or
            any(b < 0 or a < b or a <= 0 for a, b in zip(reference, target)) or
            not math.isfinite(se) or se < 0):
        raise ValueError("invalid target counts or historical uncertainty")
    total = sum(target)
    ratio = max(math.sqrt(sum(reference) / total), math.sqrt(effective(reference) / effective(target)))
    projected = ratio * se
    critical = max(1.96, NormalDist().inv_cdf(1 - .05 / 2))
    power = NormalDist().cdf(EFFECT / projected - critical) if projected else 1.
    return dict(rows=total, days=sum(v > 0 for v in target), effective_days=effective(target),
                se=projected, pass_probability=power, effect_for_50pct=critical * projected)


def main():
    paths, hashes = gate.verified_inputs(SCRATCH / "dim-confirm-20261226/tennis2")
    walk = MODEL / "walk_forward_pred.csv"
    old = RESULTS / "tennis-alone-20261227-a/attempt-1/alone.json"
    man = json.loads(gate.MANIFEST.read_bytes())["vs_production"]
    if hashes != man["inputs_sha256"] or sha(walk) != man["walk_forward_sha256"] or sha(old) != man["colab_result_sha256"]:
        raise ValueError("sealed dev inputs or past reference changed")
    counts = cohorts(((r["match_id"], r["date"], r["tour"], r["tier"]) for r in gate.csv_rows(paths)),
                     ((r["match_id"], r["date"]) for r in gate.csv_rows([walk])))
    days = sorted(counts["all"])
    result = json.loads(old.read_bytes())
    ref = result["n"]
    if [counts["all"][d] for d in days] != ref or (days[0], days[-1]) != (FIRST, LAST):
        raise ValueError("date totals disagree with the archived reference")
    se = historical_se(np.array(result["sums"]["A"]) - result["sums"]["M"], ref)
    out = {name: sensitivity(ref, [counts[name][d] for d in days], se) for name in ("primary", "all_atp")}
    out.update(reference_rows=sum(ref), reference_days=len(days), historical_se=se,
               challenger_rows=sum(counts["challenger"].values()), wta_rows=sum(counts["wta"].values()),
               ideal_gain=EFFECT, seed=SEED, draws=DRAWS, proceed=out["primary"]["pass_probability"] >= .5)
    print(json.dumps(out, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
