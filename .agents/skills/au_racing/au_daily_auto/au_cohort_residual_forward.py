"""EXP-20261216-03: frozen forward from daily AU review cohorts."""
import json
import math
import os
from datetime import date
from pathlib import Path

import numpy as np

START = "2026-12-17"
TARGET_HORSES = 4107
COHORT = "tag:濕地好手"
STATUS_FILE = "au-wet-cohort-forward-status.json"


def read_days(review_dir):
    days = []
    for path in sorted(Path(review_dir).glob("*.json")):
        try:
            day = date.fromisoformat(path.stem).isoformat()
        except ValueError:
            continue
        if day < START:
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        cohorts = doc["cohorts"]
        if not isinstance(cohorts, list):
            raise ValueError(f"{path}: cohorts is not a list")
        matches = [c for c in cohorts if c.get("cohort") == COHORT]
        if len(matches) > 1:
            raise ValueError(f"{path}: duplicate cohort")
        if not matches:
            continue
        c = matches[0]
        n, hits, expected = c["today_n"], c["today_hits"], c["today_model_expected"]
        if (type(n) is not int or n <= 0 or type(hits) is not int or not 0 <= hits <= n
                or isinstance(expected, bool) or not isinstance(expected, (int, float))
                or not math.isfinite(expected) or not 0 <= expected <= n):
            raise ValueError(f"{path}: invalid cohort values")
        days.append((day, hits - expected, n))
    return days


def evaluate(days, *, draws=10000, seed=20261216):
    if type(draws) is not int or draws <= 0:
        raise ValueError("draws must be a positive integer")
    selected, n = [], 0
    for day in days:
        selected.append(day)
        n += day[2]
        if n >= TARGET_HORSES:
            break
    if n < TARGET_HORSES:
        return None
    sums = np.array([d[1] for d in selected])
    counts = np.array([d[2] for d in selected])
    rng = np.random.default_rng(seed)
    samples = []
    for offset in range(0, draws, 1000):
        indices = rng.integers(0, len(selected), size=(min(1000, draws - offset), len(selected)))
        samples.extend((sums[indices].sum(axis=1) / counts[indices].sum(axis=1)).tolist())
    lo, hi = (float(x) for x in np.quantile(samples, [0.025, 0.975]))
    return {"cutoff": selected[-1][0], "days": len(selected), "horses": n,
            "residual": float(sums.sum() / n), "ci95": [lo, hi],
            "verdict": "supported" if hi < 0 else "rejected" if lo > 0 else "undecided"}


def update(review_dir, status_path):
    status_path = Path(status_path)
    if status_path.exists():
        existing = json.loads(status_path.read_text(encoding="utf-8"))
        if existing.get("evaluation") is not None:
            return existing
    days = read_days(review_dir)
    result = evaluate(days)
    status = {"races_collected": result["horses"] if result else sum(d[2] for d in days),
              "target_races": TARGET_HORSES, "evaluation": result}
    status_path.parent.mkdir(parents=True, exist_ok=True)
    temp = status_path.with_suffix(".tmp")
    temp.write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, status_path)
    return status
