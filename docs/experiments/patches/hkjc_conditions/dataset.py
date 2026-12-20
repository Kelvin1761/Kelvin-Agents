"""Pin the local HK development replay and join by date, race and horse.

No identified row leaves the process. The recorded weight is a descriptive
result field. The only past-run inputs are from strictly earlier local dates.
"""
import csv
from collections import Counter, defaultdict
from datetime import datetime
import hashlib
import gzip
import importlib.util
import json
import math
from pathlib import Path
import re
import tarfile

_starts_spec = importlib.util.spec_from_file_location(
    'wc_hk_starts', Path(__file__).resolve().parents[4] /
    '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts/hkjc_racing_engine/starts.py')
starts_api = importlib.util.module_from_spec(_starts_spec)
_starts_spec.loader.exec_module(starts_api)

PAIR = Path(__file__).resolve().parent.parent / 'hkjc_paired_dividends'
_spec = importlib.util.spec_from_file_location('wc_hk_preview_replay', PAIR / 'preview_replay.py')
replay = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(replay)

PINS = {
    "dev_bundle.tar.gz": "53322f33ca95072471fb483ea76f322240f958b1db142564fbcd9ab8685d1e63",
    "pit_rows_dev.csv.gz": "ee9a206119e67bbd25977780e9c5d4b0c1e231ea0a163414ac6430e8a79331f5",
    "horses_dev.jsonl.gz": "fdaeefd02b18e34a36fbff2f845a54b75d6ac6496a5a2385d6b920e5e5a0a8a7",
    "base.jsonl": replay.base.historic.SHA,
}


def pinned(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.name not in PINS or path.stat().st_size > 150_000_000:
        raise ValueError('unexpected input')
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    if digest.hexdigest() != PINS[path.name]:
        raise ValueError('unpinned development file ' + path.name)
    return path


def integer(value, minimum=1):
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not isinstance(value, bool) and math.isfinite(n) and n.is_integer() and n >= minimum:
        return int(n)
    return None


def name(value):
    value = re.sub(r'\s+', '', value or '')
    return None if value in ('', '-', '未知', '不詳', 'N/A') else value


def grade(value):
    match = re.fullmatch(r'Class ([1-5])', value)
    return int(match[1]) if match else None


def course(value):
    match = re.fullmatch(r'草地 - "([ABC](?:\+[23])?)" 賽道', value)
    return match[1] if match else None


def earlier_runs(horses):
    """Keep every local start as a possible interruption, including nonfinishers."""
    histories = {}
    aliases = {}
    with gzip.open(horses, 'rt', encoding='utf8') as src:
        for line in src:
            record = json.loads(line)
            identity = record['horse_id']
            code = identity.split('_')[-1]
            if not re.fullmatch(r'[A-Z]\d{3}', code) or code in aliases:
                raise ValueError('ambiguous local horse code')
            aliases[code] = identity
            last = []
            timeline = []
            for run in record['runs']:
                if not starts_api.is_valid_start(run['pos']):
                    # A withdrawal interrupts no local start; a replacement has its own identity.
                    continue
                if not run['venue_track'].startswith(('沙田', '跑馬地')):
                    continue
                day = datetime.strptime(run['date'], '%d/%m/%Y').date().isoformat()
                if day >= '2024-08-01':
                    raise ValueError('non-development start')
                timeline.append((day, run))
            for day, row in sorted(timeline, key=lambda x: x[0]):
                if (code, day) in histories:
                    raise ValueError('multiple local starts per day')
                g = integer(row['class'])
                item = dict(date=day, grade=g if g and g <= 5 else None,
                            rating=integer(row['rating'], 0), weight=integer(row['actual_wt']),
                            trainer=name(row['trainer']), jockey=name(row['jockey']),
                            finish=integer(row['pos']), draw=integer(row['draw']))
                prev = last[-1] if last and last[-1]['finish'] is not None else None
                prev2 = last[-2] if prev and len(last) > 1 and last[-2]['finish'] is not None else None
                histories[code, day] = (item, prev, prev2)
                last.append(item)
    return histories, aliases


def fixture_inventory(path):
    """Inventory cross-check only. This archive cannot witness a pre-race schedule."""
    days = defaultdict(set)
    with gzip.open(pinned(path), 'rt', encoding='utf-8-sig') as src:
        for row in csv.DictReader(src):
            if row['Date'] >= '2020-09-01':
                days[row['Date']].add(integer(row['RaceNo']))
    if len(days) != 352 or sum(map(len, days.values())) != 3323:
        raise ValueError('incomplete calendar')
    return dict(days)


def start_index(path):
    fields = ('Date', 'RaceNo', 'Venue', 'Track', 'Distance', 'HorseID', 'Rank', 'Trainer', 'Jockey',
              'ActualWt', 'Draw', 'Course', 'RaceClass')
    table = defaultdict(dict)
    with gzip.open(path, 'rt', encoding='utf-8-sig') as src:
        for line in csv.DictReader(src):
            row = {k: line[k] for k in fields}
            day, no, code = row['Date'], integer(row['RaceNo']), row['HorseID']
            if not no or not '2019-09-01' <= day <= '2024-07-31' or code in table[day, no]:
                raise ValueError('invalid date or duplicate start')
            table[day, no][code] = row
    if sum(map(len, table.values())) != 50170:
        raise ValueError('unexpected starts')
    return table


def parse_card(text, day, no):
    blocks = re.split(r'(?m)^馬號: ', text)
    def values(block):
        names = {}
        for s in block.splitlines():
            k, sep, v = s.partition(': ')
            if sep:
                if k in names:
                    raise ValueError('duplicate card key')
                names[k] = v.strip()
        return names
    header = values(blocks[0])
    if header.get('日期') != day or header.get('場次') != f'第{no}場':
        raise ValueError('wrong card')
    records = {}
    for block in blocks[1:]:
        n, _, content = block.partition('\n')
        n = integer(n)
        if n is None or n in records:
            raise ValueError('duplicate runner')
        records[n] = values(content)
    return header, records


def cards_from_bundle(bundle, cards, *, with_text=False):
    wanted = {f"./data/replay_dev/{r['meeting']}/{r['date'][5:]} Race {r['race']} 排位表.md":
              (r['date'], r['race']) for r in cards}
    if len(wanted) != len(cards):
        raise ValueError('duplicate fixtures')
    seen = set()
    with tarfile.open(bundle, 'r|gz', bufsize=1024*256) as tar:
        for member in tar:
            if member.name not in wanted:
                continue
            if not member.isfile() or not 0 < member.size <= 128_000 or member.name in seen:
                raise ValueError('unexpected card member')
            seen.add(member.name)
            key = wanted[member.name]
            with tar.extractfile(member) as f:
                text = f.read().decode('utf8')
                header, records = parse_card(text, *key)
            yield (key, header, records, text) if with_text else (key, header, records)
    if len(wanted) != len(seen):
        raise ValueError('missing archived card')

def join_event(key, header, card, scores, official, starts, histories, aliases, counts):
    day, no = key
    abilities, race = official
    if (set(scores['picks']) != set(card) or set(card) != set(abilities)
            or len(scores['picks']) != len(card) or scores['picks'][:5] != race['picks']):
        raise ValueError('score field')
    runner_codes = [entry.get('烙號') for entry in card.values()]
    if len(runner_codes) != len(set(runner_codes)) or set(runner_codes) != set(starts):
        raise ValueError('different runners')
    runners = []
    roster = {h['n']: h for h in scores['horses']}
    identity = set()
    for rank, n in enumerate(scores['picks'], 1):
        data = card[n]
        code = data['烙號']
        row = starts[code]
        if aliases.get(code) != data.get('HKJC馬匹ID') or (code, day) not in histories:
            raise ValueError('horse identity')
        now, prev, prev2 = histories[code, day]
        distance = integer(row['Distance'])
        venue, track = row['Venue'], row['Track']
        if (venue != header['地點'] or venue != scores['venue'].replace('AWT', '')
                or track != ('AWT' if scores['awt'] else 'Turf')
                or distance != scores['distance'] or header['路程'] != f'{distance}米'):
            raise ValueError('race details')
        if integer(row['Rank']) != race['positions'][n] or now['finish'] != race['positions'][n]:
            raise ValueError('finish conflict')
        if (name(row['Jockey']) != name(data.get('騎師')) or name(roster[n]['jockey_name']) != now['jockey']
                or now['jockey'] != name(row['Jockey']) or now['trainer'] != name(row['Trainer'])
                or now['trainer'] != name(data.get('練馬師'))):
            raise ValueError('participant conflict')
        if integer(row['Draw']) != integer(data.get('檔位')) or now['draw'] != integer(row['Draw']):
            raise ValueError('draw conflict')
        if integer(row['ActualWt']) != now['weight'] or integer(data.get('評分'), 0) != now['rating']:
            raise ValueError('weight/rating conflict')
        g = grade(row['RaceClass'])
        if g != now['grade']:
            counts['undetermined_grade_runners'] += 1
            g = None
        identity.add((venue, track, distance, course(row['Course']), g))
        runners.append(dict(id=code, identity=aliases[code], n=n, rank=rank, draw=now['draw'], p=None,
                            finish=now['finish'], rating=now['rating'], weight=now['weight'],
                            trainer=now['trainer'], jockey=now['jockey'], prev=prev, prev2=prev2))
    if len(identity) != 1:
        raise ValueError('inconsistent race attributes')
    venue, track, distance, rail, g = identity.pop()
    return dict(date=day, race=no, venue=venue, track=track, distance=distance, course=rail,
                grade=g, runners=runners)


def load_inputs(root, *, inspect_card=None):
    root = Path(root)
    data = root / 'work/data'
    source = pinned(root / 'results/base.jsonl')
    cards = [json.loads(r) for r in source.read_bytes().splitlines()]
    raw = {(c['date'], c['race']): c for c in cards}
    bundle = pinned(root / 'dev_bundle.tar.gz')
    histories, aliases = earlier_runs(pinned(data / 'horses_dev.jsonl.gz'))
    starts = start_index(pinned(data / 'pit_rows_dev.csv.gz'))
    days, pack, rejected = replay.load_pinned(source)
    counts = Counter(rejected)
    events = []
    seen = set()
    for key, header, card, raw_text in cards_from_bundle(bundle, cards, with_text=True):
        if key not in pack:
            continue
        seen.add(key)
        try:
            event = join_event(key, header, card, raw[key], pack[key],
                               starts[key], histories, aliases, counts)
        except ValueError as exc:
            counts['excluded_' + str(exc)] += 1
            continue
        if inspect_card is not None:
            inspect_card(event, raw_text)
        events.append(event)
    if seen != set(pack):
        raise ValueError('incomplete card inventory')
    events.sort(key=lambda e: (e['date'], e['race']))
    return days, pack, events, counts


def monthly_probabilities(events, pack):
    fits = {}
    for event in events:
        day = event['date']
        if day < replay.TARGET_START:
            continue
        cutoff = day[:7] + '-01'
        if cutoff not in fits:
            params, _ = replay.monthly_fit(pack, cutoff)
            fits[cutoff] = params
        params = fits[cutoff]
        if not params['fit_until'] < cutoff:
            raise ValueError('calibration time')
        scores, _ = pack[day, event['race']]
        ids = sorted(scores)
        probs = dict(zip(ids, replay.model.win_probs([scores[i] for i in ids], params['beta_win'])))
        for runner in event['runners']:
            runner['p'] = float(probs[runner['n']])
    return len(fits)
