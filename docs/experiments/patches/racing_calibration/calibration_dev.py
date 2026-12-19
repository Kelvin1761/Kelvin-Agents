"""Development-only walk-forward calibration audit. No market data or live writes."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[4]
SKILLS = REPO / ".agents" / "skills"
for directory in (SKILLS / "shared_racing" / "scripts", SKILLS / "hkjc_racing" / "hkjc_daily_auto"):
    sys.path.insert(0, str(directory))

import model_probability as model  # noqa: E402
from au_racing_engine.market_reference import places_paid  # noqa: E402
from exotic_probability import project_top2, project_top3  # noqa: E402
from hkjc_benter_place import places as hk_places  # noqa: E402

PIN = {
    "au": ("344bffdee2cae4e7bd0c633507356efb3f6c64ee5d1d226fa8b8b7d9c44aee90", "2026-08-05", "2026-11-23"),
    "hkjc": ("2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc", "2020-09-01", "2024-07-31"),
}
EDGES = (0., .05, .10, .15, .20, .30, .40, .50, .60, .70, .80, .90, 1.)
COLS = ("n", "p", "y", "sq", "ref_sq", "ll", "ref_ll", "leaders", "lead_p", "lead_y", "races",
        "winner_nll", "ref_winner_nll")
GROUPS = ("win", "place2", "place3")


def load_dev(path, platform):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN[platform][0]:
        raise ValueError("not the frozen development input")
    items = json.loads(raw)["races"] if platform == "au" else [json.loads(line) for line in raw.splitlines()]
    return validate(items, platform)


def validate(items, platform):
    _, start, end = PIN[platform]
    rejected = Counter()
    races, ids = [], set()
    for item in items:
        day = item["date"]
        if date.fromisoformat(day).isoformat() != day or not start <= day <= end:
            raise ValueError("outside development")
        k = (day, item["meeting"], item["race"])
        if k in ids or not k[1] or type(k[2]) is not int or k[2] < 1:
            raise ValueError("invalid or duplicate race")
        ids.add(k)
        field = item["rows" if platform == "au" else "horses"]
        n = len(field)
        if n < 4 or n != item["field"]:
            rejected["field"] += 1
            continue
        numbers = [r["n"] for r in field]
        if len(set(numbers)) != n or not all(type(i) is int and i > 0 for i in numbers):
            rejected["runner"] += 1
            continue
        if platform == "hkjc" and (len(item["picks"]) != n or set(item["picks"]) != set(numbers)):
            rejected["ranking"] += 1
            continue
        if platform == "au":
            names = [" ".join(r["name"].casefold().split()) if isinstance(r.get("name"), str) else "" for r in field]
            if not all(names) or len(set(names)) != n:
                rejected["name"] += 1
                continue
        pos = [r.get("pos") for r in field]
        if any(type(i) is not int for i in pos) or sorted(pos) != list(range(1, n + 1)):
            rejected["finish"] += 1
            continue
        scores = [r.get("ability" if platform == "au" else "raw") for r in field]
        if any(type(s) not in (int, float) or not math.isfinite(s) for s in scores):
            rejected["score"] += 1
            continue
        races.append({"date": day, "meeting": k[1], "race": k[2],
                      "rows": [{"n": i, "pos": p, "ability": s} for i, p, s in zip(numbers, pos, scores)]})
    return sorted(races, key=lambda r: (r["date"], r["meeting"], r["race"])), rejected


def estimate(race, params, pair_params, platform):
    day = race["date"]
    for p in (params, pair_params):
        if (p["status"] != "ok" or p["fit_until"] >= day or p["n_days"] < model.WARMUP_DAYS):
            raise ValueError("bad fit boundary")
    x = [r["ability"] for r in race["rows"]]
    paid = places_paid(len(x)) if platform == "au" else hk_places(len(x))
    w = model.win_probs(x, params["beta_win"])
    probs = [(1, w)]
    if paid == 2:
        probs.append((2, project_top2(model.top2_probs(x, pair_params), w)))
    elif paid == 3:
        probs.append((3, project_top3(model.top3_probs(x, params, platform), w)))
    for k, p in probs:
        if (not np.isfinite(p).all() or np.any(p < w) or np.any(p < 0) or np.any(p > 1)
                or abs(p.sum() - k) > 1e-8):
            raise ValueError("incoherent probabilities")
    return probs


def accumulate(stats, bins, race, paid, prob):
    p = np.asarray(prob, dtype=float)
    n = len(p)
    y = np.array([int(r["pos"] <= paid) for r in race["rows"]])
    ability = np.array([r["ability"] for r in race["rows"]])
    lead = np.flatnonzero(ability == ability.max())
    lead = lead if len(lead) == 1 else []
    ref = paid / n
    def loss(a):
        return float(-np.log(np.clip(np.where(y, a, 1 - a), 1e-15, 1)).sum())
    stats += np.array([n, p.sum(), y.sum(), ((p - y) ** 2).sum(), ((ref - y) ** 2).sum(),
                       loss(p), loss(ref), len(lead), p[lead].sum(), y[lead].sum(), 1.,
                       -np.log(max(float(p[y == 1][0]), 1e-15)) if paid == 1 else 0,
                       np.log(n) if paid == 1 else 0])
    for i, pred, out in zip(np.searchsorted(EDGES[1:-1], p, side="right"), p, y):
        bins[i] += [1, float(pred), int(out)]


def summary(daily, bins):
    totals = dict(zip(COLS, np.sum(daily, axis=0)))
    n, m = totals["n"], totals["leaders"]
    if not n:
        return {"n": 0}
    out = {"n": int(n), "races": int(totals["races"]), "leaders": int(m),
           "prob": totals["p"] / n, "rate": totals["y"] / n,
           "brier": totals["sq"] / n, "ref_brier": totals["ref_sq"] / n,
           "nll": totals["ll"] / n, "ref_nll": totals["ref_ll"] / n,
           "leader_p": totals["lead_p"] / m if m else None, "leader_rate": totals["lead_y"] / m if m else None,
           "ece": sum(abs(p - y) for _, p, y in bins) / n,
           "bins": [{"low": EDGES[i], "high": EDGES[i+1], "n": int(a), "p": b / a, "hit": c / a}
                    for i, (a, b, c) in enumerate(bins) if a]}
    if totals["ref_winner_nll"]:
        out["winner_nll"] = totals["winner_nll"] / totals["races"]
        out["ref_winner_nll"] = totals["ref_winner_nll"] / totals["races"]
    return out


def evaluate(races, platform, *, verbose=False):
    by_day = defaultdict(list)
    for r in races:
        by_day[r["date"]].append(r)
    days = sorted(by_day)
    if len(days) <= model.WARMUP_DAYS:
        raise ValueError("insufficient development days")
    daily = np.zeros((len(days) - model.WARMUP_DAYS, len(GROUPS), len(COLS)))
    bins = np.zeros((len(GROUPS), len(EDGES)-1, 3))
    past = []
    for i, day in enumerate(days):
        if i >= model.WARMUP_DAYS:
            params = model.params_before(past, day, platform)
            pair_params = model.top2_params_before(past, day, platform)
            if params["n_races"] != len(past) or pair_params["n_races"] != len(past):
                raise ValueError("eligible sample mismatch")
            for r in by_day[day]:
                for k, probabilities in estimate(r, params, pair_params, platform):
                    accumulate(daily[i - model.WARMUP_DAYS, k-1], bins[k-1], r, k, probabilities)
            if verbose and (i % 20 == 0 or i == len(days)-1):
                print(platform, i+1, "of", len(days), "days", file=sys.stderr, flush=True)
        past.extend(by_day[day])
    return {"protocol": "EXP-20261220-07", "platform": platform, "descriptive_only": True,
            "eligible": len(races), "eligible_days": len(days), "warmup": model.WARMUP_DAYS,
            "test_days": len(daily), "test_from": days[model.WARMUP_DAYS], "test_to": days[-1],
            "summary": {g: summary(daily[:, i], bins[i]) for i, g in enumerate(GROUPS)},
            "columns": list(COLS), "groups": list(GROUPS), "day_totals": daily.tolist()}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("platform", choices=list(PIN))
    ap.add_argument("source", type=Path)
    args = ap.parse_args()
    races, rejects = load_dev(args.source, args.platform)
    result = evaluate(races, args.platform, verbose=True)
    result.update(rejected=dict(rejects), input_sha=PIN[args.platform][0])
    print(json.dumps(result, allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
