"""Build research-only racing packs from replay sources under a sealed dev split.

PIT provenance and completeness remain unverified. Never issues decisions.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

import learning_split
import dev_inventory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

HKJC_SOURCE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/analysis/replay_all/v3/ds_SD.jsonl')
HKJC_RESULTS = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/raw/results')
AU_SOURCE = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-colab-dev')


def hkjc_barriers(day, race_number, results_root=HKJC_RESULTS):
    import gzip
    import io
    import pandas as pd
    path = Path(results_root) / f'{day}_{race_number}.html.gz'
    if not path.is_file():
        return {}
    with gzip.open(path, 'rt', encoding='utf-8') as fh:
        tables = pd.read_html(io.StringIO(fh.read()))
    matches = [t for t in tables if {'馬號', '名次', '檔位'} <= set(t.columns)]
    if len(matches) != 1:
        return {}
    result = {}
    for _, row in matches[0].iterrows():
        try:
            number, pos, barrier = int(row['馬號']), int(row['名次']), int(row['檔位'])
        except (ValueError, TypeError):
            continue
        if number in result or barrier < 1:
            raise ValueError('invalid or duplicate HKJC barrier')
        result[number] = (pos, barrier)
    return result


def au_formguide_fields(source, race):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'au_racing/au_wong_choi_auto/scripts'))
    from au_racing_engine.data_prep import _parse_formguide_entries
    folder = Path(source) / 'pack/corpus/au_dev_racing' / race['meeting']
    path = folder / (race['date'][5:] + ' Race ' + str(race['race']) + ' Formguide.md')
    if not path.is_file():
        return {}
    text = path.read_text(encoding='utf-8')
    heads = list(re.finditer(r'^\[(\d+)\]\s+(.+?) \((\d+)\)\s*$', text, re.M))
    result = {}
    for i, head in enumerate(heads):
        section = text[head.start(): heads[i + 1].start() if i + 1 < len(heads) else len(text)]
        entries = [e for e in _parse_formguide_entries(section, head.group(2).strip())
                   if e.get('date') and e['date'] < race['date'] and not e['is_trial'] and not re.search(r'trial|jump[ -]?out|-bt|試閘', str(e.get('race_class') or '') + ' ' + str(e.get('kind') or ''), re.I)]
        runs = sorted(entries, key=lambda entry: entry['date'], reverse=True)
        if runs:
            result[int(head.group(1))] = runs
    return result


def _top_date(line):
    # Stop at the top-level date without decoding any later (possibly holdout) data.
    decoder = json.JSONDecoder()
    i = 1
    while True:
        while i < len(line) and line[i] in ' \t,\r\n':
            i += 1
        key, i = decoder.raw_decode(line, i)
        if not isinstance(key, str):
            raise ValueError('invalid replay key')
        while i < len(line) and line[i] in ' \t:':
            i += 1
        if key == 'date':
            value, _ = decoder.raw_decode(line, i)
            if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
                raise ValueError('invalid top-level date')
            return value
        if i >= len(line):
            raise ValueError('missing replay value')
        if line[i] in '[{':
            stack = []
            quoted = escaped = False
            for j in range(i, len(line)):
                char = line[j]
                if quoted:
                    if escaped:
                        escaped = False
                    elif char == '\\':
                        escaped = True
                    elif char == '"':
                        quoted = False
                elif char == '"':
                    quoted = True
                elif char in '[{':
                    stack.append(char)
                elif char in ']}':
                    if not stack or (stack.pop(), char) not in (('[', ']'), ('{', '}')):
                        raise ValueError('invalid replay structure')
                    if not stack:
                        i = j + 1
                        break
            else:
                raise ValueError('invalid replay structure')
        else:
            _, i = decoder.raw_decode(line, i)


def _nested_date_mismatch(value, day):
    if isinstance(value, dict):
        return any((k == 'date' and v != day) or _nested_date_mismatch(v, day)
                   for k, v in value.items())
    if isinstance(value, list):
        return any(_nested_date_mismatch(v, day) for v in value)
    return False


def hkjc_records(path, days, counts=None):
    last = ''
    for line in Path(path).open(encoding='utf-8'):
        day = _top_date(line)
        if day < last:
            raise ValueError('replay is not chronological')
        last = day
        if day > max(days):
            break
        if day not in days:
            continue
        race = json.loads(line)
        if race.get('date') != day or _nested_date_mismatch({k: v for k, v in race.items() if k != 'date'}, day):
            if counts is not None:
                counts['nested_date_mismatch'] += 1
            continue
        if not isinstance(race.get('horses'), list):
            raise ValueError('missing horses')
        barriers = hkjc_barriers(day, race['race'])
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'hkjc_racing/hkjc_wong_choi_auto/scripts'))
        from hkjc_racing_engine.rail_draw_context import _draw_group
        for horse in race['horses']:
            match = barriers.get(horse['n'])
            if match and match[0] == horse.get('pos'):
                horse['barrier'] = match[1]
                horse['_draw_group'] = _draw_group(match[1])
        yield {'date': day, 'meeting': race['meeting'], 'race': race['race'],
               'venue': race['venue'], 'distance': race['distance'], 'awt': race['awt'],
               'picks': race['picks'], 'rows': [
                   {'n': h['n'], 'pos': h.get('pos'), 'raw': h.get('raw'), 'features': h.get('f', {}), 'barrier': h.get('barrier'), '_draw_group': h.get('_draw_group')}
                   for h in race['horses']]}


def au_records(source, days, counts=None):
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
        if _nested_date_mismatch({k: v for k, v in race.items() if k != 'date'}, race['date']):
            if counts is not None:
                counts['nested_date_mismatch'] += 1
            continue
        runs = au_formguide_fields(source, race)
        from au_racing_engine.stability import trip_change_from_runs, distance_m
        for row in race['rows']:
            previous = runs.get(row['n'], [])
            if previous and distance_m(row.get('distance')):
                _, row['trip_change_from_runs'], _ = trip_change_from_runs(previous, distance_m(row['distance']))
        yield {'date': race['date'], 'meeting': race['meeting'], 'race': race['race'],
               'rows': [{k: row.get(k) for k in ('n', 'pos', 'ability', 'features',
                         'prep_stage', 'days_since_last', 'barrier', 'distance', 'going', 'style', 'trip_change_from_runs')}
                        for row in race['rows']]}


def build(root, domain, source):
    if domain == 'au':
        source = Path(source)
        manifest = json.loads((source / 'pack/manifest.json').read_text())
        dates = json.loads((source / 'pack/dev_dates.json').read_text())
        days = set(dev_inventory.au_dates(dates, as_of=dev_inventory.AU_REPLAY_END))
        if set(dates) != days or manifest.get('dev_end') != dev_inventory.AU_REPLAY_END.isoformat():
            raise ValueError('AU replay index outside approved dev boundary')
        split = {'manifest_sha256': None}
    else:
        split = learning_split.read_split(root, domain)
        days = set(split['keys'])
        if any(not '2020-09-01' <= day <= '2024-07-31' for day in days):
            raise ValueError('HKJC split outside approved dev boundary')
    if not days:
        raise ValueError('empty dev split')
    counts = {'nested_date_mismatch': 0}
    records = list(hkjc_records(source, days, counts) if domain == 'hkjc' else au_records(source, days, counts))
    ids = [(r['date'], r['meeting'], str(r['race'])) for r in records]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError('empty or duplicate replay race')
    present = {r['date'] for r in records}
    return {'schema': 'learning-v2-replay-dev-research/v1', 'domain': domain,
            'split_manifest_sha256': split['manifest_sha256'], 'source': str(source),
            'frozen_dates': len(days), 'present_dates': len(present),
            'missing_dates': sorted(days - present), 'race_count': len(records), 'excluded': counts,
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
