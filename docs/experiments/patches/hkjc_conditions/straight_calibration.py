"""EXP-146. Retrospective developer data only. No rank or production changes."""
from collections import defaultdict
import json
import math
from pathlib import Path
import sys

import straight
import straight_diagnostic as diagnostic


def distribution(logp, alpha):
    high = max(logp)
    weights = [math.exp((x - high) * alpha) for x in logp]
    total = math.fsum(weights)
    p = [x / total for x in weights]
    if not all(math.isfinite(v) and v > 0 for v in p):
        raise ValueError('invalid power transform')
    return p


def slope(history):
    """Regularised multinomial MLE with a 1±0.2 prior, using only closed days."""
    if not history:
        return 1.
    a = 1.
    lo, hi = .5, 1.5
    for _ in range(24):
        score = -25 * (a - 1)
        information = 25.
        for logs, winner in history:
            q = distribution(logs, a)
            mean = math.fsum(p * x for p, x in zip(q, logs))
            score += logs[winner] - mean
            information += math.fsum(p * (x - mean)**2 for p, x in zip(q, logs))
        if abs(score) < 1.e-9 or (score > 0 and a == hi) or (score < 0 and a == lo):
            return a
        if score < 0:
            hi = a
        else:
            lo = a
        proposed = max(.5, min(1.5, a + score / information))
        a = proposed if lo <= proposed <= hi else (lo + hi) / 2
        if hi - lo < 1.e-10:
            return a
    raise ArithmeticError('slope did not converge')


def losses(p, winner):
    return (-math.log(p[winner]), math.fsum((v - int(i == winner))**2 for i, v in enumerate(p)))


def analyse(events, days):
    # Reuse the strict input, class, calendar and rank checks.
    audit = diagnostic.analyse(events, days)
    eligible = list(audit['daily_totals'])
    rows = defaultdict(list)
    for event in events:
        day = event['date']
        if day not in audit['daily_totals'] or event['venue'] != '沙田' or event['track'] != 'Turf':
            continue
        _, ps = straight._validate(event)
        if ps is None:
            raise ValueError('missing evaluation probabilities')
        runners = event['runners']
        winner, = [i for i,r in enumerate(runners) if r['finish'] == 1]
        top, = [i for i,r in enumerate(runners) if r['rank'] == 1]
        rows[day].append((event['race'], event['distance'], ps, top, winner))
    matrix, summary, trace = [], {}, {}
    history = {1000: [], 1200: [], 'turf': []}
    for day in eligible:
        totals = [[0, 0., 0.] for _ in range(6)]
        events_today = sorted(rows[day])
        if not events_today:
            matrix.append([x for parts in totals for x in parts])
            continue
        # No outcome from this day is added to the estimates until all races finish.
        used = {d for _, d, *_ in events_today if d in (1000, 1200)}
        alphas = {k: slope(history[k]) for k in [*sorted(used), 'turf']} if used else {}
        trace[day] = {str(k): [len(history[k]), a] for k, a in alphas.items()}
        pending = []
        for race, dist, ps, top, winner in events_today:
            logs = [math.log(p) for p in ps]
            pending.append((dist, logs, winner))
            if dist not in used:
                continue
            q, pooled = (distribution(logs, alphas[k]) for k in (dist, 'turf'))
            if any(v[top] != max(v) for v in (ps, q, pooled)):
                raise ValueError('changed order')
            proposed = losses(q, winner)
            contrasts = ((0, ps), (2, pooled)) if dist == 1000 else ((4, ps),)
            for start, reference in contrasts:
                for i, base_loss in enumerate(losses(reference, winner)):
                    target = totals[start + i]
                    target[0] += 1
                    target[1] += base_loss
                    target[2] += proposed[i]
            for period in ('overall', straight._season(straight._day(day))):
                key = f'{period}_{dist}'
                out = summary.setdefault(key, dict(n=0, wins=0, base=0., course=0., pooled=0.))
                out['n'] += 1
                out['wins'] += int(top == winner)
                out['base'] += ps[top]
                out['course'] += q[top]
                out['pooled'] += pooled[top]
        for dist, logs, winner in pending:
            history['turf'].append((logs, winner))
            if dist in (1000, 1200):
                history[dist].append((logs, winner))
        matrix.append([x for parts in totals for x in parts])
    if any(r[0] != a[0] or r[12] != a[3] for r, a in zip(matrix, audit['daily_totals'].values())):
        raise ValueError('comparison count mismatch')
    return dict(summary=summary, history=trace, matrix=matrix, eligible_for_promotion=False)


def run(root):
    import dataset
    days, pack, events, counts = dataset.load_inputs(root)
    if len(events) != 3156 or len(pack) != 3156 or dataset.monthly_probabilities(events, pack) != 33:
        raise ValueError('incomplete development events')
    result = analyse(events, days)
    if len(result['matrix']) != 264 or [sum(r[k] for r in result['matrix']) for k in range(0,18,3)] != [111]*4 + [357]*2:
        raise ValueError('incomplete cohorts')
    return result


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('straight_calibration.py PINNED_DEV_DIR')
    print(json.dumps(run(Path(sys.argv[1])), ensure_ascii=False, sort_keys=True, allow_nan=False))
