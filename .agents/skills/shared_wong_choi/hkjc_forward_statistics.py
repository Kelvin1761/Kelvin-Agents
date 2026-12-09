"""Pure paired statistics for sealed HKJC forward samples; no I/O or verdicts."""
from collections import defaultdict
from datetime import date
import math

import numpy as np


def paired_logloss(races):
    """Summarise complete races joined to their sole winner, clustered by HK day.

    Caller must authenticate the seal and verify exact sample membership before
    reading outcomes; this function deliberately does not perform any I/O.
    """
    by_day = defaultdict(list)
    keys = set()
    for race in races:
        day = date.fromisoformat(race['date']).isoformat()
        key = (race['meeting'], race['race'])
        if key in keys:
            raise ValueError('duplicate race')
        keys.add(key)
        rows = race['rows']
        winners = [row for row in rows if row.get('winner') is True]
        if len(winners) != 1 or len(rows) < 2:
            raise ValueError('missing or ambiguous winner')
        for side in ('a', 'b'):
            probs = [row[side] for row in rows]
            if (any(type(p) not in (int, float) or not math.isfinite(p) or p <= 0 or p > 1 for p in probs)
                    or not math.isclose(sum(probs), 1.0, abs_tol=1e-8)):
                raise ValueError('invalid probability field')
        w = winners[0]
        by_day[day].append(math.log(w['a']) - math.log(w['b']))
    if not by_day:
        raise ValueError('empty sample')
    days = sorted(by_day)
    values = [v for day in days for v in by_day[day]]
    delta = sum(values) / len(values)
    rng = np.random.default_rng(0)
    ge_zero = 0
    for _ in range(2000):
        chosen = rng.integers(0, len(days), len(days))
        sample = [v for i in chosen for v in by_day[days[i]]]
        ge_zero += sum(sample) >= 0
    return {'delta_logloss': delta, 'p_dlogloss_ge0_boot': ge_zero / 2000,
            'races': len(values), 'days': len(days), 'bootstrap_replicates': 2000, 'seed': 0}
