#!/usr/bin/env python3
"""Pre-registered descriptive HKJC dev-only ticket coverage; no dividends."""

import argparse
import hashlib
import itertools
import json
from collections import Counter, defaultdict
from pathlib import Path
import numpy as np
from scipy.stats import t

SHA = "2d67a33460f99a9ea4672b59df10e33bc57debf7e887a5483eb68c9952638cdc"


def power():
    """Synthetic future-day scenarios, fixed independently of observed results.

    Compare two equally sized non-nested tickets using race-level discordance:
    only A hits, only B hits, or both agree. A daily Dirichlet draw creates
    within-day correlation; overlap is reflected in the assumed discordance,
    not inferred from any observed races or claimed as a ticket-level model.
    """
    rng = np.random.default_rng(20261220)
    scenarios = []
    for only_a, only_b in ((0.1, 0.1), (0.15, 0.1), (0.2, 0.1)):
        probs = np.array([only_a, only_b, 0.10, 0.90 - only_a - only_b])
        daily_probs = rng.dirichlet(probs * 20, size=(2000, 100))
        counts = np.array([rng.multinomial(10, p) for p in daily_probs.reshape(-1, 4)])
        diff = ((counts[:, 0] - counts[:, 1]) / 10).reshape(2000, 100)
        statistic = diff.mean(axis=1) / (diff.std(axis=1, ddof=1) / 10)
        scenarios.append(
            {
                "only_a": only_a,
                "only_b": only_b,
                "both": 0.10,
                "difference_pp": 100 * (only_a - only_b),
                "rejection_rate": float(np.mean(np.abs(statistic) > t.ppf(0.975, 99))),
            }
        )
    return {
        "simulations": 2000,
        "days": 100,
        "races_per_day": 10,
        "daily_dirichlet_concentration": 20,
        "illustrative_ticket_overlap": {"q_qp": "2 of 4", "trifecta": "6 of 12"},
        "seed": 20261220,
        "scenarios": scenarios,
    }


def tickets(picks, finish):
    top = picks[:5]
    first = top[0]
    legs = top[1:]
    box = list(itertools.combinations(top, 2))
    banker = [(first, x) for x in legs]
    tri_box = list(itertools.permutations(top, 3))
    tri_bank = [(first, a, b) for (a, b) in itertools.permutations(legs, 2)]
    q = {frozenset(finish[:2])}
    qp = {frozenset(x) for x in itertools.combinations(finish[:3], 2)}
    return {
        "q": (sum((frozenset(x) in q for x in box)), sum((frozenset(x) in q for x in banker)), 10, 4),
        "qp": (sum((frozenset(x) in qp for x in box)), sum((frozenset(x) in qp for x in banker)), 10, 4),
        "trifecta": (int(tuple(finish[:3]) in tri_box), int(tuple(finish[:3]) in tri_bank), 60, 12),
    }


def run(path):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != SHA:
        raise ValueError("dev pack SHA mismatch")
    rejected = Counter()
    days = defaultdict(lambda: defaultdict(list))
    seen = set()
    for line in data.splitlines():
        r = json.loads(line)
        d = r["date"]
        key = (r["meeting"], r["race"])
        if not "2020-09-01" <= d <= "2024-07-31":
            raise ValueError("outside dev")
        if key in seen:
            raise ValueError("duplicate race")
        seen.add(key)
        h = r["horses"]
        picks = r["picks"]
        ids = [x["n"] for x in h]
        if len(h) != r["field"] or len(h) < 5:
            rejected["field"] += 1
            continue
        if len(set(ids)) != len(ids) or len(picks) != len(ids) or set(picks) != set(ids):
            rejected["identities_or_picks"] += 1
            continue
        pos = [x["pos"] for x in h]
        if any((type(p) is not int or p < 1 for p in pos)) or any((pos.count(k) != 1 for k in (1, 2, 3))):
            rejected["positions"] += 1
            continue
        finish = [ids[pos.index(k)] for k in (1, 2, 3)]
        for name, x in tickets(picks, finish).items():
            days[d][name].append(x)
    rng = np.random.default_rng(20261219)
    dates = sorted(days)
    out = {}
    for name in ("q", "qp", "trifecta"):
        rows = [x for d in dates for x in days[d][name]]
        n = len(rows)
        if not n:
            raise ValueError("no eligible races")
        arr = np.array(rows)
        byday = np.array(
            [
                [sum((v[0] > 0 for v in days[d][name])), sum((v[1] > 0 for v in days[d][name])), len(days[d][name])]
                for d in dates
            ]
        )
        boot = []
        for _ in range(2000):
            s = byday[rng.integers(0, len(dates), len(dates))].sum(axis=0)
            boot.append((s[1] - s[0]) / s[2])
        out[name] = {
            "races": n,
            "box_tickets": int(arr[:, 2].sum()),
            "banker_tickets": int(arr[:, 3].sum()),
            "box_winning_tickets": int(arr[:, 0].sum()),
            "banker_winning_tickets": int(arr[:, 1].sum()),
            "box_density": float(arr[:, 0].sum() / arr[:, 2].sum()),
            "banker_density": float(arr[:, 1].sum() / arr[:, 3].sum()),
            "box_coverage": float(np.mean(arr[:, 0] > 0)),
            "banker_coverage": float(np.mean(arr[:, 1] > 0)),
            "coverage_difference_banker_minus_box_ci": list(map(float, np.quantile(boot, [0.025, 0.975]))),
        }
    return {
        "source_sha256": SHA,
        "input_races": len(seen),
        "rejected": dict(rejected),
        "days": len(dates),
        "results": out,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path)
    p.add_argument("--power-only", action="store_true")
    a = p.parse_args()
    if not a.power_only and a.source is None:
        p.error("--source is required unless --power-only is used")
    print(json.dumps({"power": power(), **({} if a.power_only else {"diagnostic": run(a.source)})}, indent=2))


if __name__ == "__main__":
    main()
