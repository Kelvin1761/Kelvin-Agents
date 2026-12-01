"""EXP-20261201-23: research-only walk-forward primitives; no production writes."""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

STATS = ("pts", "reb", "ast", "fg3m")
ARMS = ("C0", "C1", "C2", "C3", "C4")
FROZEN = {"pts": -0.2285, "reb": -0.1958, "ast": -0.1767, "fg3m": -0.0545}


def logit(p):
    p = np.clip(np.asarray(p, dtype=float), .02, .98)
    return np.log(p / (1 - p))


def design(rows, arm):
    stats = np.array([STATS.index(r["stat"]) for r in rows])
    intercept = np.eye(4)[stats]
    market = logit([1 / r["price"] for r in rows])
    source = logit([r["s"] if arm == "C4" else r["s2"] for r in rows])
    if arm == "C2":
        return np.column_stack((intercept, intercept * market[:, None], intercept * source[:, None]))
    if arm == "C3":
        return np.column_stack((intercept, market, logit([r["s"] for r in rows]), source))
    return np.column_stack((intercept, market, source))


def predict(training, target, arm):
    if arm not in ARMS:
        raise ValueError(arm)
    if arm == "C0":
        z = np.array([FROZEN[r["stat"]] for r in target])
        z += .6514 * logit([1 / r["price"] for r in target])
        z += .3494 * logit([r["s2"] for r in target])
        return expit(z)
    if not training or not target:
        raise ValueError("empty training or target")
    if max(r["day"] for r in training) >= min(r["day"] for r in target):
        raise ValueError("training must precede target")
    x = design(training, arm)
    y = np.array([r["y"] for r in training])
    if set(y) != {0, 1} or set(r["stat"] for r in training) != set(STATS):
        raise ValueError("training needs both outcomes and all four stats")
    penalty = np.r_[np.zeros(4), np.ones(x.shape[1] - 4)] if arm == "C2" else np.zeros(x.shape[1])

    def objective(coef):
        z = x @ coef
        loss = np.logaddexp(0, z).sum() - y @ z + .5 * np.dot(penalty * coef, coef)
        grad = x.T @ (expit(z) - y) + penalty * coef
        return loss, grad

    result = minimize(objective, np.zeros(x.shape[1]), jac=True, method="BFGS")
    if not result.success:
        raise RuntimeError(f"{arm} fit failed: {result.message}")
    return expit(design(target, arm) @ result.x)


def bootstrap_holm(rows, seed=20261201, draws=2000):
    """Rows contain day and paired candidate-minus-baseline losses for all arms."""
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["day"]].append([row[a] for a in ARMS])
    days = sorted(grouped)
    if len(days) < 2:
        raise ValueError("at least two evaluation days required")
    sums = np.array([np.sum(grouped[d], axis=0) for d in days])
    counts = np.array([len(grouped[d]) for d in days])
    observed = sums.sum(axis=0) / counts.sum()
    rng = np.random.default_rng(seed)
    sample = rng.integers(0, len(days), size=(draws, len(days)))
    boot = sums[sample].sum(axis=1) / counts[sample].sum(axis=1)[:, None]
    # Null-centred bootstrap, one-sided H1: delta < 0; plus-one correction.
    p = (1 + (boot - observed >= -observed).sum(axis=0)) / (draws + 1)
    order = np.argsort(p, kind="stable")
    adjusted = np.empty(len(ARMS))
    previous = 0.0
    for rank, idx in enumerate(order):
        previous = max(previous, min(1.0, p[idx] * (len(ARMS) - rank)))
        adjusted[idx] = previous
    result = {}
    for rank, idx in enumerate(order):
        alpha = .05 / (len(ARMS) - rank)
        result[ARMS[idx]] = {"delta": float(observed[idx]),
                             "ci95": np.quantile(boot[:, idx], [.025, .975]).tolist(),
                             "p_holm": float(adjusted[idx]),
                             "holm_upper": float(np.quantile(boot[:, idx], 1 - alpha))}
    return result
