#!/usr/bin/env python3
"""Exploratory AU dev-only market assist; not a recommendation or paper bet."""

import argparse
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from scipy.stats import t
import devig

SHA = "344bffdee2cae4e7bd0c633507356efb3f6c64ee5d1d226fa8b8b7d9c44aee90"
SYD = ZoneInfo("Australia/Sydney")


def power():
    rng = np.random.default_rng(20261219)
    a = rng.normal(0.01, 0.05, (2000, 100))
    statistic = a.mean(axis=1) / (a.std(axis=1, ddof=1) / 10)
    return {
        "days": 100,
        "mean_nll_difference": 0.01,
        "day_sd": 0.05,
        "simulations": 2000,
        "seed": 20261219,
        "power": float(np.mean(abs(statistic) > t.ppf(0.975, 99))),
    }


def probabilities(scores, odds):
    x = np.asarray(scores, dtype=float)
    o = np.asarray(odds, dtype=float)
    if len(x) < 2 or len(x) != len(o) or not np.isfinite(x).all() or not np.isfinite(o).all() or (o <= 1).any():
        raise ValueError("invalid field")
    z = 0.1 * (x - x.max())
    model = np.exp(z)
    model /= model.sum()
    market = np.asarray(devig.power(o.tolist()).probabilities)
    assist = 0.9 * model + 0.1 * market
    return model, market, assist


def snapshot(path, day, evidence=None):
    raw = path.read_bytes()
    if evidence is not None:
        evidence[path.parent.name] = hashlib.sha256(raw).hexdigest()
    data = json.loads(raw)
    choices = []
    for item in data.get("snapshots", []):
        try:
            dt = datetime.fromisoformat(item["captured_at"].replace("Z", "+00:00"))
            if dt.utcoffset() is None:
                continue
            local = dt.astimezone(SYD)
            if local.date().isoformat() == day and local.time() < time(10, 30):
                choices.append((dt, item))
        except (ValueError, AttributeError, KeyError, TypeError):
            continue
    if not choices:
        raise ValueError("no_eligible_snapshot")
    latest = max(a for a, _ in choices)
    matches = [item for at, item in choices if at == latest]
    if len(matches) != 1:
        raise ValueError("ambiguous_snapshot")
    return matches[0]


def run(path, root):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("unrecognised AU dev hash")
    races = json.loads(data)["races"]
    cache, excluded, seen, observations = {}, Counter(), set(), []
    evidence = {}
    for race in races:
        day = race["date"]
        meeting = race["meeting"]
        if not "2026-08-05" <= day <= "2026-11-23" or not meeting.startswith(day):
            raise ValueError("outside dev")
        if Path(meeting).name != meeting:
            raise ValueError("unsafe meeting identity")
        key = (meeting, race["race"])
        if key in seen:
            raise ValueError("duplicate race")
        seen.add(key)
        rows = race["rows"]
        ids = [str(r["n"]) for r in rows]
        wins = [i for i, r in enumerate(rows) if r.get("pos") == 1]
        if len(rows) != race["field"] or len(ids) < 2 or len(ids) != len(set(ids)) or len(wins) != 1:
            excluded["field_or_result"] += 1
            continue
        if meeting not in cache:
            paths = [p for p in (root / meeting / "Odds.json", root / "Archive" / meeting / "Odds.json") if p.is_file()]
            try:
                if len(paths) != 1:
                    raise ValueError("missing_or_ambiguous_file")
                cache[meeting] = snapshot(paths[0], day, evidence)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                cache[meeting] = str(exc)
        snap = cache[meeting]
        if not isinstance(snap, dict):
            excluded[snap] += 1
            continue
        try:
            book = snap["races"][str(race["race"])]
            if not isinstance(book, dict) or set(book) != set(ids):
                excluded["field_mismatch"] += 1
                continue
            odds = [book[n]["Sportsbet-FixedWin"] for n in ids]
            if any(isinstance(p, bool) for p in odds):
                raise ValueError("invalid_price")
            scores = [float(r["ability"]) for r in rows]
            model, market, assist = probabilities(scores, odds)
        except (KeyError, TypeError, ValueError, OverflowError):
            excluded["missing_or_invalid_price_or_score"] += 1
            continue
        winner = wins[0]
        leader = int(np.argmax(model))
        market_leader = int(np.argmax(market))
        observations.append(
            (
                day,
                -math.log(model[winner]),
                -math.log(market[winner]),
                -math.log(assist[winner]),
                int(winner == leader),
                int(winner == market_leader),
                int(np.argmax(assist) != leader),
            )
        )
    if not observations:
        raise ValueError("no comparable races")
    daily = defaultdict(list)
    for row in observations:
        daily[row[0]].append(row[1:])
    day_array = np.array([np.sum(v, axis=0).tolist() + [len(v)] for v in daily.values()])
    rng = np.random.default_rng(20261219)
    sampled = day_array[rng.integers(0, len(day_array), (2000, len(day_array)))].sum(axis=1)
    total = day_array.sum(axis=0)
    n = int(total[-1])
    diff = (sampled[:, 2] - sampled[:, 0]) / sampled[:, -1]
    return {
        "source_sha256": SHA,
        "odds_file_sha256_by_meeting": dict(sorted(evidence.items())),
        "input_races": len(races),
        "comparable_races": n,
        "days": len(daily),
        "excluded": dict(excluded),
        "model_nll": total[0] / n,
        "market_nll": total[1] / n,
        "assist_nll": total[2] / n,
        "assist_minus_model_nll": (total[2] - total[0]) / n,
        "assist_minus_model_ci": np.quantile(diff, [0.025, 0.975]).tolist(),
        "market_minus_model_nll": (total[1] - total[0]) / n,
        "market_minus_model_ci": np.quantile((sampled[:, 1] - sampled[:, 0]) / sampled[:, -1], [0.025, 0.975]).tolist(),
        "model_first_win_rate": total[3] / n,
        "market_first_win_rate": total[4] / n,
        "assist_argmax_disagrees_rate": total[5] / n,
        "timing_limit": "snapshot time only; preoff, full predecision roster and model provenance unverified",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--power-only", action="store_true")
    parser.add_argument("--source", type=Path)
    parser.add_argument("--au-root", type=Path)
    args = parser.parse_args()
    if not args.power_only and (not args.source or not args.au_root):
        parser.error("--source and --au-root required")
    print(
        json.dumps(
            {"power": power(), **({} if args.power_only else {"diagnostic": run(args.source, args.au_root)})}, indent=2
        )
    )


if __name__ == "__main__":
    main()
