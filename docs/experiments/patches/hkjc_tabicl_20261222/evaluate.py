"""本機評估：勝出 nll（場內 softmax）。引擎溫度、混合權重只用 oof 擬合；test 只報一次。"""
import sys
import numpy as np, pandas as pd
from scipy.optimize import minimize
p = pd.read_csv(sys.argv[1]); odds = pd.read_csv(sys.argv[2]); p = p.merge(odds[['race', 'n', 'odds']], on=['race', 'n'], how='left')
p['lt'] = np.log(np.clip(p.p, 1e-4, 1-1e-4)/(1-np.clip(p.p, 1e-4, 1-1e-4))); p['z'] = p.raw/10
def nll(df, cols, w):
    s = df[cols].to_numpy() @ np.atleast_1d(w); r = df.race.to_numpy(); u, ix = np.unique(r, return_inverse=True)
    mx = np.full(len(u), -1e9); np.maximum.at(mx, ix, s); e = np.exp(s-mx[ix]); den = np.bincount(ix, e); win = (df.pos.to_numpy() == 1)
    k = np.bincount(ix, win); v = np.bincount(ix, win*-(np.log(e+1e-300)-np.log(den[ix]))); return pd.Series(np.where(k > 0, v/np.maximum(k, 1), np.nan), index=u)
def fit(df, cols): return minimize(lambda w: nll(df, cols, w).mean(), np.ones(len(cols))*.5, method='BFGS').x
rng = np.random.default_rng(20261222)
for g in ('F1', 'F2'):
    allr = []
    for s in sorted(p.season.unique()):
        o = p[(p.season == s) & (p.group == g) & (p.part == 'oof')]; t = p[(p.season == s) & (p.group == g) & (p.part == 'test')]
        if t.empty: continue
        we, wt, wb = fit(o, ['z']), fit(o, ['lt']), fit(o, ['z', 'lt'])
        d = pd.DataFrame(dict(eng=nll(t, ['z'], we), tab=nll(t, ['lt'], wt), mix=nll(t, ['z', 'lt'], wb))); tt = t.copy(); tt['mk'] = -np.log(tt.odds)
        ok = tt.groupby('race').odds.apply(lambda x: x.notna().all()); d['mkt'] = nll(tt, ['mk'], [1.0]).where(ok); d['date'] = t.groupby('race').date.first(); d['season'] = s; allr.append(d)
        print(f'{g} {s} 場 {len(d)} 引擎 {d.eng.mean():.4f} TabICL {d.tab.mean():.4f} 混合 {d["mix"].mean():.4f} 市場 {d.mkt.mean():.4f} 混合權重 {np.round(wb, 2)}')
    d = pd.concat(allr).dropna(subset=['eng'])
    for k in ('tab', 'mix'):
        x = (d.eng-d[k]).groupby(d.date).agg(['sum', 'count']).to_numpy(); i = rng.integers(0, len(x), (4000, len(x))); bs = x[i, 0].sum(1)/x[i, 1].sum(1)
        print(f'{g} {k} 對引擎 Δnll／場 {x[:,0].sum()/x[:,1].sum():+.4f} [{np.percentile(bs, 2.5):+.4f},{np.percentile(bs, 97.5):+.4f}]')
    m = d.dropna(); print(f'{g} 同市場差距：引擎 {(m.eng-m.mkt).mean():+.4f} → 混合 {(m["mix"]-m.mkt).mean():+.4f}（{len(m)} 場）')
