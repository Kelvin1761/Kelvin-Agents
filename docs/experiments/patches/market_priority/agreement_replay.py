"""EXP-20261220-87: local, pinned AU dev replay. Output only grouped counts."""
import hashlib
from collections import defaultdict
from datetime import date

from agreement_blocks import checked

from leader_agreement import metrics, summarize
from model_priority_audit import paired_replay, PRICE_INDEX


DAY_ROSTER = '20dff8e6062b3d07e5c5a1ab4f4cf8276c6be833a80e57ca6f914434b21dbcc9'


def day_fingerprint(days):
    return hashlib.sha256('\n'.join(sorted(days)).encode('ascii')).hexdigest()


def collect(source, audit, root):
    days = defaultdict(list)

    def observe(day, model, market, first, second):
        if type(day) is not str or date.fromisoformat(day).isoformat() != day:
            raise ValueError('invalid development day')
        result = metrics(model, market, first, second)
        if result['n'] < 4:
            raise ValueError('unexpected small field')
        days[day].append(result)

    meta = paired_replay(source, audit, root, observe=observe)
    all_rows = [row for day in sorted(days) for row in days[day]]
    if (meta['price_index_sha256'] != PRICE_INDEX or len(days) != 86
            or day_fingerprint(days) != DAY_ROSTER or meta['days'] != 86
            or meta['input_races'] != 4213 or meta['paired_races'] != 2422 or len(all_rows) != 2422
            or sum(r['agreed'] for r in all_rows) != 1250
            or sum(r['leader_top2'] for r in all_rows) != 1127
            or sum(r['leader_top2'] for r in all_rows if r['agreed']) != 751):
        raise ValueError('unexpected development cohort')
    groups = {method: summarize(all_rows, method) for method in 'ABC'}
    packed = {}
    fields = ('n', 'top2', 'win')
    for method, group in groups.items():
        strata = {s['key']: i for i, s in enumerate(group['strata'])}
        blocks = []
        for day in sorted(days):
            chunk = []
            for item in summarize(days[day], method)['strata']:
                chunk.append([strata[item['key']], *(item[side][field] for side in ('agreed', 'differs')
                                                    for field in fields)])
            blocks.append(chunk)
        packed[method] = blocks
    return {'groups': groups, 'counts': checked(packed), 'promotion_allowed': False, 'research_only': True}
