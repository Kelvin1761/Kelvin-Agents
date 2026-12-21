#!/usr/bin/env python3
"""Dev-only descriptive surface-history coverage; no scoring or candidate evaluation."""
import argparse
import collections
import datetime as dt
import gzip
import json
import re
import sqlite3
from pathlib import Path

START, END = '2020-09-01', '2024-07-31'


def surface(text):
    text = str(text or '').upper()
    if any(x in text for x in ('全天候', '泥地', 'AWT', 'ALL WEATHER')):
        return 'awt'
    if any(x in text for x in ('草地', 'TURF')):
        return 'turf'
    return None


def history(runs, today, current):
    prior = []
    for r in runs:
        try:
            date = dt.datetime.strptime(r.get('date', ''), '%d/%m/%Y').date().isoformat()
        except (ValueError, TypeError):
            continue
        if date >= today:
            continue
        prior.append((date, surface(r.get('venue_track'))))
    prior.sort(reverse=True, key=lambda x: x[0])
    recent = prior[:6]
    if not recent or any(s is None for _, s in recent):
        return 'unknown'
    same = sum(s == current for _, s in recent)
    if same == len(recent):
        return 'same'
    if (len(recent) - same) * 3 >= 2 * len(recent):
        return 'turf_from_awt' if current == 'turf' else 'awt_from_turf'
    return 'mixed'


def card_ids(path):
    ids, current = {}, None
    for line in path.open(encoding='utf-8'):
        match = re.match(r'^馬號\s*:\s*(\d+)\s*$', line)
        if match:
            current = int(match.group(1))
        match = re.match(r'^HKJC馬匹ID\s*:\s*(\S+)', line)
        if match and current is not None:
            ids[current] = match.group(1)
    return ids


def run(root, dbfile):
    counts = collections.Counter()
    races = collections.defaultdict(set)
    with sqlite3.connect(dbfile) as db:
        db.execute('CREATE TABLE horses (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
        with gzip.open(root / 'work/data/horses_dev.jsonl.gz', 'rt', encoding='utf-8') as src:
            for line in src:
                h = json.loads(line)
                db.execute('INSERT INTO horses VALUES (?, ?)', (h['horse_id'], json.dumps(h.get('runs', []), ensure_ascii=False)))
        db.commit()
        with (root / 'results/base.jsonl').open(encoding='utf-8') as src:
            for line in src:
                race = json.loads(line)
                date = race['date']
                if not START <= date <= END:
                    raise ValueError('base contains date outside dev: ' + date)
                season = str(int(date[:4]) if date[5:] >= '09-01' else int(date[:4]) - 1)
                cards = list((root / 'work/data/replay_dev' / race['meeting']).glob(f"* Race {race['race']} 排位表.md"))
                if len(cards) != 1:
                    counts[(season, 'missing_card', 'race')] += 1
                    continue
                ids = card_ids(cards[0])
                today = 'awt' if race['awt'] else 'turf'
                for h in race['horses']:
                    counts[(season, 'all', 'runners')] += 1
                    row = db.execute('SELECT payload FROM horses WHERE id=?', (ids.get(h['n']),)).fetchone()
                    group = history(json.loads(row[0]), date, today) if row else 'missing_horse'
                    counts[(season, group, 'runners')] += 1
                    if h['n'] in race['picks'][:3]:
                        counts[(season, group, 'top3_runners')] += 1
                        races[(season, group)].add((date, race['meeting'], race['race']))
        for (season, group), value in races.items():
            counts[(season, group, 'top3_races')] = len(value)
    return {'window': [START, END], 'counts': [{'season': a, 'group': b, 'metric': c, 'n': n} for (a,b,c),n in sorted(counts.items())]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('root', type=Path)
    p.add_argument('--sqlite', required=True, type=Path, help='new temporary sqlite path')
    args = p.parse_args()
    if args.sqlite.exists():
        p.error('sqlite path already exists')
    print(json.dumps(run(args.root, args.sqlite), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
