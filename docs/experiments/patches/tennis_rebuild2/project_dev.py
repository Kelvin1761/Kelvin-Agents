"""Project an existing frozen SEEN_DEV cohort; no model fitting or holdout.

Usage: python3 project_dev.py COHORT_JSON OUTPUT_DIRECTORY
Outputs only 2023-01-01 <= tournament-week < 2025-07-01. Source dates
are tournament weeks, not actual match dates; available is synthetic +21d.
Never interpret this projection as point-in-time evidence or market coverage.
"""
import collections
import csv
import hashlib
import json
import pathlib
import sys

SOURCE_SHA = '285c0302f518651e62e7d2489e32c6df15db4be51638370f887538e193581b60'
START, END = '2023-01-01', '2025-07-01'

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def main():
    src, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
    if sha(src) != SOURCE_SHA:
        raise SystemExit('source SHA mismatch')
    out.mkdir(parents=True, exist_ok=True)
    doc = json.loads(src.read_text())
    if doc['split_status'] != 'SEEN_DEV' or doc['pit_verified']:
        raise SystemExit('unexpected source contract')
    rows = [r for r in doc['rows'] if START <= r['date'] < END]
    keys = [r['key'] for r in rows]
    if len(keys) != len(set(keys)):
        raise SystemExit('duplicate source keys')
    # Source scores/points are historical observations, not settlement evidence.
    fields = ('key', 'date', 'available', 'event', 'tour', 'surface', 'level',
              'round', 'best_of', 'raw_id', 'ordinal', 'a', 'b', 'y', 'sets',
              'a_points', 'b_points')
    projection = out / 'dev_projection.jsonl'
    with projection.open('w') as f:
        for row in sorted(rows, key=lambda x: x['key']):
            f.write(json.dumps({k: row[k] for k in fields}, sort_keys=True) + '\n')
    counts = collections.Counter((r['date'][:7], r['tour'], r['surface'] or 'UNKNOWN',
                                  r['level'] or 'UNKNOWN', str(r['best_of'])) for r in rows)
    with (out / 'population.csv').open('w', newline='') as f:
        w = csv.writer(f); w.writerow(['tournament_week_month', 'tour', 'surface', 'level', 'source_best_of', 'rows'])
        for key, count in sorted(counts.items()): w.writerow([*key, count])
    pair = collections.Counter()
    for row in rows:
        if row['tour'] != 'ATP': continue
        pair['source_rows'] += 1
        good = all(isinstance(p, list) and len(p) == 2 and
                   all(isinstance(n, int) and not isinstance(n, bool) for n in p) and
                   0 < p[0] < p[1] for p in (row['a_points'], row['b_points']))
        if good: pair['both_sides_valid_source_counts'] += 1
    result = {'source_sha256': SOURCE_SHA, 'window': [START, END],
              'window_end_exclusive': True, 'rows': len(rows),
              'atp': dict(pair), 'unique_source_keys': len(set(keys)),
              'source_key_sha256': hashlib.sha256(('\n'.join(sorted(keys))+'\n').encode()).hexdigest(),
              'projection_sha256': sha(projection), 'population_sha256': sha(out / 'population.csv'),
              'limitations': ['source match keys not verified canonical IDs', 'tournament week not actual match date',
                 'source point counts are not independently identity-verified', 'available is synthetic',
                 'no verified Sportsbet prices, score-to-contract settlement or resolved rules joined']}
    (out / 'manifest.json').write_text(json.dumps(result, indent=2, sort_keys=True) + '\n')
    print(json.dumps(result, indent=2, sort_keys=True))

if __name__ == '__main__': main()
