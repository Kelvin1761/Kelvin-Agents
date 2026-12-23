#!/usr/bin/env python3
"""AU 延遲走位覆盤：只描述歷史資料，永不修改模型。"""
import argparse
import hashlib
import json
import random
import re
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / '.agents/skills/au_racing/au_wong_choi_auto/scripts'))
from au_racing_engine.data_prep import _parse_formguide_entries
from review_investigator import _extract_racing_cases, _pair_sides
import post_review
from review_ai import review_file
from wongchoi_paths import AU_RACING

HEADER = re.compile(r'^\[\d+\]\s+(.+?)\s+\([^()]*\)\s*$')
ROW = re.compile(r'^(.*?)\s+R(\d+)\s+(\d{4}-\d{2}-\d{2})\s+')
MEETING = re.compile(r'^(\d{4}-\d{2}-\d{2})\s+(.+?)\s+Race\s+\d+-\d+')


LAG_DAYS = 21      # 三星期後大約六至八成個案補到起碼一匹（2026-12-24 量）
MIN_CI_DAYS = 5    # 少過五個有效賽日就唔出信賴區間
WARNING = '只係描述：揀咗輸馬嚟睇，亦只包括三星期內再出賽嘅馬，唔可以用嚟調參'


def norm(value):
    return ' '.join(str(value).casefold().split())


GENERIC_VENUE_WORDS = {'park', 'parks', 'farm', 'gardens', 'racecourse', 'valley', 'synthetic', 'course', 'road'}


def same_venue(a, b):
    """賽果同 Formguide 場地寫法會唔同（Sandown／Sandown Hillside、Cranbourne／Southside Cranbourne）：有共同地名字先當可能同場。"""
    words = lambda v: {w for w in re.findall(r'[a-z]+', norm(v)) if w not in GENERIC_VENUE_WORDS}
    return norm(a) == norm(b) or bool(words(a) & words(b))


def _trip(line, horse, venue, race, entry):
    finish_match = re.search(r'\bfinish:\d+\s*/\s*(\d+)', line, re.I)
    n = entry['starters'] if entry['starters'] is not None else int(finish_match[1]) if finish_match else None
    p8, p4, finish = entry['pos_800'], entry['pos_400'], entry['finish_pos']
    p8 = p8 if n and p8 is not None and 1 <= p8 <= n else None
    p4 = p4 if n and p4 is not None and 1 <= p4 <= n else None
    l6 = re.search(r'\bL600 Delta:\s*([-+]?\d+(?:\.\d+)?)', line)
    return {'horse': horse, 'venue': venue, 'race': race, 'field_size': n,
            'position_800m': p8, 'position_400m': p4,
            'fraction_800m': p8 / n if p8 and n else None,
            'fraction_400m': p4 / n if p4 and n else None,
            'finish': finish, 'places_gained_400m': p4 - finish if p4 and finish else None,
            'margin_lengths': entry['margin'],
            'race_context_l600_delta': float(l6[1]) if l6 and 'sportsbet_race_context' in line else None}


def scan(root, day):
    """只讀之後 LAG_DAYS 日內嘅場次（幾時重跑都一樣）。回傳 {(場次編號, 馬名): [每個場地一筆]}；
    同一場有兩份唔同數值就整筆缺資料。"""
    found = defaultdict(list)
    until = (date.fromisoformat(day) + timedelta(days=LAG_DAYS)).isoformat()
    for base in (root, root / 'Archive'):
        if not base.is_dir():
            continue
        for folder in sorted(base.iterdir()):
            match = MEETING.match(folder.name)
            if not folder.is_dir() or not match or not day < match[1] <= until:
                continue
            for path in sorted(folder.glob('*Formguide.md')):
                horse = None
                for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
                    line = line.strip()
                    h = HEADER.match(line)
                    if h:
                        horse = h[1].strip()
                        continue
                    m = ROW.match(line)
                    if not (horse and m and m[3] == day):
                        continue
                    entries = _parse_formguide_entries(line, horse)
                    if not entries or entries[0]['is_trial']:
                        continue
                    trip = _trip(line, norm(horse), norm(m[1]), int(m[2]), entries[0])
                    found[(trip['race'], trip['horse'])].append(
                        dict(trip, source_file=str(path), source_date=match[1],
                             source_line_sha256=hashlib.sha256(line.encode()).hexdigest()))
    values = lambda t: tuple(v for k, v in t.items() if k != 'venue' and not k.startswith('source_'))
    out = {}
    for key, rows in found.items():
        groups = []
        for row in sorted(rows, key=lambda t: (t['source_date'], t['source_file'])):
            group = next((g for g in groups if any(same_venue(row['venue'], t['venue']) for t in g)), None)
            group.append(row) if group else groups.append([row])
        out[key] = [g[0] for g in groups if len({values(t) for t in g}) == 1]
    return out


def daily(day, root, review_dir, output_dir):
    path = review_file(review_dir, f'{day}.json')          # 覆盤檔 14 日後會歸檔
    if not path.is_file():
        return {'status': 'skipped', 'date': day}
    review = json.loads(path.read_text(encoding='utf-8'))
    rows = scan(root, day)
    cases = []
    for kind, case in _extract_racing_cases(review):
        meeting = MEETING.match(str(case.get('meeting', '')))
        sides = _pair_sides(case)
        def get(side):
            trips = rows.get((int(case['race']), norm(side.get('name', ''))), []) if meeting and case.get('race') else []
            same = [t for t in trips if same_venue(t['venue'], meeting[2])
                    and t['finish'] is not None and t['finish'] == side.get('pos')]     # 名次對唔上＝唔當同一場
            return {'name': side.get('name'), 'trip': same[0] if len(same) == 1 else None}
        cases.append({'kind': kind, 'meeting': case.get('meeting'), 'race': case.get('race'),
                      'model_higher': get(sides[0]), 'actual_ahead': get(sides[1])})
    trips = [c[s]['trip'] for c in cases for s in ('model_higher', 'actual_ahead')]
    coverage = {'case_sides': len(trips), 'matched': sum(t is not None for t in trips),
                'position_800m': sum(t is not None and t['position_800m'] is not None for t in trips),
                'position_400m': sum(t is not None and t['position_400m'] is not None for t in trips)}
    result = {'status': 'ok', 'date': day, 'coverage': coverage, 'cases': cases,
              'all_horses': [t for k in sorted(rows) for t in rows[k]]}
    post_review._atomic(output_dir / f'{day}.json', json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + '\n')
    return result


def week(output_dir, end):
    days = []
    for i in range(28):
        p = output_dir / f'{(end - timedelta(days=i)).isoformat()}.json'
        if p.exists():
            days.append(json.loads(p.read_text(encoding='utf-8')))
    def values(day, group):
        if group == 'all_horses':
            return day.get('all_horses', [])
        trips = [c[group]['trip'] for c in day.get('cases', []) if c[group].get('trip')]
        return list({(t['venue'], t['race'], t['horse']): t for t in trips}.values())       # 同一匹喺幾個配對只計一次
    def stats(groups):
        rows = [r for group in groups for r in group]
        pos = [r['fraction_800m'] for r in rows if r.get('fraction_800m') is not None]
        gain = [r['places_gained_400m'] for r in rows if r.get('places_gained_400m') is not None]
        return {'horses': len(rows), 'races': len({(r['venue'], r['race'], r.get('_day')) for r in rows}),
                'position_n': len(pos), 'front': sum(x <= 1/3 for x in pos) / len(pos) if pos else None,
                'middle': sum(1/3 < x <= 2/3 for x in pos) / len(pos) if pos else None,
                'rear': sum(x > 2/3 for x in pos) / len(pos) if pos else None,
                'position_days': sum(any(r.get('fraction_800m') is not None for r in g) for g in groups),
                'gain_days': sum(any(r.get('places_gained_400m') is not None for r in g) for g in groups),
                'gain_n': len(gain), 'mean_gain': sum(gain)/len(gain) if gain else None}
    result = {'status': 'ok', 'from': (end-timedelta(days=27)).isoformat(), 'to': end.isoformat(),
              'warning': WARNING, 'days_with_data': sum(any(t.get('fraction_800m') is not None or t.get('places_gained_400m') is not None
                                                       for t in d.get('all_horses', [])) for d in days), 'groups': {}}
    for group in ('model_higher', 'actual_ahead', 'all_horses'):
        clusters = [[dict(r, _day=d['date']) for r in values(d, group)] for d in days]
        observed = stats(clusters)
        rng = random.Random(0)
        samples = [stats([rng.choice(clusters) for _ in clusters]) for _ in range(2000)] if len(clusters) >= 2 else []
        observed['ci95_by_day'] = {}
        for metric in ('front', 'middle', 'rear', 'mean_gain'):
            enough = observed['gain_days' if metric == 'mean_gain' else 'position_days'] >= MIN_CI_DAYS
            seq = sorted(s[metric] for s in samples if s[metric] is not None) if enough else []
            observed['ci95_by_day'][metric] = [seq[int(.025*(len(seq)-1))], seq[int(.975*(len(seq)-1))]] if seq else None
        result['groups'][group] = observed
    return result


def default_output_dir():
    """放喺 reviews 外面：入面嘅檔 14 日就會歸檔，而週報要睇 28 日。"""
    return post_review.output_dir('au').parent.parent / 'reviews_lagged' / 'au'


def weekly_text(output_dir, today):
    """每週總結用嘅一段字；未有資料就空字串。"""
    result = week(output_dir, today - timedelta(days=LAG_DAYS))
    names = {'model_higher': '我哋睇高但輸咗嗰匹', 'actual_ahead': '實際跑贏佢嗰匹', 'all_horses': '同日所有補到資料嘅馬（對照，包括我哋冇分析嘅場地）'}
    pct = lambda x: '—' if x is None else f'{x:.0%}'
    lines = [f"- {label}：{g['position_n']} 匹，800 米前／中／後三分一 {pct(g['front'])}／{pct(g['middle'])}／{pct(g['rear'])}，"
             + (f"400 米到終點（{g['gain_n']} 匹、{g['gain_days']} 日）平均追 {g['mean_gain']:+.1f} 位" + (f"（95% CI {ci[0]:+.1f} 至 {ci[1]:+.1f}）" if (ci := g['ci95_by_day']['mean_gain']) else '') if g['mean_gain'] is not None else '追位冇資料')
             for key, label in names.items() for g in [result['groups'][key]] if g['position_n'] or g['gain_n']]
    return '\n'.join([f"澳洲馬比賽經過（{result['from']} 至 {result['to']}，有資料 {result['days_with_data']} 日，三星期後補返；{result['warning']}）：", *lines]) if lines else ''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['daily', 'week'])
    parser.add_argument('--date', default=None)
    parser.add_argument('--output-dir', type=Path, default=default_output_dir())
    parser.add_argument('--data-root', type=Path, default=AU_RACING)
    parser.add_argument('--review-dir', type=Path, default=post_review.output_dir('au'))
    args = parser.parse_args()
    today = datetime.now(ZoneInfo('Australia/Sydney')).date()
    day = date.fromisoformat(args.date) if args.date else today - timedelta(days=LAG_DAYS)     # 週報都以最近一個補得返嘅日子為終點
    result = daily(day.isoformat(), args.data_root, args.review_dir, args.output_dir) if args.command == 'daily' else week(args.output_dir, day)
    print(json.dumps(result if args.command == 'week' else {k: result[k] for k in ('status', 'date', 'coverage') if k in result}, ensure_ascii=False))


if __name__ == '__main__':
    main()
