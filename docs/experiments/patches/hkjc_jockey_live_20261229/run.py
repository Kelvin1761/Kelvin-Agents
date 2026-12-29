# -*- coding: utf-8 -*-
"""EXP-20261229-12：run.py <x_full.jsonl> <dev-cards.jsonl.gz> <輸出夾>。騎師名由排位表 [meeting, race, 文字] 攞。"""
import collections, datetime as dt, json, sys
from pathlib import Path
import numpy as np
base = [json.loads(x) for x in open(sys.argv[1], encoding='utf-8')]
out = Path(sys.argv[3]); out.mkdir(parents=True, exist_ok=True)
CARDS = json.load(open(out / 'jockeys.json'))      # {"meeting|race|n": 騎師}
season = lambda d: int(d[:4]) - (d[5:7] < '08')
R = []
for i, r in enumerate(base):
    raw = np.array([h['raw'] for h in r['horses']], float); js = np.array([h['f']['jockey_score'] for h in r['horses']], float)
    for h, a, b in zip(r['horses'], raw - raw.mean(), js - js.mean()):
        R.append((i, season(r['date']), dt.date.fromisoformat(r['date']).toordinal(), a, np.log(3 / len(raw) / (1 - 3 / len(raw))) if len(raw) > 3 else 5., b, float(h['pos'] is not None and 1 <= int(h['pos']) <= 3), CARDS.get(f"{r['meeting']}|{r['race']}|{h['n']}", '')))
race, S, day, x0, lf, js, y = (np.array([q[k] for q in R], float) for k in range(7)); J = np.array([q[7] for q in R]); race = race.astype(int)
print('馬', len(R), '冇騎師名', int((J == '').sum()))
def fit(X, yy):
    X = np.c_[np.ones(len(X)), X]; w = np.zeros(X.shape[1])
    for _ in range(40):
        p = 1 / (1 + np.exp(-X @ w)); w += np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X, X.T @ (yy - p))
    return w
B = np.c_[x0, lf]; exp = np.zeros(len(R))
for s in sorted(set(S)):                             # 預期：只用之前季擬合；2020/21 同 2021/22（底唔同）用自己季校準
    tr = (S < s) & (S >= 2021) if s >= 2022 else S == s
    w = fit(B[tr], y[tr]); m = S == s; exp[m] = 1 / (1 + np.exp(-np.c_[np.ones(m.sum()), B[m]] @ w))
res = y - exp; ex = np.zeros(len(R)); idx = collections.defaultdict(list)
for k, j in enumerate(J):
    if j: idx[j].append(k)
for j, v in idx.items():
    v = np.array(v); v = v[np.argsort(day[v], kind='stable')]; d = day[v]; c = np.r_[0, np.cumsum(res[v])]
    lo, hi = np.searchsorted(d, d - 365, 'left'), np.searchsorted(d, d, 'left'); ex[v] = (c[hi] - c[lo]) / (hi - lo + 50)
n = np.bincount(race); ex -= (np.bincount(race, ex) / n)[race]
for name, C in (('J1', js[:, None]), ('J2', ex[:, None]), ('J3', np.c_[js, ex])):
    add = np.zeros(len(R))
    for s in (2022, 2023):
        tr = (S < s) & (S >= 2021); w = fit(np.c_[B[tr], C[tr]], y[tr]); g = w[3:] / w[1]; m = S == s; add[m] = C[m] @ g; print(name, s, 'g', np.round(g, 4), '加減 SD', round(add[m].std(), 3))
    k = 0
    with open(out / f'{name}.jsonl', 'w', encoding='utf-8') as f:
        for r in base:
            o = {h: i for i, h in enumerate(r['picks'])}; hs = []
            for h in r['horses']: hs.append({**h, 'raw': round(h['raw'] + add[k], 6)}); k += 1
            f.write(json.dumps({**r, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], o.get(h['n'], 99)))]}, ensure_ascii=False) + '\n')
