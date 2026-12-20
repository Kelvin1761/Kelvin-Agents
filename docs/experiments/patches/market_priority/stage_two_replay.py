"""EXP-20261220-104. Local replay with an independently verified development input."""
from collections import defaultdict

import numpy as np

from stage_two_loss import losses
from temperature_blocks import check as verify_previous
from temperature_daily import DAYS, GRID, ONE, START, TOTAL, past_fit

SHAPE = (DAYS, 3, len(GRID), len(GRID)+2)


def score(days, n):
    x, counts = np.asarray(days), np.asarray(n)
    if (x.shape != SHAPE or x.dtype.kind != 'f' or not np.isfinite(x).all() or np.any(x < 0)
            or counts.shape != (DAYS,) or counts.dtype.kind not in 'iu'
            or counts.min() < 2 or counts.max() > 250 or counts.sum() != TOTAL):
        raise ValueError('invalid anonymous totals')
    params = np.stack([x[..., 0], x[..., 1], x[..., 0]+x[..., 1]])
    a, b, shared = past_fit(params.transpose(0, 2, 1, 3)).transpose(0, 2, 1)
    pair = x[START:, :, :, 2:]
    i, k = np.indices(a.shape)
    result = {'test_races': int(counts[START:].sum()), 'test_days': int(DAYS-START)}
    for label, indices in (('win', a), ('second', b), ('shared', shared)):
        result[label+'_grid'] = [np.bincount(c, minlength=len(GRID)).tolist() for c in indices.T]
    for label, value in (('separate', pair[i, k, a, b]), ('same', pair[i, k, a, a]),
                         ('fixed', pair[:, :, ONE, ONE]), ('pooled', pair[i, k, shared, shared])):
        result[label] = (value.sum(0)/result['test_races']).tolist()
    return result


def replay(source, audit, root, reference):
    from agreement_replay import DAY_ROSTER, PRICE_INDEX, day_fingerprint, paired_replay
    from leader_only import MODEL_SHARE, _inputs, project

    previous = np.array(verify_previous(reference['counts']))
    groups = defaultdict(list)

    def observe(day, model, market, first, second):
        m, p = _inputs(model, market)
        bases = np.stack([project(m, p), MODEL_SHARE*m + (1-MODEL_SHARE)*p, p])
        groups[day].append(losses(bases, first, second))

    meta = paired_replay(source, audit, root, observe=observe)
    if (meta['price_index_sha256'] != PRICE_INDEX or day_fingerprint(groups) != DAY_ROSTER
            or meta['days'] != DAYS or len(groups) != DAYS or meta['input_races'] != 4213
            or meta['paired_races'] != TOTAL):
        raise ValueError('development coverage changed')
    counts = [len(groups[d]) for d in sorted(groups)]
    if sum(counts) != TOTAL or counts != previous[:, 0].tolist():
        raise ValueError('day sizes changed')
    sums = np.array([np.sum(groups[d], axis=0) for d in sorted(groups)])
    diag = np.diagonal(sums[..., 2:], axis1=2, axis2=3)
    original = np.stack([sums[..., 0], diag], axis=-1).reshape(DAYS, -1)
    if not np.allclose(original, previous[:, 1:], rtol=0., atol=1e-9):
        raise ValueError('daily winner or single-power Q losses did not reproduce')
    rounded = sums.round(7)
    result = score(rounded, counts)
    full = score(sums, counts)
    for key, value in result.items():
        if not np.allclose(value, full[key], rtol=0., atol=1e-8):
            raise ValueError('rounding changed estimates')
    return {'counts': [[n]+d.reshape(-1).tolist() for n, d in zip(counts, rounded)],
            'estimates': result, 'research_only': True, 'promotion_allowed': False}
