"""Frozen forward-only earliest-price evaluation; no live selection dependencies.

Input rows are already sealed and joined to results. A row represents one card
entry and contains decision_id, early_id, p_dec, p_early, winner_a, card_date
and match_week. Missing results are represented by winner_a=None.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from datetime import datetime, timezone

START_MONTH = "2026-12"
MIN_TRAIN = 100
MILESTONE = 1540


def _prob(z):
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    e = math.exp(z)
    return e / (1 + e)


def _offset(row):
    p = row["p_dec"]
    return math.log(p / (1 - p))


def _fit(rows):
    """One-dimensional unpenalised offset logistic MLE; 0 if unestimable."""
    if len(rows) < MIN_TRAIN:
        return 0.0
    # The score must cross zero at finite beta; otherwise there is separation
    # or no information. Bisection avoids Newton steps escaping on separation.
    def score(beta):
        return sum((r["winner_a"] - _prob(_offset(r) + beta * (r["p_dec"] - r["p_early"])))
                   * (r["p_dec"] - r["p_early"]) for r in rows)
    lo, hi = -1.0, 1.0
    for _ in range(60):
        if score(lo) > 0 and score(hi) < 0:
            break
        lo *= 2
        hi *= 2
    else:
        return 0.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if score(mid) > 0:
            lo = mid
        else:
            hi = mid
    beta = (lo + hi) / 2
    return beta if math.isfinite(beta) else 0.0


def _loss(z, y):
    # stable binary cross-entropy from a logit
    return max(z, 0) - y * z + math.log1p(math.exp(-abs(z)))


def _summary(rows, seed):
    if not rows:
        return None
    groups = defaultdict(list)
    for week, delta in rows:
        groups[week].append(delta)
    blocks = list(groups.values())
    rng = random.Random(seed)
    samples = []
    for _ in range(1000):
        draw = [rng.choice(blocks) for _ in blocks]
        samples.append(sum(map(sum, draw)) / sum(map(len, draw)))
    samples.sort()
    def percentile(q):
        pos = (len(samples) - 1) * q
        a = int(pos)
        return samples[a] + (samples[min(a + 1, len(samples) - 1)] - samples[a]) * (pos - a)
    return {"n": len(rows), "mean": sum(d for _, d in rows) / len(rows),
            "ci_low": percentile(.025), "ci_high": percentile(.975)}


def evaluate(rows, *, seed=0):
    """Evaluate only once 1,540 post-training observations are available.

    No intermediate coefficients, loss or bootstrap estimates are returned.
    Rows without a decision price do not enter the missing denominator.
    """
    eligible = [r for r in rows if r.get("decision_id") is not None]
    missing = sum(r.get("early_id") is None or r["early_id"] == r["decision_id"] for r in eligible)
    valid = [r for r in eligible if r.get("early_id") is not None
             and r["early_id"] != r["decision_id"] and r.get("winner_a") in (0, 1)
             and r["card_date"][:7] >= START_MONTH]
    for r in valid:
        if not (0 < r["p_dec"] < 1 and 0 < r["p_early"] < 1):
            raise ValueError("invalid sealed probability")
    test = [r for r in valid if r["card_date"][:7] > START_MONTH]
    result = {"denominator": len(eligible), "missing": missing,
              "missing_rate": missing / len(eligible) if eligible else None,
              "evaluable": len(test), "verdict": None}
    if len(test) < MILESTONE:
        return result
    deltas, subset = [], []
    for month in sorted({r["card_date"][:7] for r in test}):
        cutoff = datetime.fromisoformat(month + "-01T00:00:00+00:00")
        def settled_before(row):
            try:
                value = datetime.fromisoformat(str(row.get("settled_at")).replace("Z", "+00:00"))
                return value.tzinfo is not None and value.astimezone(timezone.utc) < cutoff
            except (ValueError, TypeError):
                return False
        beta = _fit([r for r in valid if r["card_date"][:7] < month and settled_before(r)])
        for r in (r for r in test if r["card_date"][:7] == month):
            x = r["p_dec"] - r["p_early"]
            z = _offset(r)
            d = _loss(z + beta * x, r["winner_a"]) - _loss(z, r["winner_a"])
            deltas.append((r["match_week"], d))
            if abs(x) > .03:
                subset.append((r["match_week"], d))
    result["overall"] = _summary(deltas, seed)
    result["triggered"] = _summary(subset, seed)
    result["verdict"] = "PASS" if result["overall"]["ci_high"] < 0 else "REJECT"
    return result
