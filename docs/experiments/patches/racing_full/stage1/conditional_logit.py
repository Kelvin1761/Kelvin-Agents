"""Research primitives only. Inputs must come from independently verified PIT sources.

No filesystem access: callers must enforce platform-specific dev partitions before
opening data. A timestamp declaration is necessary, but not proof of provenance.
"""
from datetime import datetime, date

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp


def check_asof(race_date, observations):
    """Reject undated or same/future-day historical outcome observations.

    Each item must have an event date and an availability date. This deliberately
    requires both before the race day: date-only same-day information cannot prove
    availability at a pre-race cutoff.
    """
    day = date.fromisoformat(race_date)
    for item in observations:
        for field in ("event_date", "available_date"):
            value = item.get(field)
            if not isinstance(value, str):
                raise ValueError(f"missing {field}")
            try:
                observed = date.fromisoformat(value)
            except ValueError as exc:
                raise ValueError(f"invalid {field}") from exc
            if observed >= day:
                raise ValueError(f"{field} is not before race day")
    return True


def check_snapshot(cutoff, available_at):
    """Require timezone-aware timestamps for same-day pre-race snapshots."""
    try:
        c = datetime.fromisoformat(cutoff)
        a = datetime.fromisoformat(available_at)
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid timestamp") from exc
    if c.utcoffset() is None or a.utcoffset() is None:
        raise ValueError("timestamps require a timezone")
    if a > c:
        raise ValueError("snapshot is after cutoff")
    return True


def softmax(scores):
    scores = np.asarray(scores, dtype=float)
    if scores.ndim != 1 or not len(scores) or not np.isfinite(scores).all():
        raise ValueError("scores must be a nonempty finite vector")
    return np.exp(scores - logsumexp(scores))


def top3_probability(scores):
    """Plackett–Luce top-three marginal; recompute softmax after removals."""
    scores = np.asarray(scores, dtype=float)
    p = softmax(scores)
    n = len(p)
    if n < 4:
        raise ValueError("top-three loss requires at least four runners")
    result = p.copy()
    indices = np.arange(n)
    for first in range(n):
        remaining = indices[indices != first]
        p2 = softmax(scores[remaining])
        for j, second in enumerate(remaining):
            prob2 = p[first] * p2[j]
            result[second] += prob2
            rest = remaining[remaining != second]
            result[rest] += prob2 * softmax(scores[rest])
    return result


def preceding_dates(training_dates, test_dates):
    """Validate temporal split before fitting, including full-day grouping."""
    if not training_dates or not test_dates:
        raise ValueError("empty train or test dates")
    try:
        train = [date.fromisoformat(d) for d in training_dates]
        test = [date.fromisoformat(d) for d in test_dates]
    except (TypeError, ValueError) as exc:
        raise ValueError("invalid split date") from exc
    if max(train) >= min(test):
        raise ValueError("training dates must strictly precede test dates")
    return True


def fit(races, l2=1.0):
    """L2-regularised conditional winner likelihood, grouped by race.

    Each race is (n_runner x n_feature matrix, unique winner row index).
    Scaling/imputation must be fit on the training partition by the caller.
    """
    if not races or not np.isfinite(l2) or l2 < 0:
        raise ValueError("training races and nonnegative finite l2 required")
    matrices = []
    width = None
    for x, winner in races:
        x = np.asarray(x, dtype=float)
        if x.ndim != 2 or x.shape[0] < 2 or x.shape[1] < 1 or not np.isfinite(x).all():
            raise ValueError("invalid race features")
        if width is None:
            width = x.shape[1]
        if x.shape[1] != width or not isinstance(winner, (int, np.integer)) or not 0 <= winner < len(x):
            raise ValueError("inconsistent features or invalid winner")
        matrices.append((x, winner))

    def objective(beta):
        loss = .5 * l2 * beta @ beta
        grad = l2 * beta
        for x, winner in matrices:
            s = x @ beta
            loss += logsumexp(s) - s[winner]
            grad += x.T @ softmax(s) - x[winner]
        return loss / len(matrices), grad / len(matrices)

    result = minimize(objective, np.zeros(width), jac=True, method="L-BFGS-B")
    if not result.success or not np.isfinite(result.x).all():
        raise RuntimeError(f"conditional logit failed: {result.message}")
    return result.x
