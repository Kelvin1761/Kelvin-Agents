"""EXP-20270101-05：各彩池按市場機率／模型÷市場分組嘅平注回報（探索）。"""
import itertools, pickle, sys
from collections import defaultdict
import numpy as np
from scipy.optimize import minimize
R = pickle.load(open(sys.argv[1], "rb"))
E2, E3, START, CUT = .81, .65, "2021-09-01", "2022-08-01"   # 首季冇混合，只暖身
days = sorted({r["date"] for r in R}); by = defaultdict(list)
for r in R:
    r["lm"] = -np.log(np.array(r["sp"])); r["x"] = np.array(r["raw"]) / 10; r["x"] = r["x"] - r["x"].mean()
    r["w"] = r["pos"].index(1); by[r["date"]].append(r)
def sm(z):
    z = np.exp(z - z.max()); return z / z.sum()
def fit(tr, cols):
    def f(t):
        v, g = 0., np.zeros(len(cols))
        for r in tr:
            X = np.stack([r[c] for c in cols]); p = sm(t @ X); v -= np.log(p[r["w"]]); g -= X[:, r["w"]] - X @ p
        return v / len(tr), g / len(tr)
    return minimize(f, np.array([1. if c == "lm" else .8 for c in cols]), jac=True, method="BFGS").x
last = None
for j, d in enumerate(days):
    if d < START: continue
    if d[:7] != last:   # 逐月向前擬合
        last = d[:7]
        tr = [r for q in days[:j] for r in by[q]]
        T = {k: fit(tr, c) for k, c in (("m", ["lm"]), ("f", ["x"]), ("c", ["lm", "x"]))}
    for r in by[d]:
        r["pm"] = sm(T["m"][0] * r["lm"]); r["pf"] = sm(T["f"][0] * r["x"]); r["pc"] = sm(T["c"] @ np.stack([r["lm"], r["x"]])); r["p0"] = sm(r["lm"])
S = [r for r in R if "pm" in r]; U = sum(np.log(len(r["sp"])) for r in S)
print("場", len(S), "θ", {k: np.round(v, 3).tolist() for k, v in T.items()})
for k, n in (("pf", "模型"), ("p0", "市場原價"), ("pm", "市場校準"), ("pc", "合併")):
    print("R2", n, round(1 - sum(-np.log(r[k][r["w"]]) for r in S) / U, 4))
def harv(p):
    a, b = p ** E2, p ** E3; A, B = a.sum(), b.sum(); n = len(p); t = np.zeros((n, n, n))
    for i, j, k in itertools.permutations(range(n), 3):
        t[i, j, k] = p[i] * a[j] / (A - a[i]) * b[k] / (B - b[i] - b[j])
    return t
rows = defaultdict(list)   # pool -> (day, pm, pf, ret)
for r in S:
    M, F = harv(r["pm"]), harv(r["pf"]); n = len(r["sp"]); ix = range(n); D = r["div"] or {}
    num = r["n"]
    def put(pool, key, combos, prob):
        got = D.get(key)
        if not got: return
        sep = {}
        for q in got:
            k = tuple(q["combination"].replace("-", ",").split(",")); sep[k if key == "TCE" else tuple(sorted(k))] = q["dividend_hkd_per_10"] / 10
        for c in combos:
            k = tuple(num[i] for i in c); k = k if key == "TCE" else tuple(sorted(k))
            rows[pool].append((r["date"], prob(M, c), prob(F, c), sep.get(k, 0.)))
    def place(t, c): i = c[0]; return t[i].sum() + t[:, i].sum() + t[:, :, i].sum()
    def quin(t, c): i, j = c; return t[i, j].sum() + t[j, i].sum()
    def qpl(t, c): return sum(t[a, b].sum() + t[a, :, b].sum() + t[:, a, b].sum() for a, b in (c, c[::-1]))
    def trio(t, c): return sum(t[x] for x in itertools.permutations(c))
    put("獨贏", "WIN", [(i,) for i in ix], lambda t, c: t[c[0]].sum())
    put("位置", "PLA", [(i,) for i in ix], place); put("連贏", "QIN", list(itertools.combinations(ix, 2)), quin)
    put("位置Q", "QPL", list(itertools.combinations(ix, 2)), qpl); put("單T", "TRI", list(itertools.combinations(ix, 3)), trio)
    put("三重彩", "TCE", list(itertools.permutations(ix, 3)), lambda t, c: t[c])
rng = np.random.default_rng(20270101)
def roi(d, ret):
    if not len(ret): return "—"
    u, inv = np.unique(d, return_inverse=True); s = np.bincount(inv, ret); c = np.bincount(inv); ix = rng.integers(0, len(u), (2000, len(u)))
    b = s[ix].sum(1) / c[ix].sum(1) - 1
    return f"{len(ret):>7}注 中{(ret>0).mean():6.1%} {ret.mean()-1:+7.1%} [{np.percentile(b,2.5):+.1%},{np.percentile(b,97.5):+.1%}]"
for pool, v in rows.items():
    d = np.array([x[0] for x in v]); pm, pf, ret = (np.array([x[i] for x in v]) for i in (1, 2, 3)); late = d >= CUT
    print("\n##", pool)
    q = np.quantile(pm[~late], [0, .5, .75, .9, .97, .99, 1]); q[0], q[-1] = 0, 2
    for lo, hi in zip(q, q[1:]):
        m = (pm >= lo) & (pm < hi); print(f"市場機率 {lo:.3f}-{min(hi,1):.3f} 前段", roi(d[m & ~late], ret[m & ~late]), "| 後段", roi(d[m & late], ret[m & late]))
    top = pm >= q[3]; g = np.log(pf / pm)
    for lo, hi in ((-9, -.5), (-.5, 0), (0, .25), (.25, .5), (.5, 9)):
        m = top & (g >= lo) & (g < hi); print(f"高機率一成 模型÷市場 {np.exp(lo):.2f}-{min(np.exp(hi),99):.2f} 前段", roi(d[m & ~late], ret[m & ~late]), "| 後段", roi(d[m & late], ret[m & late]))
