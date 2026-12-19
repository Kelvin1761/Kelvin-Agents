"""Offline stress test of prioritisation under a global null.

A single false support under an all-null stream makes FDP=1. Until the first
support the actual no-reward thresholds are deterministic. This lets us test
that risk exactly without copying the ledger code, simulating later rewards
or touching an account. Every alternative is assumed eligible in advance.
This is not an estimate of the live FDR or a production decision rule.
"""
from __future__ import annotations

import json
import math

WIDTH = 2246
REPLICATES = 131072
BATCH = 2048
SEED = 131221
REUSE = (0., .1, .25, .5, 1.)
GROUP = 16
# Only a numeric, precomputed schedule is staged for synthetic GPU work.
SCHEDULE = None


def levels(width=WIDTH):
    import lord
    if type(width) is not int or not 1 <= width <= 100000:
        raise ValueError("invalid width")
    state = lord.initial_state()
    return [state["initial_wealth"] * lord.gamma(i, state["gamma_version"])
            for i in range(1, width + 1)]


def independent_risk(alpha):
    return -math.expm1(sum(math.log1p(-a) for a in alpha))


def thresholds(alpha):
    from statistics import NormalDist
    normal = NormalDist()
    # One-sided, fixed direction. Use the small lower tail to avoid cancellation.
    return [-normal.inv_cdf(a) for a in alpha]


def _compare(score, rank_signal, cutoffs):
    """Return global-null hits for fixed order and for sorting on a pilot."""
    if hasattr(score, "gather"):
        order = rank_signal.argsort(dim=1, descending=True)
        ranked = score.gather(1, order)
    else:
        import numpy as np
        order = np.argsort(-rank_signal, axis=1)
        ranked = np.take_along_axis(score, order, axis=1)
    return (score >= cutoffs).any(1), (ranked >= cutoffs).any(1)


def _gpu_study(alpha):
    import torch
    if not torch.cuda.is_available():
        raise RuntimeError("T4 or equivalent required")
    width = len(alpha)
    cuts = torch.tensor(thresholds(alpha), device="cuda", dtype=torch.float64)
    print("NULL_SETUP", json.dumps({"width": width, "tests_per_scenario": REPLICATES,
          "independent_exact": independent_risk(alpha), "alpha_first": alpha[0],
          "alpha_last": alpha[-1], "seed": SEED, "group": GROUP}), flush=True)
    def normals(rho):
        def draw(n):
            return torch.randn(BATCH, n, dtype=torch.float64, device="cuda")
        # Near-duplicate hypotheses within a family share the same noise.
        family = draw((width + GROUP - 1) // GROUP)
        shared = family.repeat_interleave(GROUP, dim=1)[:, :width]
        return draw(width) * math.sqrt(1 - rho) + shared * math.sqrt(rho)
    assert REPLICATES % BATCH == 0
    for rho in (0., .5, .9):
        torch.manual_seed(SEED)
        counts = torch.zeros(len(REUSE) + 1, dtype=torch.long, device="cuda")
        for _ in range(REPLICATES // BATCH):
            dev, independent = normals(rho), normals(rho)
            for j, corr in enumerate(REUSE):
                pilot = corr * dev + math.sqrt(1 - corr * corr) * independent
                fixed, reordered = _compare(dev, pilot, cuts)
                if j == 0:
                    counts[0] += fixed.sum()
                counts[j+1] += reordered.sum()
        observed = counts.tolist()
        for i, n in enumerate(observed):
            print("NULL_RESULT", json.dumps({"family_corr": rho, "sort_dev_corr":
                  None if i == 0 else REUSE[i-1], "trials": REPLICATES, "hits": n,
                  "risk": n/REPLICATES}), flush=True)
        # Exact all-independent control, and the all-reused first-slot result.
        if rho == 0.:
            expected = independent_risk(alpha)
            first_only = -math.expm1(width * math.log1p(-alpha[0]))
            for n, p in [(observed[0], expected), (observed[1], expected),
                         (observed[-1], first_only)]:
                if abs(n/REPLICATES - p) > 6 * math.sqrt(p*(1-p)/REPLICATES) + 1/REPLICATES:
                    raise RuntimeError("null simulation outside reference tolerance")
    print("NULL_COMPLETE", flush=True)


def stage(path):
    from pathlib import Path
    src = Path(__file__).read_text(encoding="utf-8")
    body = src.replace("SCHEDULE = None\n", "SCHEDULE = " + json.dumps(levels()) + "\n", 1)
    if src == body:
        raise ValueError("worker staging failed")
    with Path(path).open('x', encoding='utf-8') as stream:
        stream.write(body)


if __name__ == "__main__":
    if SCHEDULE is None:
        import argparse
        cli = argparse.ArgumentParser(description="Prepare a data-free synthetic study for Colab")
        cli.add_argument("--stage", required=True)
        stage(cli.parse_args().stage)
    else:
        _gpu_study(SCHEDULE)
