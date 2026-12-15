"""Build research-only racing packs from replay sources under a sealed dev split.

PIT provenance and completeness remain unverified. Never issues decisions.
"""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path

import learning_split

HKJC_SOURCE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/analysis/replay_all/v3/ds_SD.jsonl')
AU_SOURCE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev')


def hkjc_records(path, days):
    last = ''
    for line in Path(path).open(encoding='utf-8'):
        match = re.search(r'"date"\s*:\s*"(\d{4}-\d{2}-\d{2})"', line[:500])
        if not match:
            raise ValueError('replay record lacks an early date')
        day = match.group(1)
        if day < last:
            raise ValueError('replay is not chronological')
        last = day
        if day > max(days):
            break
        if day not in days:
            continue
        race = json.loads(line)
        if not isinstance(race.get('horses'), list):
            raise ValueError('missing horses')
        yield {'date': day, 'meeting': race['meeting'], 'race': race['race'],
               'venue': race['venue'], 'distance': race['distance'], 'awt': race['awt'],
               'picks': race['picks'], 'rows': [
                   {'n': h['n'], 'pos': h.get('pos'), 'raw': h.get('raw'), 'features': h.get('f', {})}
                   for h in race['horses']]}


def au_records(source, days):
    source = Path(source)
    manifest = json.loads((source / 'pack/manifest.json').read_text())
    dates = json.loads((source / 'pack/dev_dates.json').read_text())
    if (not isinstance(dates, list) or len(dates) != len(set(dates)) or set(dates) != days
            or manifest.get('dev_dates_count') != len(dates) or manifest.get('dev_end') != max(days)):
        raise ValueError('AU replay source dates do not exactly match frozen dev split; replay not opened')
    races = json.loads((source / 'job/au_dev_replay_rerun.json').read_text())['races']
    for race in races:
        if race.get('date') not in days:
            raise ValueError('AU replay contains date outside frozen dev split')
        yield {'date': race['date'], 'meeting': race['meeting'], 'race': race['race'],
               'rows': [{k: row.get(k) for k in ('n', 'pos', 'ability', 'features',
                         'prep_stage', 'days_since_last', 'barrier', 'distance', 'going', 'style')}
                        for row in race['rows']]}


def build(root, domain, source):
    split = learning_split.read_split(root, domain)
    days = set(split['keys'])
    if not days:
        raise ValueError('empty dev split')
    records = list(hkjc_records(source, days) if domain == 'hkjc' else au_records(source, days))
    ids = [(r['date'], r['meeting'], str(r['race'])) for r in records]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError('empty or duplicate replay race')
    present = {r['date'] for r in records}
    return {'schema': 'learning-v2-replay-dev-research/v1', 'domain': domain,
            'split_manifest_sha256': split['manifest_sha256'], 'source': str(source),
            'frozen_dates': len(days), 'present_dates': len(present),
            'missing_dates': sorted(days - present), 'race_count': len(records),
            'limitations': ['race completeness and historical as-of provenance unverified',
                            'replay research only; no LORD decision or model approval'],
            'records': records}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--control-root', type=Path, required=True)
    p.add_argument('--domain', choices=('au', 'hkjc'), required=True)
    p.add_argument('--source', type=Path)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    if str(a.out).startswith('/Volumes/Kelvin Hardisk 1/') and not os.path.ismount('/Volumes/Kelvin Hardisk 1'):
        raise OSError('external volume not mounted')
    pack = build(a.control_root, a.domain, a.source or (HKJC_SOURCE if a.domain == 'hkjc' else AU_SOURCE))
    raw = (json.dumps(pack, ensure_ascii=False, separators=(',', ':')) + '\n').encode()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with a.out.open('xb') as out:
        out.write(raw)
    print(json.dumps({k: v for k, v in pack.items() if k != 'records'} | {'sha256': hashlib.sha256(raw).hexdigest()}, ensure_ascii=False))


if __name__ == '__main__':
    main()
