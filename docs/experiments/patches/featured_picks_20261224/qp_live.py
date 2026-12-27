# ruff: noqa: F821  # 變數由 exec 前一個檔提供
"""EXP-20261224-60 補充（I217）：線上位置 Q 機率準唔準。qp_live.py pred.csv base.jsonl dividends.json 季 output.csv

同線上 ticket_preview.distribution 一樣：頭馬 softmax、頭三 logistic、兩個折扣係數，全部只用該季之前嘅 oof 擬合。
"""
import itertools

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(Path(__file__).parents[4] / '.agents/skills/shared_racing/scripts'))
import model_probability as mp  # noqa: E402
from exotic_probability import fit_lambdas  # noqa: E402
from ticket_preview import distribution, qp_banker  # noqa: E402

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
# 真實訓練截止日（oof 最後一日），等 distribution() 嘅「校準要早過賽日」防線照常生效
F = {'fit_until': str(max(str(x)[:10] for x in o.date)), 'lambda2': g2, 'lambda3': g3}
print(season, 'oof', len(train), 'test', t.race.nunique(), 'beta', round(par['beta_win'], 3), 'lambda', round(g2, 3), round(g3, 3), flush=True)
out = []
for r in races(t):
    d, ids = r['d'], [int(x) for x in r['d'].n]
    # 賽前條件先決定入唔入候選（同線上一樣：七匹或以上）；賽果只用嚟結算，唔可以影響揀場
    if len(ids) < 7:
        continue
    fin = sorted(n for n, x in zip(ids, d.pos) if x <= 3)
    settled = len(fin) == 3                  # 並列等令頭三唔係啱啱三匹：照入候選，結算時另計
    dist = distribution(ids, mp.win_probs(r['u'], par['beta_win']), mp.top3_probs(r['u'], par, 'hkjc'), F, r['date'])
    q = dist['QP']
    ranked = sorted(q.items(), key=lambda v: (-v[1], v[0]))
    k, legs = qp_banker(q, ids)
    ev = sum(q[tuple(sorted((k, y)))] for y in legs)
    some = sum(v for c, v in dist['Trifecta'].items() if k in c and set(legs) & set(c))   # 同 ticket_display._parlay_leg 一樣
    race = ix[key(r['date'], zip(d.n, d.raw))]
    dv = pays((div.get(f"{r['date']}_{race}") or {}).get('QPL'))
    dv = {tuple(sorted(a)): b for a, b in dv.items()} if dv else None
    win = set(itertools.combinations(fin, 2))
    if not settled or not dv or set(dv) != win:
        dv = None
    pair = [tuple(sorted((k, y))) for y in legs]
    nan = float('nan')
    out.append({'date': r['date'], 'race': race, 'settled': int(settled), 'p1': ranked[0][1],
                'h1': int(ranked[0][0] in win) if settled else nan,
                'p3': sum(v for _, v in ranked[:3]), 'h3': sum(c in win for c, _ in ranked[:3]) if settled else nan,
                'ev': ev, 'any': some, 'hits': sum(c in win for c in pair) if settled else nan,
                'ret': sum(dv.get(c, 0) for c in pair) if dv else None})
pd.DataFrame(out).to_csv(sys.argv[5], index=False)
