"""EXP-20261220-85. Local AU development replay. Never export rows or dates."""
from collections import Counter, defaultdict

from conditional_partner import metrics
from model_priority_audit import PRICE_INDEX, paired_replay

METHODS = ('model', 'market', 'partner')
MEASURES = ('conditional_nll', 'hit1', 'hit2', 'hit3')
LABELS = ('all', 'first', 'second', 'miss', 'agrees', 'differs')


def summarize(source, audit, root):
    totals = {label: Counter() for label in LABELS}
    daily = defaultdict(Counter)

    def record(day, model, market, first, second):
        row = metrics(model, market, first, second)
        delta = Counter(races=1, hit=int(row['leader_hit']))
        if row['leader_hit']:
            for method in METHODS:
                for key in MEASURES:
                    delta[method + '_' + key] = row['methods'][method][key]
        for tag in ('all', row['leader_result'], 'agrees' if row['market_leader_same'] else 'differs'):
            totals[tag].update(delta)
        daily[day].update(delta)

    replay = paired_replay(source, audit, root, observe=record)
    if (replay['price_index_sha256'] != PRICE_INDEX or replay['input_races'] != 4213
            or replay['paired_races'] != 2422 or totals['all']['races'] != 2422
            or len(daily) != 86 or replay['days'] != 86):
        raise ValueError('unexpected cohort')
    if (totals['all']['hit'] != totals['first']['races'] + totals['second']['races']
            or totals['all']['hit'] != totals['agrees']['hit'] + totals['differs']['hit']):
        raise ValueError('invalid partition')
    matrix = []
    for day in sorted(daily):
        raw = daily[day]
        matrix.append([raw['partner_' + k] - raw[m + '_' + k]
                       for m in METHODS[:2] for k in MEASURES] + [raw['hit']])
    return {'method': 'au-leader-conditional-v1', 'historical_only': True,
            'promotion_allowed': False, 'totals': totals, 'contrasts': matrix}
