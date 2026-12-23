"""EXP-20261223-12。用法：run.py <main-dev.jsonl> <f50-dev.jsonl> <混合後 x_base.jsonl> <輸出資料夾>"""
import json, sys
from pathlib import Path
import numpy as np
load = lambda f: [json.loads(x) for x in open(f, encoding='utf-8')]
E, F, B = map(load, sys.argv[1:4]); out = Path(sys.argv[4]); out.mkdir(parents=True, exist_ok=True)
season = lambda d: int(d[:4]) - (d[5:7] < '08')
rows = []
for i, (e, f, b) in enumerate(zip(E, F, B)):
    assert (e['meeting'], e['race']) == (f['meeting'], f['race']) == (b['meeting'], b['race'])
    m = np.mean([h['raw'] for h in b['horses']])
    for j, (x, y, z) in enumerate(zip(e['horses'], f['horses'], b['horses'])):
        assert x['n'] == y['n'] == z['n']
        pos = int(z['pos']) if str(z['pos']).isdigit() else 99
        rows.append((i, j, season(b['date']), z['raw'] - m, max(0, x['raw'] - y['raw']), 0 < pos <= 3, len(b['horses'])))
A = np.array(rows, float); I, J, S, s, d, y, n = A.T


def logit(X, t):
    b = np.zeros(X.shape[1])
    for _ in range(25):
        p = 1 / (1 + np.exp(-X @ b)); b += np.linalg.solve((X * (p * (1 - p))[:, None]).T @ X, X.T @ (t - p))
    return b


def learn(tr):
    med = np.median(d[tr & (d > 1e-6)]); x = np.maximum(0, d - med)
    b = logit(np.c_[np.ones(tr.sum()), s[tr], np.log(3 / n[tr]), x[tr]], y[tr]); k = (x[tr] > 0).sum()
    return med, min(0, b[3] / b[1] * k / (k + 200)), k


adj = np.zeros(len(A)); X = np.zeros(len(A))
for te in (2022, 2023):
    med, c, k = learn((S >= 2021) & (S < te)); q = S == te
    X[q] = np.maximum(0, d[q] - med); adj[q] = c * X[q]
    print(te, f'訓練 {k} 匹 中位 {med:.3f} c {c:+.3f} 測試受影響 {(X[q] > 0).sum()} 平均扣 {adj[q & (X > 0)].mean():+.2f} 最大 {adj[q].min():+.2f}')
D = {(int(a), int(b)): v for a, b, v in zip(I, J, adj)}
ch = [0, 0, 0]
with open(out / 'base.jsonl', 'w') as fb, open(out / 'cand.jsonl', 'w') as fc:
    for i, b in enumerate(B):
        o = {h: k for k, h in enumerate(b['picks'])}
        hs = [{**h, 'raw': round(h['raw'] + D[i, j], 6)} for j, h in enumerate(b['horses'])]
        r = {**b, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], o[h['n']]))]}
        if season(b['date']) >= 2022:
            ch[0] += 1; ch[1] += r['picks'][0] != b['picks'][0]; ch[2] += set(r['picks'][:4]) != set(b['picks'][:4])
        fb.write(json.dumps(b, ensure_ascii=False) + '\n'); fc.write(json.dumps(r, ensure_ascii=False) + '\n')
print('測試場／首選變／頭四變', ch)
t = (S >= 2022); g = t & (X > 0)
for nm, v in (('扣之前', s), ('扣之後', s + adj)):
    M = np.c_[np.ones(t.sum()), v[t], np.log(3 / n[t])]; p = 1 / (1 + np.exp(-M @ logit(M, y[t])))
    print(nm, f'n {g.sum()} 預期 {p[g[t]].mean():.3%} 實際 {y[g].mean():.3%}')
