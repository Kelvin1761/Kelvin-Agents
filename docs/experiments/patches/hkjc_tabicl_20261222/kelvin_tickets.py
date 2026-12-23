# ruff: noqa: F821  # 名由 exec 前一個研究檔提供
"""EXP-20261222-39：kelvin_tickets.py pred.csv base.jsonl dividends.json"""
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

src = (Path(__file__).parent / 'evaluate.py').read_text().split("rng = np")[0]
argv = sys.argv[:]
P = pd.read_csv(argv[1])
E = {'__name__': 'ev', 'P': P[P.group == 'F2'].copy()}
exec(src.replace("p = pd.read_csv(sys.argv[1]); odds = pd.read_csv(sys.argv[2]); p = p.merge(odds[['race', 'n', 'odds']], on=['race', 'n'], how='left')", "p = P"), E)
p, fit = E['p'], E['fit']


def key(day, pairs):
    return day, frozenset((int(n), round(float(w), 3)) for n, w in pairs)


base = [json.loads(line) for line in open(argv[2])]
ix = {key(r['date'], ((h['n'], h['raw']) for h in r['horses'])): r['race'] for r in base}
div = json.load(open(argv[3]))['races']


def pays(pool, ordered=True):
    out = {}
    for e in pool or []:
        try:
            k = tuple(int(x) for x in e['combination'].split(','))
        except ValueError:
            return None
        if not e['dividend_hkd_per_10']:
            return None
        out[k] = e['dividend_hkd_per_10'] / 10
    return out or None


def place(q, i, k):
    others = [j for j in range(len(q)) if j != i]
    total = q[i]
    for a in others:
        total += q[a] * q[i] / (1 - q[a])
        if k == 3:
            total += sum(q[a] * q[b] / (1 - q[a]) * q[i] / (1 - q[a] - q[b]) for b in others if b != a)
    return total


tri, legs = [], []
for s in sorted(p.season.unique()):
    o, t = p[(p.season == s) & (p.part == 'oof')], p[(p.season == s) & (p.part == 'test')]
    w = np.atleast_1d(fit(o, ['z', 'lt']))
    for _, d in t.groupby('race'):
        d = d.sort_values('n')
        race = ix[key(d.date.iloc[0], zip(d.n, d.raw))]
        u = d[['z', 'lt']].to_numpy() @ w
        q = np.exp(u - u.max())
        q /= q.sum()
        ids = [int(x) for x in d.n]
        order = [ids[i] for i in np.argsort(-u, kind='stable')]
        dv = div.get(f'{d.date.iloc[0]}_{race}') or {}
        top = ids.index(order[0])
        # 官方名次對得齊派彩先結算；欠任何一行就當欠派彩，唔當輸。
        pos = dict(zip(ids, d.pos))
        paid = 3 if len(ids) >= 7 else 2
        win, pla = pays(dv.get('WIN')), pays(dv.get('PLA'))
        if not win or {k[0] for k in win} != {n for n, q_ in pos.items() if q_ == 1}:
            win = None
        if not pla or {k[0] for k in pla} != {n for n, q_ in pos.items() if q_ <= paid}:
            pla = None
        legs.append(dict(date=d.date.iloc[0], season=s, race=int(race), n=order[0],
                         p=place(q, top, 3 if len(ids) >= 7 else 2), win=win, pla=pla))
        tce = pays(dv.get('TCE'))
        podium = [[n for n, q_ in pos.items() if q_ == k] for k in (1, 2, 3)]
        if tce and all(len(x) == 1 for x in podium) and set(tce) != {tuple(x[0] for x in podium)}:
            tce = None
        if len(order) < 6 or not tce:
            continue
        new = [x for leg in order[2:6] for x in itertools.permutations((order[0], order[1], leg))]
        old = [(a, b, c) for c in order[2:5] for a, b in (order[:2], order[1::-1])]
        tri.append(dict(date=d.date.iloc[0], season=s, **{f'{k}_r': sum(tce.get(x, 0) for x in c) / len(c) - 1
                                                         for k, c in (('new', new), ('old', old))}))
T = pd.DataFrame(tri)
days, missing = [], 0
for day, rows in itertools.groupby(sorted(legs, key=lambda r: (r['date'], r['race'])), key=lambda r: r['date']):
    pick = sorted(rows, key=lambda r: (-r['p'], r['race']))[:3]
    if len(pick) < 3 or any(not r['win'] or not r['pla'] for r in pick):
        missing += 1
        continue
    x = [(r['win'].get((r['n'],), 0), r['pla'].get((r['n'],), 0)) for r in pick]
    lines = [np.prod(c) for k in (2, 3) for g in itertools.combinations(x, k) for c in itertools.product(*g)]
    assert len(lines) == 20
    days.append(dict(date=day, season=pick[0]['season'], ew_r=sum(lines) / 20 - 1, single_r=sum(map(sum, x)) / 6 - 1,
                     placed=sum(b > 0 for _, b in x), p2=1 - np.prod([1 - r['p'] for r in pick]) - sum(
                         pick[i]['p'] * np.prod([1 - pick[j]['p'] for j in range(3) if j != i]) for i in range(3))))
D = pd.DataFrame(days)
rng = np.random.default_rng(20261222)


def show(name, frame, col):
    g = frame.groupby('date')[col].agg(['sum', 'count']).to_numpy()
    b = g[rng.integers(0, len(g), (10000, len(g)))].sum(1)
    lo, hi = np.percentile(b[:, 0] / b[:, 1], [2.5, 97.5]) * 100
    x = frame[col].sort_values()
    print(f'{name}: n={len(x)} 有收回 {(x > -1).mean() * 100:.1f}% 有賺 {(x > 0).mean() * 100:.1f}% 回報 {x.mean() * 100:+.1f}% [{lo:+.1f},{hi:+.1f}] '
          f'扣最大 {x[:-1].mean() * 100:+.1f}% 逐季 {(frame.groupby("season")[col].mean() * 100).round(1).to_dict()}')


show('三重彩 24 注（兩膽拖四）', T, 'new_r')
show('三重彩 舊 6 注', T, 'old_r')
show('過關 20 注（EW 2、3 關）', D, 'ew_r')
show('同三匹分開買 EW', D, 'single_r')
print('欠派彩賽日', missing, '入位匹數', D.placed.value_counts().sort_index().to_dict(), '估 ≥2 匹入位', round(D.p2.mean() * 100, 1), '實際', round((D.placed >= 2).mean() * 100, 1))
