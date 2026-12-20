"""EXP-134. Conditional calibration of the same three tickets on pinned HK dev."""
from collections import defaultdict
import hashlib
import json
import math
import sys

import numpy as np

import preview_replay as replay

POOLS = tuple(replay.MARKETS)


def multiplicity(podium, groups):
    """Number of winning tickets, as opposed to the event of any winner."""
    first, second, third = podium
    q = tuple(sorted((first, second)))
    return (int(q in groups['QIN']),
            sum(pair in groups['QPL'] for pair in (
                q, tuple(sorted((first, third))), tuple(sorted((second, third))))),
            int(podium in groups['TCE']))


def probabilities(model_order, plain_order, groups):
    """Three estimates for each pool, evaluated on exactly the same cards."""
    n = len({h for order in model_order for h in order})
    if n < 4 or len(model_order) != n * (n - 1) * (n - 2) or model_order.keys() != plain_order.keys():
        raise ValueError('incomplete outcomes')
    if set(groups) != set(POOLS):
        raise ValueError('incomplete pools')
    if any(len(set(tickets)) != 3 or len(tickets) != 3 for tickets in groups.values()):
        raise ValueError('expected three unique tickets')
    if any(len(order) != 3 or len(set(order)) != 3 for order in model_order):
        raise ValueError('invalid order')
    stats = np.array([multiplicity(o, groups) for o in model_order])
    weights = np.array([[p, plain_order[o], 1 / len(model_order)] for o, p in model_order.items()])
    if not (np.isfinite(weights).all() and (weights >= 0).all()
            and np.allclose(weights.sum(0), 1, rtol=0, atol=1e-8)):
        raise ValueError('invalid distribution')
    if not np.array_equal(stats.sum(0), [6*(n-2), 18*(n-2), 3]):
        raise ValueError('unrecognized combination')
    return (stats > 0).T @ weights, stats.T @ weights[:, 0]


def forecasts(pack):
    """Store the three estimates before matching any current-month results."""
    by_race = {}
    last = None
    for key, (scores, _) in sorted(pack.items()):
        day = key[0]
        if day < replay.TARGET_START:
            continue
        cutoff = day[:7] + '-01'
        if cutoff != last:
            params, fit = replay.monthly_fit(pack, cutoff)
            print('projecting', cutoff, len(by_race), file=sys.stderr, flush=True)
            last = cutoff
        groups, calibrated = replay.picks_before(scores, day, params, fit, with_order=True)
        ids = sorted(scores)
        win = replay.model.win_probs([scores[i] for i in ids], params['beta_win'])
        order, p = replay.ticket_preview.joint(np.asarray(win), 1., 1.)
        plain = {tuple(ids[i] for i in ix): w for ix, w in zip(order, p)}
        probs, expected = probabilities(calibrated, plain, groups)
        by_race[key] = (groups, probs, expected)
    return by_race


def run(path):
    days, pack, excluded = replay.load_pinned(path)
    projections = forecasts(pack)
    if len(projections) != 2358:
        raise ValueError('forecast population changed')
    daily = defaultdict(lambda: np.zeros((3, 3)))
    summaries = defaultdict(lambda: np.zeros((3, 11)))
    for key, (groups, probs, expected) in sorted(projections.items()):
        day, _ = key
        positions = pack[key][1]['positions']
        order = tuple(sorted(positions, key=positions.get)[:3])
        if [positions[i] for i in order] != [1, 2, 3]:
            raise ValueError('ambiguous outcome')
        hits = np.array(multiplicity(order, groups))
        success = hits > 0
        loss = (probs - success[:, None])**2
        daily[day] += loss
        record = np.column_stack([np.ones(3), success, hits, expected, probs, loss, hits > 1])
        for span in (replay.season(day), 'all'):
            summaries[span] += record
    matrix = []
    counts = defaultdict(int)
    for day, _ in projections:
        counts[day] += 1
    for day in days:
        if day >= replay.TARGET_START:
            row = []
            for model, harville, equal in daily[day]:
                row.extend((counts[day], model, harville, counts[day], model, equal))
            matrix.append(row)
    digest = hashlib.sha256(json.dumps(matrix, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return dict(columns=['n', 'any', 'wins', 'expected_wins', 'model', 'plain', 'uniform',
                         'loss_model', 'loss_plain', 'loss_uniform', 'multiple'],
                excluded=dict(excluded), pools=list(POOLS),
                summary={k: v.tolist() for k, v in summaries.items()}, digest=digest, matrix=matrix)


if __name__ == '__main__':
    print(json.dumps(run(sys.argv[1]), sort_keys=True, allow_nan=False))
