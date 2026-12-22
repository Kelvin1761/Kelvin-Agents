"""EXP-20261222-33 pre-race features and coverage; never reads today's results.

Usage: python features.py BASE DATA OUTPUT DEV_RESULTS_DB. BASE is used only for race/horse keys.
Historical data must predate the race; missing inputs remain null.
"""
import datetime as dt
import gzip
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine import gear, overlays
from hkjc_racing_engine.jockey_history import clean_jockey_name
from hkjc_racing_engine.surface_move import surface_of

NAMES = ('top_jockey', 'return_win_jockey', 'gear_first', 'gear_removed',
         'class_drop', 'rating_win', 'win_surface_distance', 'distance_down',
         'distance_up', 'second_up', 'third_up', 'quick14', 'layoff60')


def number(value):
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def parse_card(path):
    info, horses, current = {}, {}, None
    for line in path.read_text(encoding='utf-8').splitlines():
        m = re.match(r'^([^:：]+)[:：]\s*(.*?)\s*$', line)
        if not m:
            continue
        k, v = m.groups()
        if k == '馬號' and v.isdigit():
            current = horses.setdefault(int(v), {})
        elif current is None:
            info[k] = v
        else:
            current[k] = v
    return info, horses


def load_runs(path):
    runs = {}
    with gzip.open(path, 'rt', encoding='utf-8') as f:
        for line in f:
            h = json.loads(line)
            rows = []
            for r in h.get('runs') or []:
                try:
                    day = dt.datetime.strptime(r['date'], '%d/%m/%Y').date().isoformat()
                except (KeyError, ValueError, TypeError):
                    continue
                rows.append(dict(r, iso=day))
            runs[h['horse_id']] = sorted(rows, key=lambda x: x['iso'], reverse=True)
    return runs


def features(day, info, horse, history, top):
    past = sorted((r for r in history if r['iso'] < day), key=lambda r: r['iso'], reverse=True)
    last = past[0] if past else None
    wins = [r for r in past if str(r.get('pos') or '').strip().lstrip('0') == '1']
    jockey = clean_jockey_name(horse.get('騎師') or '')
    previous = clean_jockey_name(last.get('jockey') or '') if last else ''
    trainer = horse.get('練馬師') or None
    flag = dict.fromkeys(NAMES)
    if last and jockey and previous and top is not None:
        flag['top_jockey'] = int(jockey in top and previous not in top)
    if last and jockey and previous:
        flag['return_win_jockey'] = int(jockey != previous and any(clean_jockey_name(r.get('jockey') or '') == jockey for r in wins))
    if '配備' in horse and horse['配備']:
        codes = horse['配備'].split('/')
        flag['gear_first'] = int(bool(gear.first(codes)))
        flag['gear_removed'] = int(bool(gear.removed(codes)))
    classes = {'第一班':1, '第二班':2, '第三班':3, '第四班':4, '第五班':5}
    today_class = classes.get(info.get('班次'))
    old_class = number(last.get('class')) if last else None
    if today_class is not None and old_class is not None:
        flag['class_drop'] = int(today_class > old_class)
    rating = number(horse.get('評分'))
    win_rating = number(wins[0].get('rating')) if wins else None
    if rating is not None and win_rating is not None:
        flag['rating_win'] = int(rating <= win_rating)
    today_surface = surface_of((info.get('地點') or '') + (info.get('場地') or ''))
    dist_match = re.search(r'\d+', info.get('路程') or '')
    dist = int(dist_match.group()) if dist_match else None
    if today_surface and dist and wins:
        usable = [r for r in wins if surface_of(r.get('venue_track')) and number(r.get('distance'))]
        if usable:
            flag['win_surface_distance'] = int(any(surface_of(r.get('venue_track')) == today_surface and number(r.get('distance')) == dist for r in usable))
    if last:
        last_dist = number(last.get('distance'))
        if dist and last_dist:
            flag['distance_down'] = int(last_dist - dist >= 200)
            flag['distance_up'] = int(dist - last_dist >= 200)
        gap = (dt.date.fromisoformat(day) - dt.date.fromisoformat(last['iso'])).days
        flag['quick14'], flag['layoff60'] = int(gap <= 14), int(gap >= 60)
        # Historical definition in hkjc_patterns/features.py: a spell is >=90 days.
        # Without an observed break the preparation number is unknown.
        if gap >= 90:
            flag['second_up'] = flag['third_up'] = 0
        else:
            prep = 1
            for newer, older in zip(past, past[1:]):
                if (dt.date.fromisoformat(newer['iso']) - dt.date.fromisoformat(older['iso'])).days >= 90:
                    flag['second_up'], flag['third_up'] = int(prep == 1), int(prep == 2)
                    break
                prep += 1
    return trainer, flag


def main(base, data, out, results_db):
    data, out = Path(data), Path(out)
    days = overlays._jockey_wins_by_day(results_db)
    if not days or max(days).isoformat() > '2024-07-31':
        raise ValueError('results db missing or outside dev')
    runs = load_runs(data / 'horses_dev.jsonl.gz')
    rows = [json.loads(line) for line in open(base, encoding='utf-8')]
    counts = Counter()
    with out.open('w', encoding='utf-8') as f:
        for race in rows:
            if 'horses' not in race:
                continue
            day = race['date']
            if not '2020-09-01' <= day <= '2024-07-31':
                raise ValueError('outside dev')
            cards = list((data / 'replay_dev' / race['meeting']).glob(f"* Race {race['race']} 排位表.md"))
            if len(cards) != 1:
                raise ValueError(f'card count {race["meeting"]} {race["race"]}: {len(cards)}')
            info, horses = parse_card(cards[0])
            # Dev-only results copy (2019-09 → 2024-07); the live DB contains holdout and is never read.
            ranked = overlays.top_jockeys_as_of(dt.date.fromisoformat(day), results_db)
            top = ranked[0] if ranked else None
            for h in race['horses']:
                card = horses.get(h['n'], {})
                hid = card.get('HKJC馬匹ID')
                tr, flags = features(day, info, card, runs.get(hid, []), top)
                counts['runners'] += 1
                counts['card'] += bool(card); counts['id'] += bool(hid); counts['matched_history_file'] += hid in runs
                counts['past'] += any(r['iso'] < day for r in runs.get(hid, []))
                counts['trainer'] += bool(tr)
                for name, value in flags.items():
                    counts[name + ':known'] += value is not None
                    counts[name + ':yes'] += value == 1
                f.write(json.dumps({'date': day, 'meeting': race['meeting'], 'race': race['race'], 'n': h['n'], 'trainer': tr, 'flags': flags}, ensure_ascii=False) + '\n')
    print(json.dumps(dict(counts), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main(*sys.argv[1:])
