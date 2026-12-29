"""Run with python3 evaluate.py --help. Outputs aggregate statistics only."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from dataclasses import astuple
from pathlib import Path
from statistics import NormalDist

import numpy as np

from sources import WINDOWS, contract, ledger, nba, nba_other_books, tennis
from mix_blend import fit, logit, loss, sigmoid
from mix_data import InputError, boot

GRID = np.linspace(0, 1, 11)
DRAWS, SEED = 2000, 20261229


def power(price, effect, alpha=0.025):
    z = NormalDist()
    # Required independent bets for one-sided Bonferroni alpha=.025, power=.8.
    sd0 = math.sqrt(price - 1)
    sd1 = math.sqrt((1 + effect) * (price - 1 - effect))
    return ledger.required_n(z.inv_cdf(1 - alpha) * sd0 + z.inv_cdf(0.8) * sd1, effect, z=1)


def fit_weight(training):
    q, p, y = (np.array([getattr(r, k) for r in training]) for k in ("q", "p", "y"))
    days, inv = np.unique([r.day for r in training], return_inverse=True)
    errors = np.stack([np.bincount(inv, loss(q + w * (p - q), y)) for w in GRID], axis=1)
    samples = np.random.default_rng(SEED).integers(0, len(days), (DRAWS, len(days)))
    estimates = GRID[errors[samples].sum(axis=1).argmin(axis=1)]
    return {
        "weight": float(GRID[errors.sum(axis=0).argmin()]),
        "ci95": np.percentile(estimates, [2.5, 97.5]).tolist(),
        "ci_family": np.percentile(estimates, [1.25, 98.75]).tolist(),
        "n": len(training),
        "days": len(days),
    }


def residual_design(rows):
    q = logit(np.array([r.q for r in rows]))
    return np.column_stack((np.ones(len(rows)), q, logit(np.array([r.p for r in rows])) - q))


def residual_fit(rows):
    x = residual_design(rows)
    y = np.array([r.y for r in rows])
    return fit(x, y), fit(x[:, :2], y)


def coefficient_ci(training):
    x = residual_design(training)
    y = np.array([r.y for r in training])
    day = np.array([r.day for r in training])
    blocks = [np.flatnonzero(day == d) for d in np.unique(day)]
    rng = np.random.default_rng(SEED)
    slopes = []
    for draw in rng.integers(0, len(blocks), (DRAWS, len(blocks))):
        i = np.concatenate([blocks[b] for b in draw])
        try:
            slopes.append(fit(x[i], y[i])[2])
        except InputError:
            continue
    return {
        "valid_draws": len(slopes),
        "draws": DRAWS,
        "ci95": np.percentile(slopes, [2.5, 97.5]).tolist() if len(slopes) == DRAWS else None,
        "ci_family": np.percentile(slopes, [1.25, 98.75]).tolist() if len(slopes) == DRAWS else None,
    }


def walk(rows, fit_history=None, sensitivity=None):
    days = defaultdict(list)
    for r in rows:
        days[r.day].append(r)
    past = []
    scored = []
    gaps, gap_days = [], []
    for day, targets in sorted(days.items()):
        cutoff = min(r.at for r in targets)
        training = [r for r in past if r.y is not None and r.settled and r.settled < cutoff]
        if len({r.day for r in training}) >= 5:
            fit = fit_weight(training)
            if fit_history is not None:
                fit_history[day] = fit
            scored.extend((r, fit["weight"]) for r in targets)
            if sensitivity is not None:
                try:
                    coef, ref = residual_fit(training)
                except InputError as exc:
                    sensitivity[day] = {"unavailable": str(exc)}
                else:
                    term = {"disagreement_slope": float(coef[2])}
                    if day == max(days):
                        term.update(coefficient_ci(training))
                    sensitivity[day] = term
                    settled = [r for r in targets if r.y is not None]
                    x = residual_design(settled)
                    y = np.array([r.y for r in settled])
                    gaps.extend(loss(sigmoid(x @ coef), y) - loss(sigmoid(x[:, :2] @ ref), y))
                    gap_days.extend([day] * len(settled))
        past.extend(targets)
    if sensitivity is not None:
        sensitivity["oos_combined_minus_recalibrated_market_ll"] = interval(gap_days, gaps)
    return scored


def interval(days, values):
    if not len(days):
        return None
    if len(set(days)) == 1:
        return dict(delta=float(np.mean(values)), ci95=None, ci_family=None, days=1, n=len(days))
    return boot(days, values, family=2, draws=DRAWS, seed=SEED)


def summary(pairs):
    settled = [(r, w) for r, w in pairs if r.y is not None]
    out = {
        "offered": len(pairs),
        "n": len(settled),
        "close_n": sum(r.close is not None for r, w in settled),
        "days": len({r.day for r, w in settled}),
    }
    if not settled:
        return out
    days = [r.day for r, w in settled]
    p, q, y, a, w = np.array([[r.p, r.q, r.y, r.price, w] for r, w in settled]).T
    mix = q + w * (p - q)
    gains = y * a - 1
    out.update(pnl=float(gains.sum()), wins=int(y.sum()))
    for k, v in {
        "hit": y,
        "model_p": p,
        "model_minus_hit": p - y,
        "weight": w,
        "model_ll": loss(p, y),
        "market_ll": loss(q, y),
        "combined_ll": loss(mix, y),
        "model_minus_market_ll": loss(p, y) - loss(q, y),
        "combined_minus_market_ll": loss(mix, y) - loss(q, y),
        "roi": gains,
        "vig_cost": q * a - 1,
        "outcome_vs_market": (y - q) * a,
        "overround": [1 / r.price + 1 / r.other - 1 for r, _ in settled],
        "entry_quote_age_minutes": [(r.at - r.quote_at).total_seconds() / 60 for r, _ in settled],
    }.items():
        out[k] = interval(days, v)
    both = [r for r, _ in settled if r.close is not None]
    d = [r.day for r in both]
    for k, v in {
        "entry_vs_close": [r.price / r.close - 1 for r in both],
        "clv_fair": [r.price * ledger.devig_two_way_proportional(r.close, r.close_other) - 1 for r in both],
        "close_lead_minutes": [(r.tip - r.close_at).total_seconds() / 60 for r in both],
    }.items():
        out[k] = interval(d, v)
    return out


def group_key(r):
    hours = (r.tip - r.at).total_seconds() / 3600
    edge = r.p - r.q
    return {
        "market": r.market,
        "book": r.book,
        "price": "<1.6" if r.price < 1.6 else "1.6-2" if r.price < 2 else "2-3" if r.price < 3 else "3+",
        "lead": "<1h" if hours < 1 else "1-6h" if hours < 6 else "6h+",
        "edge": "negative" if edge < 0 else "0-5pp" if edge < 0.05 else "5-10pp" if edge < 0.1 else "10pp+",
    }


def breakdown(pairs):
    by = defaultdict(lambda: defaultdict(list))
    for r, w in pairs:
        for axis, k in group_key(r).items():
            by[axis][k].append((r, w))
    return {axis: {k: summary(group) for k, group in sorted(groups.items())} for axis, groups in by.items()}


def cohort(pairs):
    joint = [(r, w) for r, w in pairs if r.close is not None and r.y is not None]
    return {
        "all": summary(pairs),
        "common_with_close": summary(joint),
        "breakdown": breakdown(pairs),
        "common_breakdown": breakdown(joint),
    }


def selection_difference(pairs):
    """Each common day contributes one nomination-minus-other contrast (descriptive)."""
    by = defaultdict(lambda: defaultdict(list))
    for r, _ in pairs:
        if r.y is not None:
            by[r.day][r.selected].append((r.p - r.y, r.y * r.price - 1))
    common = {
        day: np.mean(g[True], axis=0) - np.mean(g[False], axis=0) for day, g in by.items() if g[True] and g[False]
    }
    return {
        k: interval(list(common), [v[i] for v in common.values()])
        for i, k in enumerate(("extra_overprediction", "roi_difference"))
    }


def analyse(rows, counts, sport):
    inventory = defaultdict(Counter)
    for r in rows:
        g = inventory[contract(r.day, r.market, r.book)]
        g["decision_pairs"] += 1
        g["settled"] += int(r.y is not None)
        g["close"] += int(r.close is not None)
        g["joint"] += int(r.y is not None and r.close is not None)
        g["nominations"] += int(r.selected)
        g["entry_odds_sum"] += r.price
        if r.close is not None:
            g["closing_odds_sum"] += r.close
            g["within_10min_of_tip"] += int((r.tip - r.close_at).total_seconds() <= 600)
    for g in inventory.values():
        g["mean_entry_odds"] = g.pop("entry_odds_sum") / g["decision_pairs"]
        if g["close"]:
            g["mean_closing_odds"] = g.pop("closing_odds_sum") / g["close"]
    fits = {}
    sensitivity = {}
    held = walk(rows, fits, sensitivity)
    picks = [(r, w) for r, w in held if r.selected]

    def accept(r, w):
        return (r.q + w * (r.p - r.q)) * r.price > 1

    filtered = [(r, w) for r, w in picks if accept(r, w)]
    paired = [(r, w) for r, w in picks if r.y is not None]
    gain = interval([r.day for r, w in paired], [(int(accept(r, w)) - 1) * (r.y * r.price - 1) for r, w in paired])
    groups = {
        k: cohort(data) for k, data in [("all_offers", held), ("nominations", picks), ("positive_blend", filtered)]
    }
    roi = groups["positive_blend"]["all"].get("roi")
    delta = groups["all_offers"]["all"].get("combined_minus_market_ll")
    green = bool(
        all(item and item["ci_family"] for item in (roi, gain, delta))
        and roi["ci_family"][0] > 0
        and gain["ci_family"][0] > 0
        and delta["ci_family"][1] < 0
    )
    # A deterministic fingerprint of the exact research projection, independent of DB page layout.
    h = hashlib.sha256()
    for record in sorted(json.dumps(astuple(r), default=str, allow_nan=False) for r in rows):
        h.update((record + "\n").encode())
    return {
        "dev_windows": WINDOWS[sport],
        "projection_sha256": h.hexdigest(),
        "inventory": dict(sorted(inventory.items())),
        "source_counts": dict(sorted(counts.items())),
        "walk_weights": fits,
        "recalibrated_market_sensitivity": sensitivity,
        "matched_day_nomination_minus_other": selection_difference(held),
        "groups": groups,
        "incremental_pnl_per_nomination": gain,
        "passes_development_gates": green,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("sport", choices=["nba", "tennis", "power"])
    ap.add_argument("--ledger", type=Path, default=Path.home() / "WongChoiData/NBA_Market_Eval/ledger")
    ap.add_argument("--nba-archive", type=Path, default=Path.home() / "WongChoiData/Wong Choi NBA Analysis")
    ap.add_argument("--db", type=Path, default=Path.home() / "Antigravity-repo/tennis-wong-choi/tennis_wc.db")
    args = ap.parse_args()
    if args.sport == "power":
        result = {
            method: {p: {r: power(p, r, alpha) for r in (0.03, 0.05)} for p in (1.5, 1.9, 2, 3)}
            for method, alpha in [("directional_planning", 0.025), ("two_sided_family_gate", 0.0125)]
        }
    else:
        if args.sport == "nba" and not args.ledger.is_dir():
            ap.error("missing NBA ledger directory")
        counts = Counter()
        hashes = {}
        rows = nba(args.ledger, counts, hashes) if args.sport == "nba" else tennis(args.db, counts)
        result = analyse(rows, counts, args.sport)
        if args.sport == "nba":
            result["ledger_sha256"] = hashes
            result["ladbrokes_files_by_day"] = (
                nba_other_books(args.nba_archive) if args.nba_archive.is_dir() else None
            )
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=1))


if __name__ == "__main__":
    main()
