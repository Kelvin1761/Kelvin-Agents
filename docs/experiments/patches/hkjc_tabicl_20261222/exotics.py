# ruff: noqa: F821  # 名由 exec 前一個研究檔提供
"""EXP-20261222-37：exotics.py pred.csv base.jsonl sd.jsonl dividends.json"""
import itertools, json, sys
from collections import defaultdict
from pathlib import Path
import numpy as np, pandas as pd
src = (Path(__file__).parent/'evaluate.py').read_text().split("rng = np")[0]
argv = sys.argv[:]; E = {'__name__': 'ev'}
P = pd.read_csv(argv[1]); P = P[P.group == 'F2'].copy(); E['P'] = P
exec(src.replace("p = pd.read_csv(sys.argv[1]); odds = pd.read_csv(sys.argv[2]); p = p.merge(odds[['race', 'n', 'odds']], on=['race', 'n'], how='left')", "p = P"), E)
p, fit = E['p'], E['fit']
key = lambda d, prs: (d, frozenset((int(n), round(float(w), 3)) for n, w in prs))
base = [json.loads(l) for l in open(argv[2])]; sd = [json.loads(l) for l in open(argv[3])]
ix = {key(r['date'], ((h['n'], h['raw']) for h in r['horses'])): i for i, r in enumerate(base)}
rn, sdz = {}, {}
for r, d in p.drop_duplicates(['race', 'n']).groupby('race'):
    i = ix[key(d.date.iloc[0], zip(d.n, d.raw))]; assert sd[i]['date'] == base[i]['date'] and sd[i]['race'] == base[i]['race']
    rn[r] = base[i]['race']; sdz.update({(r, h['n']): h['raw']/10 for h in sd[i]['horses']})
p['zs'] = [sdz[a, b] for a, b in zip(p.race, p.n)]
div = json.load(open(argv[4]))['races']; ARMS = {'引擎': ['z'], '現有': ['zs'], 'TabICL': ['lt'], '新': ['z', 'lt']}
def combos(q, ids):
    n = len(q); o = [(q[a]*q[b]/(1-q[a])*q[c]/(1-q[a]-q[b]), (ids[a], ids[b], ids[c])) for a, b, c in itertools.permutations(range(n), 3)]
    Q, QP = defaultdict(float), defaultdict(float)
    for v, (a, b, c) in o:
        Q[tuple(sorted((a, b)))] += v
        for x in ((a, b), (a, c), (b, c)): QP[tuple(sorted(x))] += v
    top = lambda D, k: [c for c, _ in sorted(D.items(), key=lambda x: (-x[1], x[0]))[:k]]
    return top(Q, 3), top(QP, 3), [c for _, c in sorted(o, key=lambda x: (-x[0], x[1]))[:6]]
rows = []
for s in sorted(p.season.unique()):
    o, t = p[(p.season == s) & (p.part == 'oof')], p[(p.season == s) & (p.part == 'test')]; w = {a: np.atleast_1d(fit(o, c)) for a, c in ARMS.items()}
    print(s, {a: np.round(v, 2).tolist() for a, v in w.items()})
    for r, d in t.groupby('race'):
        d = d.sort_values('n'); pos = dict(zip(d.n, d.pos)); fin = [[n for n, q in pos.items() if q == k] for k in (1, 2, 3)]
        if any(len(x) != 1 for x in fin): continue
        a, b, c = (x[0] for x in fin); rec = dict(date=d.date.iloc[0], season=s); dv = div.get(f'{d.date.iloc[0]}_{rn[r]}') or {}
        def pay(pool, srt):
            out = {}
            for e in dv.get(pool) or []:
                try: k = tuple(int(x) for x in e['combination'].split(','))
                except ValueError: return None
                if not e['dividend_hkd_per_10']: return None
                out[tuple(sorted(k)) if srt else k] = e['dividend_hkd_per_10']/10
            return out
        want = {'QIN': {tuple(sorted((a, b)))}, 'QPL': {tuple(sorted(x)) for x in ((a, b), (a, c), (b, c))}, 'TCE': {(a, b, c)}}
        pays = {k: pay(k, k != 'TCE') for k in want}
        for arm, cols in ARMS.items():
            u = d[cols].to_numpy() @ w[arm]; q = np.exp(u-u.max()); q /= q.sum(); ids = [int(x) for x in d.n]; Q, QP, T = combos(q, ids)
            for k, sel in (('QIN', Q), ('QPL', QP), ('TCE', T)):
                rec[arm, k] = float(any(x in want[k] for x in sel)); rec[arm, k, 'r'] = sum(pays[k].get(x, 0) for x in sel)/len(sel)-1 if pays[k] and set(pays[k]) == want[k] else np.nan
            rec[arm, '3T'] = float({a, b, c} <= {ids[i] for i in np.argsort(-u, kind='stable')[:5]})
        rows.append(rec)
D = pd.DataFrame(rows); days = D.date.unique(); g = D.groupby('date', sort=False); I = np.random.default_rng(20261222).integers(0, len(days), (10000, len(days)))
def boot(x):
    z = x.groupby(D.date, sort=False).agg(['sum', 'count']).to_numpy(); b = z[I].sum(1); b = b[:, 0]/b[:, 1]; return x.mean(), np.percentile(b, [2.5, 97.5]), (np.sum(b <= 0)+1)/10001
print('場', len(D), '日', len(days)); fam = []
for k in ('QIN', 'QPL', 'TCE', '3T'):
    m, ci, pv = boot(D['新', k]-D['現有', k]); fam.append((pv, k, m, ci))
    print(k, '命中', {a: round(D[a, k].mean()*100, 2) for a in ARMS}, f'新−現有 {m*100:+.2f} [{ci[0]*100:+.2f},{ci[1]*100:+.2f}] p={pv:.4f} 逐季', (D['新', k]-D['現有', k]).groupby(D.season).mean().mul(100).round(2).to_dict())
ok = True
for i, (pv, k, *_ ) in enumerate(sorted(fam, key=lambda x: x[0])): ok = ok and pv <= .025/(4-i); print('Holm', k, '過' if ok else '唔過', round(.025/(4-i), 4))
for k in ('QIN', 'QPL', 'TCE'):
    v = D['現有', k, 'r'].notna(); print(k, '有派彩場', int(v.sum()))
    for a in ARMS: m, ci, _ = boot(D[a, k, 'r']); x = D[a, k, 'r'].dropna(); print(f'  {a} 回報 {m*100:+.1f}% [{ci[0]*100:+.1f},{ci[1]*100:+.1f}] 扣最大一場 {x.sort_values()[:-1].mean()*100:+.1f}%')
    m, ci, _ = boot(D['新', k, 'r']-D['現有', k, 'r']); print(f'  新−現有 {m*100:+.1f} [{ci[0]*100:+.1f},{ci[1]*100:+.1f}]')
