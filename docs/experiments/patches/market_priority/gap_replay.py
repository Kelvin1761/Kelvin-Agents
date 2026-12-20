"""Local paired development replay for EXP-20261220-89. Never returns dates."""
from collections import defaultdict

from agreement_replay import DAY_ROSTER, PRICE_INDEX, day_fingerprint, paired_replay
from fixed_q_diagnostic import band
from gap_contrast import summarize_days
from leader_agreement import metrics


def collect(source, audit, root):
    if [band(x) for x in (0, 3.9, 4, 9.9, 10, 14.9, 15)] != list('CCBBAAS'):
        raise ValueError('gap definition changed')
    rows = defaultdict(list)

    def observe(day, level, model, market, first, second):
        rec = metrics(model, market, first, second)
        if rec['n'] < 4:
            raise ValueError('unexpected field')
        rows[day].append((level, rec))

    meta = paired_replay(source, audit, root, observe_level=observe)
    if (meta['price_index_sha256'] != PRICE_INDEX or len(rows) != 86
            or day_fingerprint(rows) != DAY_ROSTER or meta['days'] != 86
            or meta['input_races'] != 4213 or meta['paired_races'] != 2422):
        raise ValueError('unrecognized development cohort')
    report = summarize_days(dict(rows))
    if [sum(g[k] for g in report['bands'].values()) for k in ('n', 'top2', 'win')] != [2422, 1127, 664]:
        raise ValueError('wrong race totals')
    for item in report['contrasts'].values():
        if day_fingerprint(item.pop('day_order')) != DAY_ROSTER:
            raise ValueError('changed observation days')
    return dict(report, research_only=True, promotion_allowed=False)
