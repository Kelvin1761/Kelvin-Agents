"""Run on the three sealed A shards. Reads date, tour and tier only."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import norm
from design import groups, major

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.append(str(HERE.parent / "tennis_mlalone_20261227"))
from vs_production import verified_inputs, scoring_rows, MANIFEST
from tennis_wc.pricing.props import tier_of


def tier_mapping():
    levels = json.loads(MANIFEST.read_text())["tiers"]
    resolved = {t: tier_of(None, t) for t in sorted(set(levels) | {"ITF"})}
    return {t: "LOW" if pool in ("CHALLENGER", "ITF") else pool for t, pool in resolved.items()}


def design_power(frame, mapping, effect, draws=2000):
    freq = frame.groupby(["date", "tour", "tier"]).size().unstack(["tour", "tier"], fill_value=0)
    n = freq.to_numpy()
    tours, tiers = zip(*freq.columns)
    masks = groups(tours, tiers, mapping)
    panels = [n[:, mask].sum(axis=1) for mask in masks.values()]
    guards = [
        (mask, count)
        for mask, count in zip(masks.values(), panels)
        if major(count.sum(), np.count_nonzero(count))
    ]
    daily = n.sum(axis=1)
    day_ids = np.arange(len(daily))
    blocks = np.searchsorted(np.quantile(day_ids, [0.25, 0.5, 0.75]), day_ids, side="right")
    parts = [blocks == j for j in range(4)]
    rho = 0.05
    historical_se = (0.00005 + 0.00167) / (2 * 1.96)
    sigma = historical_se * daily.sum() / np.sqrt((1 - rho) * daily.sum() + rho * (daily**2).sum())
    known = np.array([mapping[t] != "UNKNOWN" for t in tiers])
    rng, passed = np.random.default_rng(20270102), 0

    def interval(sums, count):
        present = count > 0
        weight = count[present]
        avg = sums[:, present].sum(axis=1) / weight.sum()
        resid = sums[:, present] - avg[:, None] * weight
        se = np.sqrt((resid**2).sum(axis=1) * len(weight) / (len(weight) - 1)) / weight.sum()
        return avg, se

    for start in range(0, draws, 50):
        k = min(50, draws - start)
        shock = rng.normal(size=(k, len(daily), 1)) * np.sqrt(rho) * n
        shock += rng.normal(size=(k, *n.shape)) * np.sqrt((1 - rho) * n)
        sums = sigma * shock - effect * n * known
        total = sums.sum(axis=2)
        avg, se = interval(total, daily)
        good = avg + norm.isf(0.05 / 3) * se < 0
        good &= np.sum([total[:, part].sum(axis=1) < 0 for part in parts], axis=0) >= 3
        for mask, count in guards:
            mean, error = interval(sums[:, :, mask].sum(axis=2), count)
            good &= mean - 1.96 * error <= 0
        passed += np.count_nonzero(good)
    return float(passed / draws)


def assess(source):
    inputs, hashes = verified_inputs(source)
    table = pd.concat([pd.read_csv(p, usecols=["date", "tour", "tier"]) for p in inputs], ignore_index=True)
    # The sealed A population has known outcomes. Reuse its start-day ranks with a dummy outcome.
    rows = {i: {"date": d, "y": "0"} for i, d in enumerate(table.date)}
    scored = table.iloc[list(scoring_rows(rows))]
    mapping = tier_mapping()
    return dict(
        shards=hashes,
        rows=len(table),
        scored=len(scored),
        days=scored.date.nunique(),
        dates=[scored.date.min(), scored.date.max()],
        draws=2000,
        seed=20270102,
        historical_se=0.00172 / (2 * 1.96),
        tiers=scored.tier.value_counts().to_dict(),
        ideal=design_power(scored, mapping, 0.002),
        sensitivity=design_power(scored, mapping, 0.001),
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("source", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    result = assess(args.source)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps(result))
