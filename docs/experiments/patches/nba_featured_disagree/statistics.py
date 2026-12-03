"""Frozen statistical primitives for EXP-20261202-03 (not a data loader)."""
import random
from collections import defaultdict

ARMS = ('DS', 'AV_H1', 'AV_H3', 'AV_H4')
SEED = 20261203
DRAWS = 2000


def cluster_roi(rows):
    """ROI and percentile day-cluster bootstrap; rows contain day and pnl."""
    groups = defaultdict(list)
    for row in rows:
        groups[row['day']].append(row['pnl'])
    if not groups:
        return {'n': 0, 'roi': None, 'ci95': [None, None], 'p_one_sided': None}
    days = sorted(groups)
    roi = sum(sum(v) for v in groups.values()) / sum(map(len, groups.values()))
    rng = random.Random(SEED)
    samples = []
    for _ in range(DRAWS):
        chosen = [groups[rng.choice(days)] for _ in days]
        samples.append(sum(sum(v) for v in chosen) / sum(map(len, chosen)))
    samples.sort()
    return {'n': sum(map(len, groups.values())), 'roi': roi,
            'ci95': [samples[50], samples[1949]],
            'p_one_sided': (sum(v >= 0 for v in samples) + 1) / (DRAWS + 1)}


def holm(p_values):
    """Four-member family; unavailable p-values conservatively count as 1."""
    ordered = sorted(ARMS, key=lambda arm: (p_values.get(arm) if p_values.get(arm) is not None else 1, arm))
    result, previous = {}, 0.0
    for i, arm in enumerate(ordered):
        p = p_values.get(arm)
        previous = max(previous, min(1.0, (1.0 if p is None else p) * (len(ARMS) - i)))
        result[arm] = previous
    return result
