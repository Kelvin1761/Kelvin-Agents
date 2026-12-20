"""Same-capital HK local all-up basket diagnostics on a sealed dev replay.

Source: HKJC's All Up combination table. No new selections or new predictions.
The inputs are nominal gross payout multiples for each single, double and
triple averaged separately. A covered stake of one is divided between lines.
"""
from __future__ import annotations
import hashlib
import json
import math


PIN = 'ef8f72c59ecdcf7c597ab95349f4bcc7342ce1e4803db3ce32f11280d5010d78'
LINES = {
    'singles': (3, 0, 0), '3x1': (0, 0, 1), '3x3': (0, 3, 0),
    '3x4': (0, 3, 1), '3x6': (3, 3, 0), '3x7': (3, 3, 1),
}
CONTRASTS = ('3x1', '3x3', '3x7')


def bets(single, double, triple):
    """One stake per basket, divided equally across its constituent lines."""
    values = (single, double, triple)
    if any(type(v) not in (float, int) or not math.isfinite(v) or v < 0 for v in values):
        raise ValueError('invalid gross payout')
    return {label: math.fsum(v*n for v, n in zip(values, parts))/sum(parts)
            for label, parts in LINES.items()}


def _positive(gross):
    # Exact break-even sometimes lands one floating-point step above 1.
    return int(gross > 1 and not math.isclose(gross, 1, abs_tol=1e-12, rel_tol=0))


def _summary(values):
    n = len(values)
    equity = peak = drawdown = 0.
    for v in values:
        equity += v - 1
        peak = max(peak, equity)
        drawdown = max(drawdown, peak-equity)
    return {'days': n, 'profitable_days': sum(map(_positive, values)),
            'zero_return_days': sum(v == 0 for v in values),
            'break_even_days': sum(math.isclose(v, 1, abs_tol=1e-12, rel_tol=0) for v in values),
            'max_drawdown': drawdown if n else None, 'roi': math.fsum(values)/n-1 if n else None}


def compare(rows):
    """Input is the paired 18-column matrix produced by three_leg.evaluate."""
    if not isinstance(rows, list) or not rows:
        raise ValueError('missing matrix')
    markets = ('WIN','PLA')
    series = {m: {k: [] for k in LINES} for m in markets}
    days = []
    for row in rows:
        if (type(row) is not list or len(row) != 18 or type(row[0]) is not int or row[0] not in (0, 1)
                or any(type(n) is not int or n != row[0] for n in row[::3])):
            raise ValueError('incomplete paired day')
        if any(type(v) not in (float, int) or not math.isfinite(v) or v < 0 for v in row):
            raise ValueError('invalid matrix cell')
        if not row[0]:
            if any(row):
                raise ValueError('unexpected payout on excluded day')
            days.append([0]*18)
            continue
        if any(row[k+1] != row[k+4] for k in (0, 6, 12)):
            raise ValueError('inconsistent triple')
        if any(not math.isclose(row[12+i], (row[i]+row[6+i])/2, abs_tol=1e-12, rel_tol=0)
               for i in (1, 2, 4, 5)):
            raise ValueError('inconsistent paired returns')
        day = []
        for m, start in zip(markets, (0, 6)):
            values = bets(row[start+2], row[start+5], row[start+1])
            for name, gross in values.items():
                series[m][name].append(gross)
            for name in CONTRASTS:
                day.extend((1, _positive(values[name]), _positive(values['singles'])))
        days.append(day)
    return {'matrix': days, 'summary': {m: {k: _summary(vals) for k, vals in group.items()}
                                        for m, group in series.items()},
            'eligible_for_promotion': False, 'nominal_only': True}


def replay(rows):
    digest = hashlib.sha256(json.dumps(rows, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    if digest != PIN or len(rows) != 352 or sum(r[0] for r in rows) != 286:
        raise ValueError('unrecognized paired dev matrix')
    return compare(rows)
