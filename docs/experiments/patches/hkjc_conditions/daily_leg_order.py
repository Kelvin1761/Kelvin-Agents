"""EXP-20261220-199. Within-day comparison of the same three frozen gap ranks.

Only accepts the checked dev panel. No current prices, bet selection or production actions.
All returned statistics are aggregates.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

import roster_sensitivity as rs

MARKETS = rs.coverage.MARKETS
DIGEST = "140ef653b41aa9b38b3d3f04016ece6677892cb3eb2fc80aa73807f45050fd8d"
KEYS = ("first", "second", "third", "first_two_split", "first_two_double", "singles", "triple")
# Total gross amounts for the jointly verified subset, independently recorded for EXP-192.
EXPECTED = {"WIN": (890.75 / 3, 253.65, 198.983), "PLA": (910.35 / 3, 265.23103333333336, 229.91949)}


def outcomes(legs):
    if (len(legs) != 3 or any(type(x) not in (float, int) or x < 0 or not math.isfinite(x)
                              for x in legs)):
        raise ValueError("invalid daily return")
    a, b, c = legs
    basket = rs.triple.basket(legs)
    vals = [a, b, c, (a + b) / 2, a * b, basket["singles"], basket["triple"]]
    if not all(map(math.isfinite, vals)):
        raise ValueError("invalid product")
    # One daily stake for each method; returns already include the returned stake.
    return vals, [float(a > 0) - (int(b > 0) + int(c > 0)) / 2,
                  a - (b + c) / 2, a * b - (a + b) / 2]


def interval(matrix, size, *, reps=65536, seed=20261220):
    """Paired circular bootstrap. Missing dates stay on the timeline."""
    data = np.asarray(matrix, dtype=float)
    n = len(data)
    if data.shape != (n, 6) or not 1 <= size <= n or reps < 2:
        raise ValueError("invalid design")
    present = np.isfinite(data).all(axis=1)
    if not present.any() or not np.isnan(data[~present]).all():
        raise ValueError("incomplete paired row")
    rng = np.random.default_rng(seed)
    values = np.where(present[:, None], data, 0)
    sums = np.empty((reps, 6))
    for start in range(0, reps, 256):
        span = min(256, reps - start)
        bases = rng.integers(0, n, size=(span, (n + size - 1) // size))
        ids = ((bases[:, :, None] + np.arange(size)) % n).reshape(span, -1)[:, :n]
        denom = present[ids].sum(axis=1)
        if (denom == 0).any():
            raise ValueError("no paired observations in resample")
        sums[start:start + span] = values[ids].sum(axis=1) / denom[:, None]
    tail = .05 / (2 * data.shape[1])
    limits = np.quantile(sums, [tail, 1 - tail], axis=0)
    return np.vstack([data[present].mean(axis=0), limits]).T.tolist()


def metrics(rows):
    out = {}
    if not rows:
        raise ValueError("empty season")
    for name, col in zip(KEYS, zip(*rows)):
        n, total = len(col), math.fsum(col)
        out[name] = dict(days=n, paid=sum(x > 0 for x in col), profit_days=sum(x > 1 for x in col),
                         gross=total, net=total / n - 1, without_peak=(total - max(col)) / (n - 1) - 1
                         if n > 1 else None)
    return out


def evaluate(chosen, evidence, payouts):
    timeline, totals, annual = [], {m: [] for m in MARKETS}, {}
    missing = {m: [dict(hit=0, unknown=0, lost=0) for _ in range(3)] for m in MARKETS}
    ties = 0
    for day, selected in sorted(chosen.items()):
        if selected is None:
            timeline.append([math.nan] * 6)
            continue
        if (len(selected) != 3 or len({n for _, n, _ in selected}) != 3 or selected != sorted(selected)
                or any(not math.isfinite(g) or g > 0 or type(n) is not int or n <= 0
                       or type(h) is not int or h <= 0 for g, n, h in selected)):
            raise ValueError("invalid selection")
        records = {}
        for market in MARKETS:
            records[market] = []
            for _, number, horse in selected:
                key = day, number
                hit, paid, _, _ = rs.coverage._leg(evidence, key, horse, market)
                quoted = payouts.get(key, {})
                if paid != (market in quoted):
                    raise ValueError("missing payout evidence")
                value = quoted.get(market)
                if paid and (type(value) not in (int, float) or not math.isfinite(value)
                             or value < 0 or hit != (value > 0)):
                    raise ValueError("mismatched return")
                records[market].append((hit, value))
        if any(value is None for legs in records.values() for _, value in legs):
            for market in MARKETS:
                for slot, (hit, _) in enumerate(records[market]):
                    missing[market][slot]["unknown" if hit is None else "hit" if hit else "lost"] += 1
            timeline.append([math.nan] * 6)
            continue
        ties += int(selected[0][0] == selected[1][0])
        season = rs.triple.season(day)
        yearly = annual.setdefault(season, {m: [] for m in MARKETS})
        current = []
        for market in MARKETS:
            row, changes = outcomes([v for _, v in records[market]])
            totals[market].append(row)
            yearly[market].append(row)
            current.extend(changes)
        timeline.append(current)
    return timeline, {m: metrics(totals[m]) for m in MARKETS}, {
        name: {m: metrics(values[m]) for m in MARKETS} for name, values in annual.items()}, missing, ties


def run(root, raw, supplement):
    result, chosen, evidence, payouts = rs.verified_panel(root, raw, supplement)
    if (result["selection_digest"] != DIGEST or len(chosen) != 352
            or sum(bool(t) for t in chosen.values()) != 351
            or result["overall"]["jointly_priced"] != 342):
        raise ValueError("prior selection or common price sample changed")
    for market in MARKETS:
        old = result["returns"]["combined"][market]
        for method, expected in zip(("singles", "doubles", "triple"), EXPECTED[market]):
            if old[method]["days"] != 342 or not math.isclose(old[method]["return"], expected, abs_tol=1e-8):
                raise ValueError("EXP-192 aggregate mismatch")
    daily, overall, annual, missing, ties = evaluate(chosen, evidence, payouts)
    for market in MARKETS:
        for method in ("singles", "triple"):
            before = result["returns"]["combined"][market][method]
            after = overall[market][method]
            if (after["days"] != before["days"] or after["paid"] != before["nonzero_days"]
                    or after["profit_days"] != before["profitable_days"]
                    or not math.isclose(after["gross"], before["return"], abs_tol=1e-8)):
                raise ValueError("could not reproduce prior replay")
    return dict(development_only=True, eligible_for_promotion=False, selection_digest=DIGEST,
                by_market=overall, by_season=annual, incomplete=missing, tied_top_two_days=ties,
                contrasts=["lead_paid", "lead_net", "double_against_split"],
                order=list(MARKETS), bounds={str(size): interval(daily, size) for size in (8, 1)})


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("daily_leg_order.py DEV_ROOT PUBLIC_RESULTS SUPPLEMENT")
    print(json.dumps(run(*map(Path, sys.argv[1:])), sort_keys=True, allow_nan=False))
