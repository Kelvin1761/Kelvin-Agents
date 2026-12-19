#!/usr/bin/env python3
"""HKJC display-scale leader gap: dev-only, descriptive, no betting decisions."""

import argparse
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path


_SKILLS = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_SKILLS / "hkjc_racing/hkjc_wong_choi_auto/scripts"))
sys.path.insert(0, str(_SKILLS / "hkjc_racing/hkjc_daily_auto"))
from hkjc_racing_engine import scoring, summary
from hkjc_benter_place import places

SHA = "2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc"


def classify_gap(leader, second, platform):
    """Receive displayed ability scores; HKJC uses race_summary, AU is exploratory."""
    if platform.lower() not in {"hkjc", "au"}:
        raise ValueError("No gap definition for platform")
    if isinstance(leader, bool) or isinstance(second, bool):
        raise ValueError("invalid score")
    a, b = float(leader), float(second)
    if not math.isfinite(a) or not math.isfinite(b) or a < b:
        raise ValueError("scores must be finite and ordered")
    gap = round(a - b, 1)
    return {
        "gap": gap,
        "category": "clear" if gap >= (summary.CLEAR_GAP if platform.lower() == "hkjc" else 3.0) else "close",
    }


def power():
    import numpy as np
    from scipy.special import expit, logit
    from scipy.stats import t
    rng = np.random.default_rng(20261219)
    day_effect = rng.normal(0, 0.4, (10000, 100))
    p0 = expit(logit(0.3) + day_effect)
    p1 = expit(logit(0.4) + day_effect)
    diff = (rng.binomial(5, p1) - rng.binomial(5, p0)) / 5
    stat = diff.mean(axis=1) / (diff.std(axis=1, ddof=1) / 10)
    return float(np.mean(abs(stat) > t.ppf(0.975, 99)))


def run(path, *, collect=None):
    import numpy as np
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("unexpected SHA")
    days = defaultdict(lambda: defaultdict(list))
    rejected = Counter()
    seen = set()
    for line in data.splitlines():
        race = json.loads(line)
        day = race["date"]
        if not "2020-09-01" <= day <= "2024-07-31":
            raise ValueError("outside dev")
        key = (race["meeting"], race["race"])
        if key in seen:
            raise ValueError("duplicate race")
        seen.add(key)
        horses = race["horses"]
        picks = race["picks"]
        ids = [h["n"] for h in horses]
        if len(horses) != race["field"] or len(horses) < 4:
            rejected["field"] += 1
            continue
        if len(set(ids)) != len(ids) or len(picks) != len(ids) or set(picks) != set(ids):
            rejected["identity"] += 1
            continue
        try:
            raw = {h["n"]: float(h["raw"]) for h in horses}
            if any(not math.isfinite(x) for x in raw.values()) or raw[picks[0]] < raw[picks[1]]:
                raise ValueError()
            display = [round(scoring.to_display_scale(raw[n]), 2) for n in picks[:2]]
            category = classify_gap(*display, "hkjc")["category"]
        except (ValueError, TypeError, KeyError):
            rejected["score_or_order"] += 1
            continue
        positions = [h["pos"] for h in horses]
        nplaces = places(len(horses))
        if any(type(p) is not int or p < 1 for p in positions) or len(set(positions)) != len(positions):
            rejected["positions"] += 1
            continue
        position = horses[ids.index(picks[0])]["pos"]
        if collect is not None:
            collect(day, classify_gap(*display, "hkjc")["gap"], [positions[ids.index(n)] for n in picks])
        days[day][category].append((position == 1, position <= nplaces))
    dates = sorted(days)
    rng = np.random.default_rng(20261219)
    result = {}
    for category in ("close", "clear"):
        daily = np.array(
            [
                [len(days[d][category]), sum(x[0] for x in days[d][category]), sum(x[1] for x in days[d][category])]
                for d in dates
            ]
        )
        total = daily.sum(axis=0)
        samples = []
        for _ in range(2000):
            s = daily[rng.integers(0, len(dates), len(dates))].sum(axis=0)
            if s[0]:
                samples.append((s[1] / s[0], s[2] / s[0]))
        interval = np.quantile(samples, [0.025, 0.975], axis=0)
        result[category] = {
            "races": int(total[0]),
            "wins": int(total[1]),
            "places": int(total[2]),
            "win_rate": total[1] / total[0],
            "place_rate": total[2] / total[0],
            "win_ci": interval[:, 0].tolist(),
            "place_ci": interval[:, 1].tolist(),
        }
    return {"input_races": len(seen), "days": len(dates), "rejected": dict(rejected), "groups": result}


def run_au(path, *, collect=None):
    import numpy as np
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != "344bffdee2cae4e7bd0c633507356efb3f6c64ee5d1d226fa8b8b7d9c44aee90":
        raise ValueError("unexpected AU dev SHA")
    races = json.loads(data)["races"]
    days = defaultdict(lambda: defaultdict(list))
    rejected = Counter()
    seen = set()
    for race in races:
        day = race["date"]
        if not "2026-08-05" <= day <= "2026-11-23":
            raise ValueError("outside AU dev")
        key = (race["meeting"], race["race"])
        if key in seen:
            raise ValueError("duplicate race")
        seen.add(key)
        rows = race["rows"]
        if len(rows) != race["field"] or len(rows) < 4:
            rejected["field"] += 1
            continue
        if len({r["n"] for r in rows}) != len(rows) or len({r["name"] for r in rows}) != len(rows):
            rejected["identity"] += 1
            continue
        try:
            if any(not math.isfinite(float(r["ability"])) for r in rows):
                raise ValueError()
            ordered = sorted(rows, key=lambda r: -float(r["ability"]))
            if float(ordered[0]["ability"]) == float(ordered[1]["ability"]):
                rejected["tie_first"] += 1
                continue
            category = classify_gap(float(ordered[0]["ability"]), float(ordered[1]["ability"]), "au")["category"]
        except (KeyError, TypeError, ValueError):
            rejected["score"] += 1
            continue
        positions = [r["pos"] for r in rows]
        if any(type(p) is not int or p < 1 for p in positions) or len(set(positions)) != len(positions):
            rejected["positions"] += 1
            continue
        pos = ordered[0]["pos"]
        if collect is not None:
            collect(day, classify_gap(ordered[0]["ability"], ordered[1]["ability"], "au")["gap"],
                    [r["pos"] for r in ordered])
        days[day][category].append((pos == 1, pos <= 3))
    dates = sorted(days)
    rng = np.random.default_rng(20261219)
    groups = {}
    for category in ("close", "clear"):
        daily = np.array(
            [
                [len(days[d][category]), sum(x[0] for x in days[d][category]), sum(x[1] for x in days[d][category])]
                for d in dates
            ]
        )
        total = daily.sum(axis=0)
        if not total[0]:
            groups[category] = {"races": 0}
            continue
        samples = []
        for _ in range(2000):
            s = daily[rng.integers(0, len(dates), len(dates))].sum(axis=0)
            if s[0]:
                samples.append((s[1] / s[0], s[2] / s[0]))
        ci = np.quantile(samples, [0.025, 0.975], axis=0)
        groups[category] = {
            "races": int(total[0]),
            "wins": int(total[1]),
            "top3": int(total[2]),
            "win_rate": total[1] / total[0],
            "top3_rate": total[2] / total[0],
            "win_ci": ci[:, 0].tolist(),
            "top3_ci": ci[:, 1].tolist(),
        }
    return {"input_races": len(seen), "days": len(dates), "rejected": dict(rejected), "groups": groups}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path)
    parser.add_argument("--power-only", action="store_true")
    parser.add_argument("--platform", choices=("hkjc", "au"), default="hkjc")
    args = parser.parse_args()
    if not args.power_only and args.source is None:
        parser.error("--source required")
    print(
        json.dumps(
            {
                "power": power(),
                **(
                    {}
                    if args.power_only
                    else {"diagnostic": (run(args.source) if args.platform == "hkjc" else run_au(args.source))}
                ),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
