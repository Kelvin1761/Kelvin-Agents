"""Paired binary log-loss, clustered by Sydney game day; no I/O."""
from collections import defaultdict
from datetime import date
import math

import numpy as np


def loss(p, y):
    if type(p) not in (int, float) or not math.isfinite(p) or not 0 < p < 1:
        raise ValueError('invalid probability')
    if type(y) is not int or y not in (0, 1):
        raise ValueError('invalid outcome')
    return -math.log(p) if y else -math.log1p(-p)


def paired_logloss(legs):
    """Bootstrap whole days with replacement, weighted by number of legs."""
    by_day = defaultdict(list)
    for row in legs:
        day = date.fromisoformat(row['date']).isoformat()
        by_day[day].append(loss(row['b'], row['y']) - loss(row['a'], row['y']))
    if not by_day:
        raise ValueError('empty sample')
    days = sorted(by_day)
    values = [x for day in days for x in by_day[day]]
    rng = np.random.default_rng(0)
    boot = []
    for _ in range(2000):
        indices = rng.integers(0, len(days), len(days))
        sample = [x for i in indices for x in by_day[days[i]]]
        boot.append(sum(sample) / len(sample))
    return {'delta_logloss': sum(values) / len(values),
            'ci_95': [float(x) for x in np.quantile(boot, [0.025, 0.975])],
            'p_dlogloss_ge0_boot': sum(x >= 0 for x in boot) / len(boot),
            'legs': len(values), 'days': len(days), 'bootstrap_replicates': 2000, 'seed': 0}


def market_comparison(legs):
    """Paired log-loss differences on the same settled two-way priced legs."""
    available = []
    for row in legs:
        p = row.get('market_devig_close')
        if type(p) not in (int, float) or not math.isfinite(p) or not 0 < p < 1:
            continue
        market_loss = loss(p, row['y'])
        available.append((loss(row['a'], row['y']) - market_loss,
                          loss(row['b'], row['y']) - market_loss))
    n = len(available)
    return {'legs': n, 'eligible_legs': len(legs), 'coverage': n / len(legs) if legs else 0.0,
            'a_minus_market_logloss': sum(x[0] for x in available) / n if n else None,
            'b_minus_market_logloss': sum(x[1] for x in available) / n if n else None}
