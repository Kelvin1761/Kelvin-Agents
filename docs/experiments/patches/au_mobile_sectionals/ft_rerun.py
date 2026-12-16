#!/usr/bin/env python3
"""EXP-20261216-07 standalone FT place AUC; no Lpos or holdout metrics."""
import collections
import csv
import json
import statistics
import sys
from pathlib import Path

import deep
import ft

START, END = '2026-11-17', '2026-12-15'
CONSTANTS = {'f': (-0.014180191734049018, 0.7050699719814774),
             't': (-0.2971115897074165, 8.170856716536793),
             'f0': (-0.08934326029350279, 0.8343325076580963),
             't0': (-0.44367923763115763, 8.178238197026149)}


def results(path):
    out = collections.defaultdict(dict)
    with open(path, encoding='utf-8-sig') as fh:
        for row in csv.DictReader(fh):
            if not START <= row['Date'] <= END:
                continue
            try:
                key = (row['Date'], deep.norm(row['Track']), int(float(row['Race'])))
                out[key][deep.norm(row['Horse'])] = (int(float(row['Pos'])), int(float(row['Distance'])))
            except (ValueError, KeyError):
                continue
    return out


def evaluate(pages, result):
    pages = [(e, rs) for e, rs in pages if START <= e['day'] <= END]
    allruns = ft.distinct_runs(pages)
    # The approved rebuilt standards use all pre-6-Nov histories; later histories
    # only enter variants after they appear on a page available for this race day.
    known = {k: v for k, v in allruns.items() if k[1] < ft.STD_BEFORE}
    byday = collections.defaultdict(list)
    for event, runners in pages:
        byday[event['day']].append((event, runners))
    groups = {g: {arm: {'days': collections.defaultdict(list), 'covered': 0,
                         'eligible': 0, 'auc_horses': 0} for arm in ('H1', 'H2', 'H')}
              for g in ('<=1200', '>1200')}
    matched = collections.Counter()
    for day in sorted(byday):
        for key, run in ft.distinct_runs(byday[day]).items():
            known.setdefault(key, run)
        vals, _, _ = ft.build(known)
        for event, runners in byday[day]:
            rr = result.get((day, deep.norm(event['venue']), int(event['race'])), {})
            rows = []
            for runner in runners:
                name = deep.norm(runner['name'])
                if name in rr:
                    pos, distance = rr[name]
                    rows.append((pos, distance, ft.horse_arms(name, runner['runs'], day, vals, CONSTANTS)))
            distances = {r[1] for r in rows}
            if not rows or len(distances) != 1:
                continue
            group = '<=1200' if distances.pop() <= 1200 else '>1200'
            matched[group] += 1
            for arm in ('H1', 'H2', 'H'):
                bucket = groups[group][arm]
                bucket['eligible'] += len(rows)
                have = [(pos, f[arm]) for pos, _, f in rows if f[arm] is not None]
                bucket['covered'] += len(have)
                if len(have) < 4:
                    continue
                auc = deep.ev.race_auc([x[1] for x in have], [x[0] <= 3 for x in have])
                if auc is not None:
                    bucket['days'][day].append(auc)
                    bucket['auc_horses'] += len(have)
    output = {}
    for group, arms in groups.items():
        output[group] = {'matched_races': matched[group], 'arms': {}}
        for arm, bucket in arms.items():
            days = bucket.pop('days')
            bucket['auc_races'] = sum(map(len, days.values()))
            bucket['auc_days'] = len(days)
            bucket['coverage'] = bucket['covered'] / bucket['eligible'] if bucket['eligible'] else None
            bucket['place_auc_ci'] = deep.boot_days(days, statistics.mean) if days else None
            output[group]['arms'][arm] = bucket
    return output


if __name__ == '__main__':
    root = Path(sys.argv[1])
    pages = []
    # Load metadata directly: inventory.load_pages discards event identity.
    import gzip
    for path in sorted(root.glob('2026-*/[0-9]*.json.gz')):
        if not START <= path.parent.name <= END:
            continue
        with gzip.open(path, 'rt', encoding='utf-8') as fh:
            page = json.load(fh)
        if page['day'] != path.parent.name:
            raise ValueError(f'Invalid page date: {path}')
        for horse in page['runners']:
            horse['runs'] = [r for r in horse['runs'] if not r.get('unparsed') and r.get('date', '9999') < page['day']]
        pages.append((page, page['runners']))
    print(json.dumps(evaluate(pages, results(sys.argv[2])), indent=2))
