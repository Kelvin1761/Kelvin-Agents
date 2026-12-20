"""EXP-20261220-96, development-only. Dates and identities stay on this machine."""
from collections import defaultdict
from math import fsum, isfinite

from agreement_replay import DAY_ROSTER, PRICE_INDEX, day_fingerprint, paired_replay
from leader_only import metrics


BASES = ('model', 'blend', 'ranked', 'power')
ARMS = ('leader',) + BASES
# Reproduce previously published estimates before accepting any new contrast.
REFERENCE = {'model': (1.953905, 3.212622), 'ranked': (1.870894, 3.088339),
             'power': (1.771336, 2.973775)}


def replay(source, audit, root):
    rows = defaultdict(list)

    def observe(day, model, market, first, second):
        if len(model) < 4:
            raise ValueError('unexpected small field')
        rows[day].append(metrics(model, market, first, second))

    meta = paired_replay(source, audit, root, observe=observe)
    if (meta['price_index_sha256'] != PRICE_INDEX or day_fingerprint(rows) != DAY_ROSTER
            or meta['days'] != 86 or len(rows) != 86 or meta['input_races'] != 4213
            or meta['paired_races'] != 2422 or sum(map(len, rows.values())) != 2422):
        raise ValueError('development coverage changed')
    ordered = [rows[day] for day in sorted(rows)]
    all_rows = [race for day in ordered for race in day]
    scores = {arm: [fsum(r[arm][j] for r in all_rows)/len(all_rows)
                    for j in range(3)] for arm in ARMS}
    for arm, targets in REFERENCE.items():
        if any(not isfinite(x) or abs(x-y) > 5.01e-7 for x, y in zip(scores[arm], targets)):
            raise ValueError('previous estimate did not reproduce')
    data = [[round(fsum(r['leader'][j]-r[base][j] for r in day), 11)
             for base in BASES for j in range(3)] + [len(day)] for day in ordered]
    return {'counts': data, 'estimates': scores,
            'tied': sum(int(r['tied']) for r in all_rows),
            'changed': sum(int(r['changed']) for r in all_rows),
            'research_only': True, 'promotion_allowed': False}
