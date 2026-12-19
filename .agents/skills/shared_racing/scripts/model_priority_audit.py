"""AU development-only study of preserving the model leader in price-assisted quinellas.

No per-race recommendations, result files, held-out data or stakes. All prices
and eligibility checks come from the paired historical sensitivity replay.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from exotic_probability import joint
from quinella_sensitivity import run as paired_replay

PRICE_INDEX = "704d5e0ad154e9454608a511ab94e8da47216f75b5ae5a1b9bfebd98395e282b"
MODEL_SHARE = .6
METHODS = ("model", "power", "ranked", "partner")
METRICS = ("q_nll", "win_nll", "anchored_hit", "partner_changed", "win_leader_changed",
           "leader_top2_brier", "anchored_hit_probability", "order_ties")
DIFFERENCES = ("ranked_model_q", "ranked_power_q", "partner_model_q", "partner_power_q",
               "ranked_model_win", "partner_model_hit", "partner_power_hit")


def _vector(values):
    a = np.asarray(values, dtype=float)
    if (a.ndim != 1 or len(a) < 2 or not np.all(np.isfinite(a)) or np.min(a) <= 0
            or a.max() >= 1 or abs(a.sum() - 1.) > 1e-9):
        raise ValueError("invalid probability vector")
    return a


def preserve_order(model, market):
    """Equal-weight isotonic projection onto model ordering. Exact model ties remain tied."""
    m, p = _vector(model), _vector(market)
    if len(m) != len(p):
        raise ValueError("different field size")
    order = np.argsort(-m, kind="stable")
    target = (MODEL_SHARE * m + (1 - MODEL_SHARE) * p)[order]
    levels = m[order]
    blocks = []
    i = 0
    while i < len(m):
        j = i + 1
        while j < len(m) and levels[j] == levels[i]:
            j += 1
        blocks.append((target[i:j].sum(), j - i))
        while len(blocks) > 1:
            a, n = blocks[-2]
            b, k = blocks[-1]
            if a / n >= b / k:
                break
            blocks[-2:] = [(a + b, n + k)]
        i = j
    out = np.empty_like(m)
    out[order] = np.concatenate([np.full(n, a/n) for a, n in blocks])
    if np.any(np.diff(out[order]) > 1e-14):
        raise ValueError("order inversion")
    return _vector(out)


def _ordered(f):
    order, weights = joint(f, 1.)
    matrix = np.zeros((len(f), len(f)))
    matrix[order[:, 0], order[:, 1]] = weights
    return matrix


def distributions(model, market):
    """Return each win vector and the two *ordered* finish probabilities."""
    m, p = _vector(model), _vector(market)
    ranked = preserve_order(m, p)
    lm, lp = _ordered(m), _ordered(p)
    # Use a convex combination of the two second-place conditionals.
    # Keep P(first=i) exactly equal to the original model.
    partner = MODEL_SHARE * lm + (1 - MODEL_SHARE) * (m / p)[:, None] * lp
    result = {"model": (m, lm), "power": (p, lp), "ranked": (ranked, _ordered(ranked)), "partner": (m, partner)}
    for f, matrix in result.values():
        if (not np.all(np.isfinite(matrix)) or np.any(matrix < 0) or np.any(np.diag(matrix))
                or not np.allclose(matrix.sum(axis=1), f, atol=1e-10, rtol=0)):
            raise ValueError("wrong winner marginal")
    return result


def evaluate(model, market, first, second):
    m = _vector(model)
    if first == second or min(first, second) < 0 or max(first, second) >= len(m):
        raise ValueError("bad result")
    if np.sum(m == m.max()) != 1:
        raise ValueError("model leader tied")
    priority = np.argsort(-m, kind="stable")
    leader = priority[0]
    leader_hit = int(leader in (first, second))
    out = {}
    for name, (win, ordered) in distributions(m, market).items():
        q = ordered + ordered.T
        # In a tie, the original model order wins. The banker never changes.
        leg = priority[np.argmax(q[leader, priority])]
        win_top = priority[np.argmax(win[priority])]
        pair_hit = int({leader, leg} == {first, second})
        out[name] = np.array([-np.log(q[first, second]), -np.log(win[first]), pair_hit,
                              int(leg != priority[1]), int(win_top != leader),
                              (q[leader].sum() - leader_hit)**2, q[leader, leg],
                              int(np.sum(win == win.max()) > 1)])
    if any(not np.isfinite(v).all() for v in out.values()):
        raise ValueError("invalid objective")
    return out


def contrasts(results):
    m, p, r, a = (results[k] for k in METHODS)
    return np.array([r[0]-m[0], r[0]-p[0], a[0]-m[0], a[0]-p[0],
                     r[1]-m[1], a[2]-m[2], a[2]-p[2], 1.])


def run(source, price_audit, root):
    daily = defaultdict(lambda: np.zeros(len(DIFFERENCES)+1))
    totals = {k: np.zeros(len(METRICS)) for k in METHODS}

    def record(day, model, market, first, second):
        observed = evaluate(model, market, first, second)
        daily[day] += contrasts(observed)
        for k in METHODS:
            totals[k] += observed[k]

    paired = paired_replay(source, price_audit, root, observe=record)
    if (paired["price_index_sha256"] != PRICE_INDEX or len(daily) != paired["days"] or len(daily) != 86
            or sum(r[-1] for r in daily.values()) != paired["paired_races"] or paired["paired_races"] != 2422):
        raise ValueError("paired development data changed")
    results = {k: dict(zip(METRICS, (v/paired["paired_races"]).tolist())) for k, v in totals.items()}
    for k in ("model", "power"):
        if any(abs(results[k][metric]-paired["results"][k][metric]) > 1e-10 for metric in ("q_nll", "win_nll")):
            raise ValueError("baseline mismatch")
    return {"races": paired["paired_races"], "days": len(daily), "ignored": paired["ignored"],
            "price_index_sha256": PRICE_INDEX, "metrics": results, "differences": DIFFERENCES,
            "ordered_daily_sums": [daily[d].tolist() for d in sorted(daily)],
            "historical_only": True, "per_runner_identity_verified": False,
            "race_specific_pre_start_verified": False, "promotion_allowed": False, "roi_available": False}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("source", "price-audit", "au-root"):
        parser.add_argument("--"+flag, required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(run(args.source, args.price_audit, args.au_root), allow_nan=False, sort_keys=True))
