# ruff: noqa: F821  # 變數由 exec 前一個檔提供
"""EXP-20261224-60 補充（I217）：線上位置 Q 機率準唔準。qp_live.py pred.csv base.jsonl dividends.json 季

同線上 ticket_preview.distribution 一樣：頭馬 softmax、頭三 logistic、兩個折扣係數，全部只用該季之前嘅 oof 擬合。
"""
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(Path(__file__).parents[4] / '.agents/skills/shared_racing/scripts'))
import model_probability as mp  # noqa: E402
from exotic_probability import fit_lambdas  # noqa: E402
from ticket_preview import distribution  # noqa: E402

season = sys.argv[4]
src = (ROOT / 'hkjc_tabicl_20261222/kelvin_tickets.py').read_text().split('tri, legs = [], []')[0]
exec(src.replace('Path(__file__).parent', "(ROOT / 'hkjc_tabicl_20261222')"))
o, t = p[(p.season.astype(str) == season) & (p.part == 'oof')], p[(p.season.astype(str) == season) & (p.part == 'test')]
assert len(t) and len(o)
w = np.atleast_1d(fit(o, ['z', 'lt']))


def races(df):
    out = []
    for r, d in df.groupby('race'):
        d = d.sort_values('n')
        u = d[['z', 'lt']].to_numpy() @ w
        out.append({'date': d.date.iloc[0], 'meeting': '', 'race': str(r), 'u': u, 'd': d,
                    'rows': [{'ability': float(a), 'pos': int(x)} for a, x in zip(u, d.pos)]})
    return out


train = mp.eligible(races(o), 'hkjc')
par = mp.fit_params(train, 'hkjc')
lam_rows = []
for r in train:
    order = np.argsort(r['d'].pos.to_numpy(), kind='stable')
    if sorted(r['d'].pos)[:3] == [1, 2, 3]:
        lam_rows.append({'x': r['u'] - r['u'].mean(), 'n': len(order), 'order': order})
g2, g3 = fit_lambdas(lam_rows, par['beta_win'])
F = {'fit_until': '2000-01-01', 'lambda2': g2, 'lambda3': g3}   # 只係過日期檢查；擬合數據已限前季
print(season, 'oof', len(train), 'test', t.race.nunique(), 'beta', round(par['beta_win'], 3), 'lambda', round(g2, 3), round(g3, 3), flush=True)
out = []
for r in races(t):
    d, ids = r['d'], [int(x) for x in r['d'].n]
    fin = sorted(n for n, x in zip(ids, d.pos) if x <= 3)
    if len(fin) != 3 or len(ids) < 7:
        continue
    q = distribution(ids, mp.win_probs(r['u'], par['beta_win']), mp.top3_probs(r['u'], par, 'hkjc'), F, r['date'])['QP']
    ranked = sorted(q.items(), key=lambda v: (-v[1], v[0]))
    best = None
    for z in ids:   # 膽＝同最夾兩隻腳加埋機率最高嗰匹
        two = sorted(((q[tuple(sorted((z, y)))], -y) for y in ids if y != z), reverse=True)[:2]
        ev = sum(v for v, _ in two)
        if best is None or ev > best[0]:
            best = ev, z, [-y for _, y in two]
    ev, k, legs = best
    race = ix[key(r['date'], zip(d.n, d.raw))]
    dv = pays((div.get(f"{r['date']}_{race}") or {}).get('QPL'))
    dv = {tuple(sorted(a)): b for a, b in dv.items()} if dv else None
    win = set(itertools.combinations(fin, 2))
    if not dv or set(dv) != win:
        dv = None
    pair = [tuple(sorted((k, y))) for y in legs]
    out.append({'date': r['date'], 'race': race, 'p1': ranked[0][1], 'h1': int(ranked[0][0] in win),
                'p3': sum(v for _, v in ranked[:3]), 'h3': sum(c in win for c, _ in ranked[:3]),
                'ev': ev, 'hits': sum(c in win for c in pair), 'ret': sum(dv.get(c, 0) for c in pair) if dv else None})
pd.DataFrame(out).to_csv(sys.argv[5], index=False)
