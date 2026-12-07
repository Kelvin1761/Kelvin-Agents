#!/usr/bin/env python3
"""Export development races only; historical scores need PIT validation."""
from __future__ import annotations
import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys
import tempfile

import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
AU = ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'
sys.path.insert(0, str(AU))
from au_eval import date_partitions
from au_archive_calibrator import (ARCHIVE_ROOT, HISTORICAL_RESULTS_CSV, FEATURE_SCORE_KEYS,
    MATRIX_KEYS, choose_track_rows, detect_meeting_date, load_historical_results,
    load_scoring_rows, normalize_horse_name, parse_int)
from au_weight_improvement_search import _corpus_meeting_dirs, meeting_track

VOLUME = Path('/Volumes/Kelvin Hardisk 1')
SCRATCH = VOLUME / 'WongChoi-Archive/scratch/t4-gbm'
HK_REPLAY = VOLUME / 'WongChoi-Archive/hkjc-history/analysis/replay_all/v4/cons/base_live_20261122.jsonl'
HK_START, HK_END = '2020-09-01', '2024-07-31'


def au_split(meetings):
    # Inventory only: metadata for Logic-bearing meeting directories, never race contents.
    inventory = [{'date': detect_meeting_date(md), 'path': md} for md in meetings
                 if detect_meeting_date(md) and any(md.glob('Race_*_Logic.json'))]
    for item in inventory:
        date.fromisoformat(item['date'])
    dev, hold = date_partitions(inventory)
    if not dev or not hold or max(inventory[i]['date'] for i in dev) >= min(inventory[i]['date'] for i in hold):
        raise ValueError('Insufficient distinct dates for a whole-date split')
    return [inventory[i] for i in dev], max(inventory[i]['date'] for i in dev)


def au_rows(archive, results_path):
    meetings, end = au_split(_corpus_meeting_dirs(archive))
    # Existing loader gets a development-only temporary CSV; later dates are never parsed as outcomes.
    with results_path.open(encoding='utf-8-sig', newline='') as src, tempfile.TemporaryDirectory() as tmp:
        filtered = Path(tmp) / 'dev.csv'
        with filtered.open('w', encoding='utf-8', newline='') as f:
            header = src.readline()
            if not header.startswith('Date,'):
                raise ValueError('Unexpected results header')
            f.write(header)
            for line in src:
                day = line[:10]
                if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) or line[10:11] != ',':
                    raise ValueError('Invalid results date prefix')
                if day <= end:
                    f.write(line)
        results = load_historical_results(filtered)
    out = []
    for item in meetings:
        md, day = item['path'], item['date']
        for path in sorted(md.glob('Race_*_Auto_Scoring.csv')):
            race = parse_int(path.stem)
            matched = choose_track_rows(results.get((day, race), []), meeting_track(md))
            lookup = {r['horse_slug']: r for r in matched}
            if not race or len(lookup) != len(matched):
                continue
            rows = []
            for s in load_scoring_rows(path):
                r = lookup.get(normalize_horse_name(s['horse_name']))
                if r is None:
                    continue
                row = {'race_key': f'{md.name}|{race}', 'date': day, 'horse_number': s['horse_number'],
                       'finish_pos': r['pos'], 'sp': r['sp'], 'engine_score': s['rank_score']}
                row.update({f'leaf__{k}': s['feature_scores'][k] for k in FEATURE_SCORE_KEYS})
                row.update({f'dim__{k}': s['matrix_scores'].get(k) for k in MATRIX_KEYS})
                rows.append(row)
            if complete(rows, len(matched)):
                out.extend(rows)
    return out, end


def complete(rows, expected):
    return (len(rows) == expected and len(rows) >= 4 and
            len({r['horse_number'] for r in rows}) == len(rows) and
            sum(r['finish_pos'] == 1 for r in rows) == 1 and
            sum(r['finish_pos'] <= 3 for r in rows) >= 3)


def hkjc_rows(path):
    out = []
    # Harness JSONL: inspect the leading metadata before decoding a race's horses.
    prefix = re.compile(r'^\{"arm":\s*"[^"\\]*",\s*"date":\s*"(\d{4}-\d{2}-\d{2})"')
    with path.open(encoding='utf-8') as f:
        for line in f:
            m = prefix.match(line)
            if not m:
                raise ValueError('Unexpected replay JSONL header; cannot safely filter before decoding')
            day = m.group(1)
            if not HK_START <= day <= HK_END:
                continue
            x = json.loads(line)
            horses = x.get('horses') or []
            rows = []
            for h in horses:
                if h.get('pos') is None or h.get('raw') is None or h.get('n') is None:
                    continue
                row = {'race_key': f"{x['meeting']}|{x['race']}", 'date': day,
                       'horse_number': h['n'], 'finish_pos': h['pos'], 'sp': None, 'engine_score': h['raw']}
                row.update({f'leaf__{k}': v for k, v in h.get('f', {}).items()})
                row.update({f'dim__{k}': v for k, v in h.get('m', {}).items()})
                rows.append(row)
            if complete(rows, x.get('field')):
                out.extend(rows)
    return out, HK_END


def write_dataset(rows, end, output, platform):
    if not rows:
        raise ValueError('No complete dev races; no output created')
    df = pd.DataFrame(rows)
    assert (pd.to_datetime(df.date) <= pd.Timestamp(end)).all()
    df['dev_end'] = end
    df['platform'] = platform
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.name.endswith('.csv.gz'):
        df.to_csv(output, index=False, compression='gzip')
    elif output.suffix == '.parquet':
        try:
            import pyarrow  # noqa: F401
        except ImportError:
            output = output.with_suffix('.csv.gz')
            df.to_csv(output, index=False, compression='gzip')
        else:
            df.to_parquet(output, index=False)
    else:
        raise ValueError('Output must end with .parquet or .csv.gz')
    actual = pd.read_csv(output) if output.name.endswith('.csv.gz') else pd.read_parquet(output)
    assert (pd.to_datetime(actual.date) <= pd.Timestamp(end)).all()
    print(f'platform={platform} rows={len(df)} races={df.race_key.nunique()} range={df.date.min()}..{df.date.max()} dev_end={end} output={output}')
    return output


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--platform', choices=['au', 'hkjc'], required=True)
    p.add_argument('--out', type=Path)
    p.add_argument('--archive-root', type=Path, default=ARCHIVE_ROOT)
    p.add_argument('--results', type=Path, default=HISTORICAL_RESULTS_CSV)
    p.add_argument('--hkjc-replay', type=Path, default=HK_REPLAY)
    a = p.parse_args()
    if not VOLUME.is_mount():
        raise SystemExit('External volume not mounted')
    rows, end = au_rows(a.archive_root, a.results) if a.platform == 'au' else hkjc_rows(a.hkjc_replay)
    if a.platform == 'au':
        print('WARNING: Logic-directory date inventory is not yet certified equivalent to evaluator corpus dates.')
    write_dataset(rows, end, a.out or SCRATCH / f'{a.platform}_dev.parquet', a.platform)

if __name__ == '__main__':
    main()
