"""Paired day-cluster bootstrap computation for a prevalidated dev-only pack.

No uploader, live queue, splitting, LORD decision or model execution is provided.
The caller must establish pack provenance, completeness and preregistration;
this computation alone is not evidence that data is safe to upload or judge.
"""
from __future__ import annotations

import argparse
import json
import math
import random
from collections import defaultdict
from datetime import date
from pathlib import Path


def resolution_iterations(alpha, iterations):
    """Return the required simulation count, or None when capped."""
    required = max(iterations, int(1 / alpha))
    return required if required <= 50000 else None


def bootstrap_samples(day_ids, values, indices):
    """Resample day clusters and return the finite-corrected one-sided p."""
    import numpy as np
    count = indices.shape[1]
    counts = np.bincount(day_ids, minlength=count)
    sums = np.bincount(day_ids, weights=values, minlength=count)
    samples = sums[indices].sum(axis=1) / counts[indices].sum(axis=1)
    return samples, (1 + int((samples >= 0).sum())) / (len(samples) + 1)


def paired_bootstrap(pairs, *, seed, iterations=10000):
    """Candidate-minus-baseline loss: negative values favour the candidate.

    Day clusters have equal sampling probability. Resamples are weighted by
    their number of pairs; the one-sided p-value is P(delta* >= 0), with a finite-sample correction.
    """
    if type(seed) is not int or seed < 0 or type(iterations) is not int or iterations < 1000:
        raise ValueError('invalid bootstrap settings')
    days = defaultdict(list)
    seen = set()
    for row in pairs:
        key, day = row.get('id'), row.get('date')
        if not isinstance(key, str) or not key or key in seen:
            raise ValueError('missing or duplicate pair ID')
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError('invalid date')
        except (TypeError, ValueError) as exc:
            raise ValueError('invalid date') from exc
        seen.add(key)
        baseline, candidate = row.get('baseline_loss'), row.get('candidate_loss')
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in (baseline, candidate)):
            raise ValueError('invalid paired loss')
        days[day].append(candidate - baseline)
    if len(days) < 2:
        raise ValueError('at least two day clusters required')
    aggregates = [(sum(days[day]), len(days[day])) for day in sorted(days)]
    observed = sum(a for a, _ in aggregates) / sum(n for _, n in aggregates)
    rng = random.Random(seed)
    extreme = 0
    estimates = []
    for _ in range(iterations):
        samples = rng.choices(aggregates, k=len(aggregates))
        estimate = sum(a for a, _ in samples) / sum(n for _, n in samples)
        extreme += estimate >= 0
        estimates.append(estimate)
    estimates.sort()
    return {'ci_95': [estimates[int(.025 * (iterations - 1))], estimates[int(.975 * (iterations - 1))]],
            'effect_candidate_minus_baseline': observed,
            'p_one_sided': (extreme + 1) / (iterations + 1),
            'pairs': len(seen), 'days': len(days), 'seed': seed, 'iterations': iterations}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', type=Path, help='prevalidated paired losses JSON')
    parser.add_argument('--seed', type=int, required=True)
    parser.add_argument('--iterations', type=int, default=10000)
    args = parser.parse_args(argv)
    pairs = json.loads(args.input.read_text(encoding='utf-8'))
    print(json.dumps(paired_bootstrap(pairs, seed=args.seed, iterations=args.iterations)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
