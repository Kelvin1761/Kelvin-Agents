#!/usr/bin/env python3
"""Build a dev-only pack from date-partitioned results and the old SD replay.

The replay is only a provisional, historical walk-forward approximation of the
current model. Never substitute the later live frozen coefficients here.
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine import run_style  # noqa: E402

START, END = '2020-09-01', '2024-07-31'
ARCHIVE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
DEFAULT_REPLAY = ARCHIVE / 'hkjc-history/analysis/replay_all/v3/ds_SD.jsonl'
DEFAULT_RESULTS = Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/_research_old_season_results')
DEFAULT_OUT = ARCHIVE / 'scratch/hkjc-rail-draw-dev'


def number(value):
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def build(replay, result_dir, out):
    if (out == ARCHIVE or ARCHIVE in out.parents) and not os.path.ismount('/Volumes/Kelvin Hardisk 1'):
        raise RuntimeError('External archive is not mounted; refusing to write locally')
    # The pre-2020 files warm up the only run-style definition; they are never
    # included in the uploaded pack. Skip all later files before opening them.
    results, history = {}, defaultdict(list)
    for path in sorted(result_dir.glob('????-??-??.json')):
        day = path.stem
        if day > END:
            break
        data = json.loads(path.read_text())
        updates = []  # one commit per day: never see other races on the same day
        for key, race in data.items():
            rows = race.get('results') or []
            if not isinstance(rows, list):
                continue
            finishers = sum(number(r.get('pos')) is not None for r in rows)
            course = str(race.get('course') or '')
            m = re.search(r'["“]([ABC](?:\+[23])?)["”]', course)
            rail = m.group(1) if m else 'unknown'
            if '全天候' in course:
                rail = 'AWT'
            info = {}
            for r in rows:
                code_match = re.search(r'\(([A-Z]\d{3})\)', r.get('horse_name') or '')
                code = code_match.group(1) if code_match else None
                past = {'horses': {code: history[code]}} if code else None
                fraction = run_style.habitual_fraction(code, day, past) if code else None
                label = run_style.classify(fraction)
                info[str(r.get('horse_no'))] = {'draw': number(r.get('draw')), 'style': run_style.CODE.get(label, 'U'),
                                                'result_status': str(r.get('pos') or '')}
                running = str(r.get('running_positions') or '').split()
                frac = run_style.fraction(running[0] if running else None, finishers)
                if code and number(r.get('pos')) is not None and frac is not None:
                    updates.append((code, [day, frac]))
            race_no = number(race.get('race_no')) or number(key)
            if START <= day <= END and race_no:
                results[(day, race_no)] = (rail, info)
        for code, item in updates:
            history[code].append(item)

    out.mkdir(parents=True, exist_ok=True)
    output = out / 'dev.csv'
    cols = ['date', 'race', 'venue', 'surface', 'rail', 'distance', 'horse_no', 'draw', 'field', 'style', 'raw', 'rank', 'pos', 'result_status']
    counts = defaultdict(int)
    last = ''
    with output.open('w', newline='', encoding='utf-8') as f, replay.open(encoding='utf-8') as source:
        writer = csv.DictWriter(f, fieldnames=cols)
        writer.writeheader()
        for line in source:
            # Inspect only the date prefix before decoding any potentially later record.
            match = re.search(r'"date"\s*:\s*"(\d{4}-\d{2}-\d{2})"', line[:500])
            if not match:
                raise ValueError('replay record lacks an early date')
            day = match.group(1)
            if day < last:
                raise ValueError('replay not chronological')
            last = day
            if day > END:
                break
            if day < START:
                continue
            race = json.loads(line)
            if 'horses' not in race:
                continue
            rail, info = results.get((day, int(race['race'])), ('unknown', {}))
            picks = {str(n): i + 1 for i, n in enumerate(race['picks'])}
            counts['races'] += 1
            for h in race['horses']:
                item = info.get(str(h['n']), {})
                row = dict(date=day, race=race['race'], venue=race['venue'], surface='AWT' if race['awt'] else 'turf', rail=rail,
                           distance=race['distance'], horse_no=h['n'], draw=item.get('draw'), field=race['field'], style=item.get('style', 'U'),
                           raw=h['raw'], rank=picks.get(str(h['n'])), pos=h.get('pos'), result_status=item.get('result_status', ''))
                writer.writerow(row)
                counts['runners'] += 1
                counts['known_rail'] += rail not in ('unknown', 'AWT')
                counts['turf'] += not race['awt']
                counts['known_turf_rail'] += not race['awt'] and rail not in ('unknown', 'AWT')
                counts['known_draw'] += item.get('draw') is not None
                counts['known_style'] += item.get('style', 'U') != 'U'
                counts['missing_result_join'] += str(h['n']) not in info
    counts['bytes'] = output.stat().st_size
    counts['min_date'], counts['max_date'] = START, END
    print(json.dumps(dict(counts), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--replay', type=Path, default=DEFAULT_REPLAY)
    p.add_argument('--results', type=Path, default=DEFAULT_RESULTS)
    p.add_argument('--out', type=Path, default=DEFAULT_OUT)
    args = p.parse_args()
    build(args.replay, args.results, args.out)
