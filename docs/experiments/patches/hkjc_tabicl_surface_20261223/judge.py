"""EXP-20261223-13 判決前半：砌 O／A／B 混合檔＋G 組差距。用法：judge.py <pred.csv> <v2 base.jsonl> <main-dev.jsonl> <features.csv.gz> <輸出>"""
import json, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine import model_blend
P = pd.read_csv(sys.argv[1]); assert P.groupby(['arm', 'seed']).size().nunique() == 1 and P.groupby(['arm', 'seed']).ngroups == 9
P = P.groupby(['race', 'date', 'n', 'raw', 'arm']).p.mean().unstack().reset_index()
load = lambda f: [json.loads(x) for x in open(f, encoding='utf-8')]
key = lambda d, prs: (d, frozenset((int(n), round(float(w), 3)) for n, w in prs))
ix = {key(r['date'], ((h['n'], h['raw']) for h in r['horses'])): (r['meeting'], r['race']) for r in load(sys.argv[2])}
prob = {ix[key(g.date.iloc[0], zip(g.n, g.raw))]: g.set_index('n') for _, g in P.groupby('race')}
X = pd.read_csv(sys.argv[4]); S = X[[f'x_l{i}_same_surf' for i in range(1, 7)]]
X['G'] = (X.x_awt == 0) & ((S == 0).sum(axis=1) / S.notna().sum(axis=1).clip(lower=1) >= .5) & (X.x_oth_pos <= 5)
G = X.set_index(['race', 'n']).G
out, par = Path(sys.argv[5]), model_blend.frozen(); out.mkdir(parents=True, exist_ok=True)
base = load(sys.argv[3]); first = min(r['date'] for r in base if (r['meeting'], r['race']) in prob)
files = {k: open(out / f'{k}.jsonl', 'w') for k in 'OAB'}; R = []; used = 0
for r in base:
    g = prob.get((r['meeting'], r['race'])); ra = {int(h['n']): h['raw'] for h in r['horses']}
    ok = g is not None and set(g.index) == set(ra)
    if not ok and r['date'] >= first: continue
    used += ok; o = {n: i for i, n in enumerate(r['picks'])}
    for k, f in files.items():
        v = {n: ra[n] + d for n, d in model_blend.deltas(ra, g[k].to_dict(), par).items()} if ok else ra
        hs = [{**h, 'raw': round(v[int(h['n'])], 6)} for h in r['horses']]
        f.write(json.dumps({**r, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], o.get(h['n'], 99)))]}, ensure_ascii=False) + '\n')
        if ok:
            m = np.mean(list(v.values()))
            R += [(k, r['date'], v[int(h['n'])] - m, 0 < (h['pos'] or 99) <= 3, len(hs), bool(G[(int(g.race.iloc[0]), int(h['n']))])) for h in r['horses']]
for f in files.values(): f.close()
R = pd.DataFrame(R, columns=['k', 'd', 's', 'y', 'n', 'G']); gap = {}
for k, q in R.groupby('k'):
    M = np.c_[np.ones(len(q)), q.s, q.s ** 2 / 100, np.log(3 / q.n)]; b = np.zeros(4); y = q.y.to_numpy(float)
    for _ in range(25):
        p = 1 / (1 + np.exp(-M @ b)); b += np.linalg.solve((M * (p * (1 - p))[:, None]).T @ M, M.T @ (y - p))
    z = q.assign(e=1 / (1 + np.exp(-M @ b)) - y); z = z[z.G]; gap[k] = z.groupby('d').e.agg(['sum', 'count'])
    print(k, f'G 組 {len(z)} 匹 預期 − 實際 {z.e.mean():+.2%}')
rng = np.random.default_rng(20261223); W = rng.integers(0, len(gap['O']), (10000, len(gap['O']))); c = gap['O']['count'].to_numpy()
for k in 'AB':
    d = (gap['O']['sum'] - gap[k]['sum']).to_numpy(); bs = d[W].sum(1) / c[W].sum(1)
    print(k, f'縮細 {d.sum() / c.sum():+.2%} [{np.quantile(bs, .025):+.2%}, {np.quantile(bs, .975):+.2%}]')
print('場', used)
