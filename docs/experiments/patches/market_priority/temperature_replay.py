"""EXP-20261220-100. No production imports outside pinned development wrappers."""
from collections import defaultdict

import numpy as np

from agreement_replay import DAY_ROSTER, PRICE_INDEX, day_fingerprint, paired_replay
from leader_only import MODEL_SHARE, _inputs, project
from temperature_daily import DAYS, GRID, ONE, START, TOTAL, past_fit

# Re-check full-dev metrics before any later-day comparisons.
ORDERED_ARMS = ('leader', 'blend', 'power')


def daily_loss(model, market, first, second):
    """Field-level totals for all fixed powers at once. No tie-break revision."""
    m, p = _inputs(model, market)
    if (len(m) < 4 or first == second or any(isinstance(i, (bool, np.bool_))
            or not isinstance(i, (int, np.integer)) or not 0 <= i < len(m) for i in (first, second))):
        raise ValueError('invalid result indices')
    bases = np.array([project(m, p), MODEL_SHARE*m + (1-MODEL_SHARE)*p, p])
    scores = np.log(bases)[:, None, :] * GRID[None, :, None]
    v = np.exp(scores-scores.max(axis=-1, keepdims=True))
    win = v/v.sum(axis=-1, keepdims=True)
    a, b = win[..., first], win[..., second]
    pair = a*b*(1/(1-a)+1/(1-b))
    if (not np.isfinite(pair).all() or np.any(pair <= 0) or np.any(pair > 1)
            or np.any(a <= 0) or np.any(a >= 1)):
        raise ValueError('invalid probability')
    return -np.log(np.stack([a, pair], axis=-1))


def summarize(counts, scores):
    """No use of today's outcome until its forecast parameter has been selected."""
    n, losses = np.asarray(counts), np.asarray(scores)
    if (n.dtype.kind not in 'iu' or n.shape != (DAYS,) or n.min() <= 0 or n.sum() != TOTAL
            or losses.shape != (DAYS, len(ORDERED_ARMS), len(GRID), 2)
            or not np.isfinite(losses).all() or np.any(losses < 0)):
        raise ValueError('invalid aggregated input')
    idx = past_fit(losses[..., 0].transpose(1, 0, 2)).T
    adapted = losses[np.arange(START, DAYS)[:, None], np.arange(len(ORDERED_ARMS)), idx]
    fixed = losses[START:, :, ONE]
    denom = int(n[START:].sum())
    return {'test_races': denom, 'test_days': int(DAYS-START),
            'adapted': (adapted.sum(axis=0)/denom).tolist(),
            'fixed': (fixed.sum(axis=0)/denom).tolist(),
            'index_histogram': [np.bincount(ix, minlength=len(GRID)).tolist() for ix in idx.T]}


def replay(source, audit, root, reference):
    rows = defaultdict(list)

    def observe(day, model, market, first, second):
        rows[day].append(daily_loss(model, market, first, second))

    meta = paired_replay(source, audit, root, observe=observe)
    if (meta['price_index_sha256'] != PRICE_INDEX or day_fingerprint(rows) != DAY_ROSTER
            or meta['days'] != DAYS or len(rows) != DAYS or meta['input_races'] != 4213
            or meta['paired_races'] != TOTAL or sum(map(len, rows.values())) != TOTAL):
        raise ValueError('development coverage changed')
    counts = [len(rows[d]) for d in sorted(rows)]
    scores = np.array([np.sum(rows[d], axis=0) for d in sorted(rows)]).round(11)
    if counts != [x[-1] for x in reference['counts']]:
        raise ValueError('day sizes changed')
    baseline = scores.sum(axis=0)[:, ONE, :]/TOTAL
    targets = np.asarray([reference['estimates'][k][:2] for k in ORDERED_ARMS])
    if not np.allclose(baseline, targets, atol=1e-11, rtol=0):
        raise ValueError('previous results did not reproduce')
    data = [[n]+day.reshape(-1).tolist() for n, day in zip(counts, scores)]
    return {'counts': data, 'estimates': summarize(counts, scores),
            'research_only': True, 'promotion_allowed': False}
