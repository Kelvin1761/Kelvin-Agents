"""EXP-20261201-23: research-only walk-forward primitives; no production writes."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime

import numpy as np
from scipy.optimize import minimize
from scipy.special import expit

STATS = ("pts", "reb", "ast", "fg3m")
ARMS = ("C0", "C1", "C2", "C3", "C4")
FROZEN = {"pts": -0.2285, "reb": -0.1958, "ast": -0.1767, "fg3m": -0.0545}
MS2_START = "2026-11-29"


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
        # Scale the entire objective (including ridge) equally for numerical stability.
        return loss / len(y), grad / len(y)

    result = minimize(objective, np.zeros(x.shape[1]), jac=True, method="BFGS",
                      options={"gtol": 1e-8, "maxiter": 2000})
    if not result.success:
        raise RuntimeError(f"{arm} fit failed: {result.message}")
    return expit(design(target, arm) @ result.x)


def bootstrap_holm(rows, seed=20261201, draws=2000):
    """Rows contain day and paired candidate-minus-baseline losses for all arms."""
    grouped = defaultdict(list)
    for row in rows:
        if any(a not in row for a in ARMS):
            raise ValueError("missing arm prediction; report failures rather than judging")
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


def walk_forward(rows, start="2026-11-27"):
    """Return per-day, paired losses and explicit fit failures, without any I/O."""
    by_day = defaultdict(list)
    for row in rows:
        if row["day"] >= "2026-11-03":
            by_day[row["day"]].append(row)
    paired, failures = [], []
    for day in sorted(d for d in by_day if d >= start):
        training = [row for d in sorted(by_day) if d < day for row in by_day[d]]
        target = by_day[day]
        predictions = {}
        for arm in ARMS:
            try:
                predictions[arm] = predict(training, target, arm)
            except (ValueError, RuntimeError) as exc:
                failures.append({"day": day, "arm": arm, "reason": str(exc)})
        for index, row in enumerate(target):
            def loss(p):
                p = float(np.clip(p, 1e-15, 1 - 1e-15))
                return -math.log(p if row["y"] else 1 - p)
            base = loss(row["baseline"])
            paired.append({"day": day, "key": row["key"],
                           **{arm: loss(predictions[arm][index]) - base
                              for arm in predictions}})
    return paired, failures


def paired_legs(records, day):
    """Pair earliest production observations with settled legs; report exclusions.

    The caller supplies ledger records; this function performs no I/O. Selecting the
    observation precedes checking components so a later snapshot cannot fill gaps.
    """
    from collections import Counter

    models, settlements, model_times, settlement_times = {}, {}, {}, {}
    counts = Counter()
    for row in records:
        kind = row.get("row_type")
        if kind not in ("model_obs", "settlement"):
            continue
        if row.get("target_date", day) != day:
            counts["wrong_target_date"] += 1
            continue
        try:
            key = (row["game_tag"], row["player"], row["market"], float(row["line"]))
        except (KeyError, TypeError, ValueError):
            counts["invalid_key"] += 1
            continue
        if kind == "settlement":
            try:
                when = datetime.fromisoformat(row["settled_at"].replace("Z", "+00:00"))
                if when.utcoffset() is None:
                    raise ValueError("naive timestamp")
            except (KeyError, ValueError, TypeError, AttributeError):
                counts["invalid_settlement_time"] += 1
                continue
            if key in settlements and settlements[key] != row:
                counts["duplicate_settlement"] += 1
            if key not in settlements or when < settlement_times[key]:
                settlements[key], settlement_times[key] = row, when
        elif (row.get("snapshot_role") == "production" and row.get("post_tip") is False
              and row.get("late_write") is not True and row.get("tip_unknown") is not True):
            try:
                when = datetime.fromisoformat(row["recorded_at"].replace("Z", "+00:00"))
                if when.utcoffset() is None:
                    raise ValueError("naive timestamp")
            except (KeyError, ValueError, TypeError, AttributeError):
                counts["invalid_model_time"] += 1
                continue
            if key not in models or when < model_times[key]:
                models[key], model_times[key] = row, when
    output = []
    for key, model in models.items():
        settlement = settlements.get(key)
        if not settlement or settlement.get("outcome") == "void" or settlement.get("y") not in (0, 1):
            counts["unsettled_or_void"] += 1
            continue
        if key[2] not in STATS:
            counts["unsupported_stat"] += 1
            continue
        if model.get("p_final" if day < MS2_START else "p_legacy") is None:
            counts["missing_baseline"] += 1
            continue
        try:
            published = float(model["p_final"])
            baseline = float(model["p_final"] if day < MS2_START else model["p_legacy"])
            price, s, s2 = (float(model[x]) for x in ("price_at_model", "p_s", "p_s2"))
            if not (math.isfinite(price) and price > 1
                    and all(math.isfinite(x) and 0 <= x <= 1 for x in (published, baseline, s, s2))):
                raise ValueError("invalid probability or price")
        except (KeyError, TypeError, ValueError):
            counts["missing_or_invalid_components"] += 1
            continue
        output.append({"key": key, "day": day, "stat": key[2], "price": price,
                       "s": s, "s2": s2, "baseline": baseline, "y": int(settlement["y"])})
    counts["paired"] = len(output)
    return output, dict(counts)
