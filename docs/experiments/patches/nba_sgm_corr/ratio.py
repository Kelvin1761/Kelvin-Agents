"""EXP-20261222-16 A：R = 1 + Σ殘差積 ÷ Σp積，賽日 bootstrap。用法：ratio.py rows.json out.json"""
import collections, itertools, json, sys
import numpy as np
rows = json.load(open(sys.argv[1])); L = lambda p: np.log(np.clip(p, .01, .99)/(1-np.clip(p, .01, .99)))
x = L(np.array([r['p'] for r in rows])); y = np.array([r['y'] for r in rows]); X = np.c_[np.ones(len(x)), x]; b = np.zeros(2)
for _ in range(20): p = 1/(1+np.exp(-X@b)); b += np.linalg.solve((X*(p*(1-p))[:, None]).T@X, X.T@(y-p))
p = 1/(1+np.exp(-X@b)); print('校準', b.round(3), '平均 p', p.mean().round(3), '實際', y.mean().round(3))
for r, q in zip(rows, p): r['q'] = float(q)
days = sorted({r['day'] for r in rows}); di = {d: i for i, d in enumerate(days)}; half = np.array([d <= '2026-11-19' for d in days])
A = collections.defaultdict(lambda: np.zeros((len(days), 3))); g = collections.defaultdict(list); O = ['PTS', 'REB', 'AST', '3PM']
for r in rows: g[(r['day'], r['g'])].append(r)
for (d, _), v in g.items():
    for a, c in itertools.combinations(v, 2):
        rel = '同一球員' if a['pl'] == c['pl'] else '隊友' if a['team'] == c['team'] else '對手'
        k = (rel, '×'.join(sorted((a['m'], c['m']), key=O.index))); A[k][di[d]] += ((a['y']-a['q'])*(c['y']-c['q']), a['q']*c['q'], 1)
rng = np.random.default_rng(20261222); ix = rng.integers(0, len(days), (2000, len(days))); out = {}
f = lambda t: 1+t[..., 0]/t[..., 1]
for k in sorted(A):
    t = A[k]; bs = f(t[ix].sum(1)); out['|'.join(k)] = dict(n=int(t[:, 2].sum()), R=f(t.sum(0)), lo=np.percentile(bs, 2.5), hi=np.percentile(bs, 97.5), h1=f(t[half].sum(0)), h2=f(t[~half].sum(0)))
    v = out['|'.join(k)]; print(f"{k[0]:5s} {k[1]:8s} n={v['n']:6d} R={v['R']:.3f} [{v['lo']:.3f},{v['hi']:.3f}] 前 {v['h1']:.3f} 後 {v['h2']:.3f}")
json.dump(out, open(sys.argv[2], 'w'), ensure_ascii=False, indent=1)
