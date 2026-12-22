"""描述性：TabICL 排名對引擎（可加疊加版引擎）嘅 Gold／Good／頭二／首選。用法 ranking.py pred.csv base.jsonl [stack.jsonl]"""
import json, sys
import numpy as np, pandas as pd
sys.path.insert(0, '/private/tmp/wc-hkjc-f/.agents/skills/shared_racing')
from eval_metrics import race_metrics
p = pd.read_csv(sys.argv[1]); p = p[p.part == 'test']
rows = [json.loads(l) for l in open(sys.argv[2])]; key = lambda d, prs: (d, frozenset((int(n), round(float(w), 3)) for n, w in prs)); L = {key(r['date'], ((h['n'], h['raw']) for h in r['horses'])): i for i, r in enumerate(rows)}; assert len(L) == len(rows)
st = [json.loads(l) for l in open(sys.argv[3])] if len(sys.argv) > 3 else None
def met(order, pos):
    m = race_metrics(order, [n for n, q in pos.items() if q and q <= 3], actual_pos={n: q for n, q in pos.items() if q}); return [float(m[k]) for k in ('gold', 'good_positional', 'top2_any_hit', 'champion')]
rng = np.random.default_rng(20261222)
for g in ('F1', 'F2'):
    out = []; miss = 0
    for r, d in p[p.group == g].groupby('race'):
        d = d.sort_values('n'); pos = dict(zip(d.n, d.pos.where(d.pos.notna(), None))); o = lambda c: list(d.sort_values([c, 'n'], ascending=[False, True]).n)
        if sum(1 for q in pos.values() if q and q <= 3) < 3: continue
        i = L.get(key(d.date.iloc[0], zip(d.n, d.raw))); same = i is not None; miss += not same
        if not same: continue
        e, t = met(rows[i]['picks'], pos), met(o('p'), pos); s = met(st[i]['picks'], pos) if st else e
        out.append((d.date.iloc[0], np.subtract(t, e), np.subtract(t, s), e, t))
    print(g, '場', len(out), '配唔到', miss, '引擎', np.round(np.mean([x[3] for x in out], 0)*100, 2), 'TabICL', np.round(np.mean([x[4] for x in out], 0)*100, 2))
    days = sorted({x[0] for x in out}); by = {k: [] for k in days}; [by[x[0]].append(j) for j, x in enumerate(out)]
    for lab, c in (('對現行引擎', 1), ('對引擎＋兩個重開組件', 2)):
        M = np.array([x[c] for x in out]); S = np.array([M[by[k]].sum(0) for k in days]); N = np.array([len(by[k]) for k in days]); I = rng.integers(0, len(days), (4000, len(days))); b = S[I].sum(1)/N[I].sum(1)[:, None]
        print(' ', lab, ' '.join(f'{k} {M[:, j].mean()*100:+.2f} [{np.percentile(b[:, j], 2.5)*100:+.2f},{np.percentile(b[:, j], 97.5)*100:+.2f}]' for j, k in enumerate(('Gold', 'Good', '頭二有中', '首選贏'))))
