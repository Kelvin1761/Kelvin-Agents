"""EXP-138 — anonymous paired HK diagnostics. No tuning or scoring writes."""
from collections import Counter, defaultdict
from datetime import date
from itertools import groupby
import json
import math
from pathlib import Path
import sys

import dataset
import handicap
import straight


def periods(day):
    d = date.fromisoformat(day)
    return ('overall', str(d.year - int(d.month < 9)))


def diagnostics(events):
    groups = defaultdict(lambda: [0, 0., 0, 0., 0, 0])
    prior = Counter()
    def add(day, label, r):
        for period in periods(day):
            row = groups[period, label]
            row[0] += 1
            row[1] += r['p']
            row[2] += int(r['finish'] == 1)
            row[3] += r['p'] * (1 - r['p'])
            row[4] += int(r['finish'] <= 3)
            row[5] += int(r['finish'] <= 2)
    for day, meeting in groupby(events, key=lambda e: e['date']):
        pending = []
        for event in meeting:
            runners = event['runners']
            if not runners or any(r['p'] is None for r in runners):
                continue
            top = next(r for r in runners if r['rank'] == 1)
            add(day, 'all_top1', top)
            if event['venue'] == '沙田' and event['track'] == 'Turf' and event['distance'] in (1000, 1200):
                add(day, 'st_' + str(event['distance']) + '_top1', top)
            g = event['grade']
            if g is None:
                continue
            weights = [r['weight'] for r in runners]
            mean = math.fsum(weights) / len(weights) if all(weights) else None
            for r in runners:
                last, earlier = r['prev'], r['prev2']
                if mean is not None:
                    add(day, 'wt_above_mean' if r['weight'] > mean else 'wt_not_above_mean', r)
                if last is None or last['grade'] is None:
                    continue
                if g < last['grade']:
                    continue
                group = 'same' if g == last['grade'] else 'drop'
                if r['rating'] is not None and last['rating'] is not None:
                    fall = r['rating'] < last['rating']
                    add(day, group + ('_cut' if fall else '_no_cut'), r)
                    if fall and earlier and earlier['rating'] is not None:
                        add(day, group + ('_two_cuts' if last['rating'] < earlier['rating'] else '_one_cut'), r)
                if group != 'drop':
                    continue
                if earlier and earlier['grade'] is not None:
                    # First drop relative to the preceding start pair, not lifetime.
                    add(day, 'back_to_back_drop' if last['grade'] > earlier['grade'] else 'new_drop', r)
                if mean is not None:
                    add(day, 'drop_wt_above_mean' if r['weight'] > mean else 'drop_wt_not_above_mean', r)
                if r['trainer'] and r['jockey']:
                    pair = (r['trainer'], r['jockey'])
                    add(day, 'seen_pair_on_drop' if prior[pair] else 'unseen_pair_on_drop', r)
                    pending.append(pair)
        prior.update(pending)
    return {k: {label: row for (p, label), row in sorted(groups.items()) if p == k}
            for k in sorted({p for p, _ in groups})}


def combine(days, a, b):
    first = a['daily_logloss']
    second = {x['date']: [x['count'], x['baseline_logloss_sum'], x['candidate_logloss_sum']]
              for x in b['daily']}
    if not (set(first) | set(second)) <= set(days):
        raise ValueError('mismatched evaluation dates')
    sums = defaultdict(lambda: [0.] * 6)
    matrix = []
    for day in days:
        pair = list(first.get(day, [0, 0., 0.])) + list(second.get(day, [0, 0., 0.]))
        matrix.append(pair)
        for period in periods(day):
            for j, value in enumerate(pair):
                sums[period][j] += value
    return matrix, dict(sums)


def run(root):
    days, pack, events, counts = dataset.load_inputs(root)
    if len(events) != 3156 or len(pack) != 3156:
        raise ValueError('new identity mismatch')
    months = dataset.monthly_probabilities(events, pack)
    days = [d for d in days if d >= dataset.replay.TARGET_START]
    if len(days) != 264:
        raise ValueError('evaluation calendar')
    a, b = handicap.analyse(events), straight.analyse(events)
    matrix, sums = combine(days, a, b)
    del a['daily_logloss'], b['daily']
    return dict(months=months, inputs=dataset.PINS, source_counts=dict(counts),
                evaluation_days=len(days), races=len(events), race_days=len({e['date'] for e in events}),
                extra_diagnostics=diagnostics(events), extra_columns=['n','expected','wins','p_var','top3','top2'],
                handicap=a, straight=b, matrix=matrix, season=sums, eligible_for_promotion=False)


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit('compare_conditions.py PINNED_DEV_DIR')
    print(json.dumps(run(Path(sys.argv[1])), allow_nan=False, sort_keys=True))
