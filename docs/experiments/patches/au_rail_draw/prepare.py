#!/usr/bin/env python3
"""Build a minimal dev-only research input from the verified AU dev replay."""
import argparse
import collections
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
SOURCE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev')
OUT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-rail-draw-dev')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--source', type=Path, default=SOURCE)
    ap.add_argument('--out', type=Path, default=OUT)
    args = ap.parse_args()
    manifest = json.loads((args.source / 'pack/manifest.json').read_text())
    dates = set(json.loads((args.source / 'pack/dev_dates.json').read_text()))
    cutoff = manifest['dev_end']
    if not dates or max(dates) != cutoff or manifest['holdout_start'] <= cutoff:
        raise ValueError('inconsistent frozen dev manifest')
    excluded = {v['meeting'] for v in json.loads((ROOT / '.agents/skills/shared_racing/resources/au_corpus_exclusions.json').read_text())['meetings']}
    races = json.loads((args.source / 'job/au_dev_replay_rerun.json').read_text())['races']
    results = []
    coverage = collections.defaultdict(collections.Counter)
    skipped = collections.Counter()
    for race in races:
        date, meeting = race['date'], race['meeting']
        if date not in dates or not '2026-08-05' <= date <= cutoff or meeting in excluded:
            raise ValueError('replay contains non-dev date or excluded meeting')
        rows = race['rows']
        year = date[:4]
        coverage[year]['replay_races'] += 1
        logic_file = args.source / 'pack/corpus/au_dev_racing' / meeting / f"Race_{race['race']}_Logic.json"
        logic = json.loads(logic_file.read_text()) if logic_file.exists() else {}
        mi = logic.get('race_analysis', {}).get('meeting_intelligence', {})
        rail = str(mi.get('rail_position') or '').strip()
        if rail.lower() in ('unknown', 'n/a', '-', 'none', '?'):
            rail = ''
        coverage[year]['logic_rail_races'] += bool(rail)
        # A replay row set smaller than its original field is not a proven
        # final-scratch snapshot. Do not infer the pre-race field from outcomes.
        if len(rows) < 4 or any(x.get('field_n') != len(rows) for x in rows):
            skipped['unverified_final_field'] += 1
            continue
        barriers = [x.get('barrier') for x in rows]
        if any(not isinstance(b, (int, float)) or b <= 0 for b in barriers) or len(set(barriers)) != len(barriers):
            skipped['barrier_missing_or_duplicate'] += 1
            continue
        ranks = {v: i + 1 for i, v in enumerate(sorted(barriers))}
        clean = []
        for row in rows:
            if not isinstance(row.get('pos'), int) or not isinstance(row.get('ability'), (int, float)):
                raise ValueError('invalid outcome or score')
            clean.append({k: row.get(k) for k in ('n', 'pos', 'ability', 'distance', 'style')} | {'barrier': ranks[row['barrier']]})
        venue = meeting[11:].rsplit(' Race ', 1)[0]
        results.append({'date': date, 'meeting': meeting, 'race': race['race'], 'venue': venue,
                        'rail': rail, 'rows': clean})
        coverage[year]['eligible_races'] += 1
    args.out.mkdir(parents=True, exist_ok=True)
    out = args.out / 'dev.json'
    out.write_text(json.dumps({'races': results}, ensure_ascii=False, separators=(',', ':')))
    report = {'source_manifest_sha256': hashlib.sha256((args.source / 'pack/manifest.json').read_bytes()).hexdigest(),
              'dev_end': cutoff, 'frozen_dev_dates': len(dates), 'coverage_by_year': coverage,
              'skipped': skipped, 'bytes': out.stat().st_size, 'sha256': hashlib.sha256(out.read_bytes()).hexdigest(),
              'same_day_result_availability': 'not recorded; disabled'}
    (args.out / 'coverage.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
