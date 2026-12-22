"""描述性：四種排名（現有＝引擎＋檔位×跑法、TabICL、混合＝引擎+TabICL、混合2＝現有+TabICL）。blend.py pred base sd odds.csv.gz"""
import sys
from pathlib import Path
import numpy as np, pandas as pd
s = (Path(__file__).parent/'exotics.py').read_text(); a = s.index('div = json.load'); exec(s[:a])
sys.path.insert(0, '/private/tmp/wc-hkjc-f/.agents/skills/shared_racing')
from eval_metrics import race_metrics
ARMS = {'現有': ['zs'], 'TabICL': ['lt'], '混合': ['z', 'lt'], '混合2': ['zs', 'lt']}; nll = E['nll']; K = ('gold', 'good_positional', 'top2_any_hit', 'champion'); R = []
od = pd.read_csv(argv[4])[['race', 'n', 'odds']]; p = p.merge(od, on=['race', 'n'], how='left'); p['mk'] = -np.log(p.odds)
for s_ in sorted(p.season.unique()):
    o, t = p[(p.season == s_) & (p.part == 'oof')], p[(p.season == s_) & (p.part == 'test')].copy(); L = {}
    for m, c in ARMS.items(): w = np.atleast_1d(fit(o, c)); L[m] = nll(t, c, w); t[m] = t[c].to_numpy() @ w
    ok = t.groupby('race').odds.apply(lambda x: x.notna().all()); L['市場'] = nll(t, ['mk'], [1.0]).where(ok)
    for r, d in t.groupby('race'):
        pos = {n: q for n, q in zip(d.n, d.pos) if q < 99}; rec = dict(date=d.date.iloc[0], season=s_, **{f'nll_{m}': L[m][r] for m in L})
        for m in ARMS:
            e = race_metrics(list(d.sort_values([m, 'n'], ascending=[False, True]).n), [n for n, q in pos.items() if q <= 3], actual_pos=pos); rec.update({f'{k}_{m}': float(e[k]) for k in K})
        R.append(rec)
D = pd.DataFrame(R); days = D.date.unique(); I = np.random.default_rng(20261222).integers(0, len(days), (4000, len(days)))
def ci(x): z = x.groupby(D.date, sort=False).agg(['sum', 'count']).to_numpy(); b = z[I].sum(1); b = b[:, 0]/b[:, 1]; return f'{x.mean():+.4f} [{np.percentile(b, 2.5):+.4f},{np.percentile(b, 97.5):+.4f}]'
print(len(D)); print(D[[c for c in D if c not in ('date', 'season')]].mean().round(4).to_string())
for x, y in (('混合', '現有'), ('混合2', '現有'), ('TabICL', '現有'), ('混合2', 'TabICL'), ('混合', 'TabICL')):
    print(f'{x} − {y}: 準確度 {ci(D["nll_"+y]-D["nll_"+x])}', *(f'| {k} {ci(D[f"{k}_{x}"]-D[f"{k}_{y}"])}' for k in K))
print('對市場', {m: ci(D['nll_'+m]-D['nll_市場']) for m in ARMS})
