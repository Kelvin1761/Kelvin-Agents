#!/usr/bin/env python3
"""Copy only dated dev results and the chronological D1 replay prefix.

This is an incomplete input pack: it does not include J1 horse-page features.
"""
import hashlib
import gzip
import json
import os
import re
import shutil
from datetime import date
from pathlib import Path

START, END = '2020-09-01', '2024-07-31'
ARCHIVE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
REPLAY = ARCHIVE / 'hkjc-history/analysis/replay_all/v4/dist_D1.jsonl'
HORSES = ARCHIVE / 'hkjc-history/parsed/horses.jsonl.gz'
RESULTS = Path.home() / 'WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/_research_old_season_results'
OUT = ARCHIVE / 'scratch/hkjc-j1-ablate/dev-r3'


def pack_horses(source, destination):
    """Discard non-dev runs immediately after decoding each horse record.

    Profiles and snapshots are deliberately excluded: they are not dated
    historical observations. Keep pre-2020 runs for feature warm-up.
    """
    count = 0
    with gzip.open(source, 'rt', encoding='utf-8') as src, gzip.open(destination, 'wt', encoding='utf-8') as out:
        for line in src:
            record = json.loads(line)
            kept = []
            for run in record.get('runs') or []:
                try:
                    d, m, y = run['date'].split('/')
                    day = date(int(y), int(m), int(d)).isoformat()
                except (KeyError, ValueError, TypeError):
                    continue  # same malformed-date handling as the original loader
                if day <= END:
                    kept.append(dict(run, d=day))
            kept.sort(key=lambda row: row['d'])
            out.write(json.dumps({'horse_id': record['horse_id'], 'runs': kept}, ensure_ascii=False) + '\n')
            count += len(kept)
    return count


def main():
    if not os.path.ismount('/Volumes/Kelvin Hardisk 1'):
        raise RuntimeError('External disk is not mounted')
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / 'results'
    dest.mkdir(exist_ok=True)
    if any(dest.iterdir()):
        raise RuntimeError('Output results directory is not empty; choose a clean destination')
    dates = []
    for path in sorted(RESULTS.glob('????-??-??.json')):
        if START <= path.stem <= END:
            races = json.loads(path.read_bytes())
            if not isinstance(races, dict) or any(
                not isinstance(race, dict) or race.get('racedate') != path.stem
                for race in races.values()
            ):
                raise ValueError(f'Result dates do not match filename: {path.name}')
            shutil.copyfile(path, dest / path.name)
            dates.append(path.stem)
    if not dates:
        raise RuntimeError('No dev result files')
    # Read only the date-bearing prefix of each record; stop before reading
    # the body of the first post-dev record. Refuse out-of-order records.
    count, previous = 0, ''
    with REPLAY.open('rb') as src, (OUT / 'dist_D1.jsonl').open('wb') as out:
        while True:
            prefix = src.read(80)
            if not prefix:
                break
            match = re.search(rb'"date"\s*:\s*"(\d{4}-\d{2}-\d{2})"', prefix)
            if not match or b'\n' in prefix:
                raise ValueError('Unexpected replay prefix; refusing to read further')
            day = match.group(1).decode()
            if day < previous:
                raise ValueError('Replay is not chronological')
            previous = day
            if day > END:
                break
            rest = src.readline()
            if START <= day <= END:
                record = json.loads(prefix + rest)
                if record.get('date') != day:
                    raise ValueError('Replay date mismatch')
                out.write(prefix + rest)
                count += 1
    if not count:
        raise RuntimeError('No dev replay records')
    horse_runs = pack_horses(HORSES, OUT / 'horses.jsonl.gz')
    if not horse_runs:
        raise RuntimeError('No pre-cutoff horse history')
    files = sorted(p for p in OUT.rglob('*') if p.is_file() and p.name != 'manifest.json')
    manifest = {'status': 'incomplete_missing_j1_features', 'start': START, 'end': END,
                'result_files': len(dates), 'replay_records': count, 'horse_runs': horse_runs,
                'files': {str(p.relative_to(OUT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
    (OUT / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(json.dumps({k: v for k, v in manifest.items() if k != 'files'}))


if __name__ == '__main__':
    main()
