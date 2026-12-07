#!/usr/bin/env python3
"""Export development races only; historical scores need PIT validation."""
from __future__ import annotations
import argparse
from datetime import date
import json
from pathlib import Path
import re
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
AU = ROOT / '.agents/skills/au_racing/au_wong_choi_auto/scripts'
sys.path.insert(0, str(AU))
from au_eval import date_partitions, load_races, default_scorer

VOLUME = Path('/Volumes/Kelvin Hardisk 1')
SCRATCH = VOLUME / 'WongChoi-Archive/scratch/t4-gbm'
HK_REPLAY = VOLUME / 'WongChoi-Archive/hkjc-history/analysis/replay_all/v4/cons/base_live_20261122.jsonl'
HK_START, HK_END = '2020-09-01', '2024-07-31'


def au_rows(corpus):
    """Use the evaluator's full date population, exporting development rows only."""
    races = load_races(corpus)
    if any(not r.get('date') for r in races):
        raise ValueError('All evaluator races must have dates; refusing index fallback')
    for race in races:
        date.fromisoformat(race['date'])
    dev, hold = date_partitions(races)
    if not dev or not hold:
        raise ValueError('Empty development or holdout partition')
    dev_dates = [races[i]['date'] for i in dev]
    hold_dates = [races[i]['date'] for i in hold]
    end = max(dev_dates)
    if end >= min(hold_dates):
        raise ValueError('Development and holdout dates overlap')
    print(f'evaluator_dev_races={len(dev)} dev_range={min(dev_dates)}..{end} '
          f'holdout_races={len(hold)} holdout_range={min(hold_dates)}..{max(hold_dates)}')
    out = []
    for i in dev:
        race = races[i]
        for h in race['rows']:
            row = {'race_key': f"{race['date']}|{race['meeting']}|{race['race']}",
                   'date': race['date'], 'horse_number': h['n'], 'finish_pos': h['pos'],
                   'sp': h.get('sp'), 'bsp': h.get('bsp'), 'engine_score': default_scorer(h)}
            row.update({f'leaf__{k}': v for k, v in h['features'].items()})
            out.append(row)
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
    p.add_argument('--au-data', type=Path, help='existing evaluator leaves JSON corpus')
    p.add_argument('--hkjc-replay', type=Path, default=HK_REPLAY)
    a = p.parse_args()
    if a.platform == 'au' and not a.au_data:
        raise SystemExit('AU requires --au-data pointing to an existing evaluator leaves JSON corpus')
    if a.out is None and not VOLUME.is_mount():
        raise SystemExit('External volume not mounted; specify a writable --out')
    rows, end = au_rows(a.au_data) if a.platform == 'au' else hkjc_rows(a.hkjc_replay)
    write_dataset(rows, end, a.out or SCRATCH / f'{a.platform}_dev.parquet', a.platform)

if __name__ == '__main__':
    main()
