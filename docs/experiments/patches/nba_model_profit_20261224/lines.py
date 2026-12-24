"""盤口對新模型：砌 profit.py 食嘅 CSV（本機）。用法：lines.py <pred.npz> <player_box_2027.parquet> <ledger 資料夾> <out.csv> <dev|confirm>
分檔：dev 只讀到 11-30，12 月盤同賽果要第一關過咗先用 confirm 另外砌。
報價 = 嗰場第一份賽前正式快照（悉尼 21:00）或之前最後一份兩邊盤，冇就用之後第一份（開賽前）；.5 線；同一球員同一項同一線一行。"""
import glob, json, sys, unicodedata
from collections import Counter, defaultdict
from datetime import date, timedelta
import numpy as np, pandas as pd

STAT = {'pts': 'PTS', 'reb': 'REB', 'ast': 'AST', 'fg3m': 'FG3M', '3pm': 'FG3M', 'threes': 'FG3M', '3pt': 'FG3M'}
WINDOW = {'dev': ('2026-10-21', '2026-11-30'), 'confirm': ('2026-12-01', '2026-12-24')}
HOLD = {'2026-10-29', '2026-11-01', '2026-11-02', '2026-11-03'}


def key(n):
    n = unicodedata.normalize('NFKD', n).encode('ascii', 'ignore').decode().lower()
    n = ''.join(c for c in n if c.isalpha() or c == ' ').split()
    return ''.join(x for x in n if x not in ('jr', 'sr', 'ii', 'iii', 'iv'))


LO, HI = WINDOW[sys.argv[5]]
z = np.load(sys.argv[1])
idx = {(d, int(p)): i for i, (d, p) in enumerate(zip(z['date'], z['player_id']))}
box = pd.read_parquet(sys.argv[2], columns=['game_date', 'athlete_id', 'athlete_display_name', 'minutes', 'points', 'rebounds', 'assists', 'three_point_field_goals_made'])
box = box[(box.game_date.astype(str) >= str(date.fromisoformat(LO) - timedelta(days=1))) & (box.game_date.astype(str) < HI)]
who, listed = defaultdict(list), set()
for d, a, n, m, p, r, s, f in zip(box.game_date, box.athlete_id, box.athlete_display_name, box.minutes, box.points, box.rebounds, box.assists, box.three_point_field_goals_made):
    listed.add((str(d), key(n)))
    if m > 0:
        who[str(d), key(n)].append((int(a), dict(PTS=p, REB=r, AST=s, FG3M=f)))
rows, lost, unknown = [], Counter(), Counter()
for f in sorted(glob.glob(sys.argv[3] + '/2026-*.jsonl')):
    day = f[-16:-6]
    if not LO <= day <= HI or day in HOLD:
        continue
    quote, final, snap, act = defaultdict(dict), {}, {}, {}
    for text in open(f, encoding='utf-8'):
        r = json.loads(text)
        kind = r['row_type']
        if kind == 'settlement':
            act[r['game_tag'], key(r['player']), r['market']] = (r.get('actual'), r.get('outcome'))
        elif r.get('post_tip') or r.get('tip_unknown') or r.get('late_write'):
            continue
        elif kind == 'model_obs' and r.get('snapshot_role') == 'production' and r.get('odds_captured_at'):
            g = r['game_tag']
            if g not in snap or r['recorded_at'] < snap[g][0]:
                snap[g] = (r['recorded_at'], r['snapshot_id'], r['odds_captured_at'])
            final[r['snapshot_id'], g, key(r['player']), r['market'], float(r['line'])] = r.get('p_final')
        elif kind == 'price_obs' and r.get('price_source') == 'ou_two_way' and r['side'] == 'over' and r.get('price') and r.get('complement_price'):
            quote[r['game_tag'], r['captured_at']][r['player'], r['market'], float(r['ou_line'])] = (float(r['price']), float(r['complement_price']))
    us = str(date.fromisoformat(day) - timedelta(days=1))
    for g, (_, sid, cap) in snap.items():
        times = sorted(c for x, c in quote if x == g)
        q = quote[g, max((c for c in times if c <= cap), default=times[0])] if times else None
        if q is None:
            lost['快照冇兩邊盤'] += 1
            continue
        for (name, m, line), (o, u) in q.items():
            if m not in STAT:
                unknown[m] += 1
                continue
            s, k = STAT[m], key(name)
            b, a = who.get((us, k), []), act.get((g, k, m), (None, None))
            if line % 1 != .5 or o <= 1 or u <= 1:
                lost['唔係 .5 線或者壞價'] += 1
            elif len(b) > 1:
                lost['同日同名多過一個，唔估'] += 1
            elif not b and a[1] not in (None, 'void'):
                lost['有結算但對唔到球員（要查）'] += 1
            elif not b:
                lost['冇上陣' if (us, k) in listed or a[1] == 'void' else '對唔到球員又冇結算'] += 1
            elif (us, b[0][0]) not in idx:
                lost['模型冇呢個球員（預計上場不足 15 分鐘等）'] += 1
            else:
                if a[1] == 'void':
                    lost['作廢'] += 1
                    continue
                y = b[0][1][s]
                if a[0] is not None and abs(float(a[0]) - y) > 0:
                    lost['賽果同結算帳唔同（用結算帳）'] += 1
                    y = float(a[0])
                pmf = z[s][idx[us, b[0][0]]]
                rows.append(dict(date=day, game=g, player=b[0][0], stat=s, line=line, over=o, under=u, y=int(y > line), m=float(pmf[int(line + .5):].sum()),
                                 p_final=final.get((sid, g, k, m, line + .5))))
d = pd.DataFrame(rows).drop_duplicates(['date', 'game', 'player', 'stat', 'line'])
d.to_csv(sys.argv[4], index=False)
print(len(d), '條線', d.date.nunique(), '日；p_final 覆蓋', round(d.p_final.notna().mean(), 3), dict(lost), dict(unknown))
print(d.groupby([d.date.str[:7], 'stat']).size().unstack())
