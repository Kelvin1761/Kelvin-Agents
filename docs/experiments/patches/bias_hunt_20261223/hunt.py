"""EXP-20261223-21 遠端／本機都行到：hunt.py <in_dir> <out.json> [null 次數]。見協議。"""
import json, sys, time
from itertools import combinations
from pathlib import Path
import lightgbm as lgb, numpy as np, pandas as pd
from scipy.stats import norm
from sklearn.linear_model import LogisticRegression
inp, outp = Path(sys.argv[1]), Path(sys.argv[2]); NULL = int(sys.argv[3]) if len(sys.argv) > 3 else 100
lg = lambda p: np.log(np.clip(p, 1e-4, 1 - 1e-4) / (1 - np.clip(p, 1e-4, 1 - 1e-4))); sg = lambda z: 1 / (1 + np.exp(-z)); ll = lambda y, z: np.logaddexp(0, z) - y * z
PAR = dict(objective="binary", learning_rate=.03, num_leaves=8, min_data_in_leaf=200, lambda_l2=10, feature_fraction=.5, bagging_fraction=.8, bagging_freq=1, verbosity=-1, seed=20261223, deterministic=True, force_row_wise=True)
def holm(p):
    o = np.argsort(p); m = len(p); q = np.empty(m); r = 0
    for i, j in enumerate(o): r = max(r, min(1, p[j] * (m - i))); q[j] = r
    return q
def bh(p):
    p = np.asarray(p); o = np.argsort(p)[::-1]; m = len(p); q = np.empty(m); r = 1
    for i, j in enumerate(o): r = min(r, p[j] * m / (m - i)); q[j] = r
    return q
def oof(X, y, B, day, folds, imp=None):
    z0, z1 = np.full(len(y), np.nan), np.full(len(y), np.nan)
    for a, b in folds:
        tr, te = day < a, (day >= a) & (day < b); m = LogisticRegression(C=1e6, max_iter=5000).fit(B[tr], y[tr]); zt, ze = m.decision_function(B[tr]), m.decision_function(B[te])
        g = lgb.train(PAR, lgb.Dataset(X[tr], y[tr], init_score=zt), 150); z0[te], z1[te] = ze, ze + g.predict(X[te], raw_score=True)
        if imp is not None: imp += g.feature_importance("gain")
    return z0, z1
def test(r, day, n_boot=2000):   # 賽日 cluster
    d = pd.DataFrame(dict(d=day, r=r)).groupby("d").r.agg(["sum", "size"]).to_numpy(); rng = np.random.default_rng(1); ix = rng.integers(0, len(d), (n_boot, len(d))); bs = d[ix, 0].sum(1) / d[ix, 1].sum(1)
    return float(r.mean()), [float(v) for v in np.quantile(bs, [.025, .975])], float(bs.std())
def seg(mask, r, day):
    rr, dd = r[mask], day[mask]; m = rr.mean(); s = pd.Series(rr - m).groupby(dd).sum(); k = len(s); se = np.sqrt((s ** 2).sum() * k / max(k - 1, 1)) / len(rr); return m, se, k
res = {}
for f in sorted(inp.glob("*.csv.gz")):
    t0 = time.time(); name = f.name.split(".")[0]; d = pd.read_csv(f); y = d.y.to_numpy(float); day = d.day.to_numpy(); B = d[["b1", "b2"]].to_numpy() if "b2" in d else lg(d[["b1"]].to_numpy())
    F = d.drop(columns=["day", "unit", "y"]); cats = {}
    for c in F.columns:
        if F[c].dtype == object or F[c].dtype == bool: F[c] = F[c].astype("category"); cats[c] = list(F[c].cat.categories); F[c] = F[c].cat.codes
    X = F.to_numpy(float); D = day.max(); st = int(D * .4) + 1; ed = np.linspace(st, D + 1, 7).round().astype(int); folds = list(zip(ed[:-1], ed[1:])); imp = np.zeros(X.shape[1])
    z0, z1 = oof(X, y, B, day, folds, imp); ok = np.isfinite(z0); dl = ll(y, z1)[ok] - ll(y, z0)[ok]; m, ci, sd = test(dl, day[ok])
    unit = d.unit.to_numpy() if "b2" in d else day; nul = []
    for i in range(NULL):
        rng = np.random.default_rng([7, i]); o = np.lexsort((rng.random(len(y)), unit)); base = np.argsort(unit, kind="stable"); perm = np.empty(len(y), int); perm[base] = o
        a, b = oof(X[perm], y, B, day, folds); nul.append(float((ll(y, b)[ok] - ll(y, a)[ok]).mean()))
    r = y - sg(z0); mid = ed[3]; di, co = ok & (day < mid), ok & (day >= mid); cand = []
    def bins(j, q):
        v = X[:, j]; c = F.columns[j]
        if c in cats: return {f"{c}={cats[c][k]}": v == k for k in range(len(cats[c]))}
        e = np.unique(np.nanquantile(v[di], np.linspace(0, 1, q + 1)[1:-1])); g = {f"{c} {'<' + format(e[0], '.4g') if k == 0 else '≥' + format(e[k-1], '.4g') + ('' if k == len(e) else ' <' + format(e[k], '.4g'))}": np.where(np.isnan(v), -1, np.searchsorted(e, v, side="right")) == k for k in range(len(e) + 1)}
        if np.isnan(v).any(): g[f"{c} 缺"] = np.isnan(v)
        return g
    G = {k: v for j in range(X.shape[1]) for k, v in bins(j, 5).items()}
    top = np.argsort(-imp)[:10]; T = {j: bins(j, 3) for j in top}
    for a, b in combinations(top, 2): G.update({f"{k1} ＋ {k2}": v1 & v2 for k1, v1 in T[a].items() for k2, v2 in T[b].items()})
    for k, v in G.items():
        if (v & di).sum() >= 200 and (v & co).sum() >= 100:
            a = seg(v & di, r, day)
            if a[2] >= 5 and a[1] > 0: cand.append((k, v, a))
    q = bh([2 * norm.sf(abs(c[2][0] / c[2][1])) for c in cand]) if cand else []; sel = [c for c, u in zip(cand, q) if u < .05]; conf = [seg(c[1] & co, r, day) for c in sel]
    pc = holm(np.array([norm.sf(np.sign(c[2][0]) * e[0] / e[1]) for c, e in zip(sel, conf)])) if sel else []
    segs = [dict(seg=c[0], n=[int((c[1] & di).sum()), int((c[1] & co).sum())], disc=round(100 * c[2][0], 2), conf=round(100 * e[0], 2), conf_se=round(100 * e[1], 2), p_holm=round(float(p), 4)) for c, e, p in zip(sel, conf, pc)]
    cal = [dict(lo=lo, n=int(((sg(z0) >= lo) & (sg(z0) < lo + .1) & ok).sum()), p=round(float(sg(z0)[(sg(z0) >= lo) & (sg(z0) < lo + .1) & ok].mean()), 3), hit=round(float(y[(sg(z0) >= lo) & (sg(z0) < lo + .1) & ok].mean()), 3)) for lo in np.arange(0, 1, .1).round(1) if ((sg(z0) >= lo) & (sg(z0) < lo + .1) & ok).any()]
    raw = None if "b2" in d else round(float((ll(y, lg(d.b1.to_numpy()))[ok] - ll(y, z0)[ok]).mean()), 5)
    res[name] = dict(rows=len(y), oof=int(ok.sum()), days=int(len(set(day[ok]))), base_ll=float(ll(y, z0)[ok].mean()), dll=m, ci=ci, p=float(norm.cdf(m / sd)), null_better=float(np.mean([m < v for v in nul])) if nul else None, raw_minus_recal=raw, tested=len(cand), selected=len(sel), confirmed=[s for s in segs if s["p_holm"] < .05], same_sign=int(sum(s["disc"] * s["conf"] > 0 for s in segs)), segs=sorted(segs, key=lambda s: s["p_holm"])[:40], top=[F.columns[j] for j in top], cal=cal, sec=round(time.time() - t0))
    print(name, {k: v for k, v in res[name].items() if k not in ("segs", "cal")}, flush=True); outp.write_text(json.dumps(res, ensure_ascii=False, indent=1))
ks = list(res); h = holm(np.array([res[k]["p"] for k in ks]))
for k, v in zip(ks, h): res[k]["holm"] = float(v); res[k]["PASS"] = bool(res[k]["ci"][1] < 0 and v < .05 and (res[k]["null_better"] or 0) >= .95)
outp.write_text(json.dumps(res, ensure_ascii=False, indent=1)); print({k: (res[k]["PASS"], round(res[k]["holm"], 4)) for k in ks}); print("DONE")
