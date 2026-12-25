# ruff: noqa: F821 -- 存檔片段：接住 hkjc_jockey_style_20261223.py 嘅變數跑
"""EXP-20261223-20 描述：騎師×跑法偏差前後兩季有冇延續（唔係判決）。"""
import collections, sys
from pathlib import Path
import numpy as np
sys.argv = ["x", "none"]; src = (Path(__file__).parent / "hkjc_jockey_style_20261223.py").read_text(encoding="utf-8").replace("Path(__file__).resolve().parents[3]", "Path.cwd()")
exec(src.split('if sys.argv[1] == "design":')[0])
c = [collections.defaultdict(list), collections.defaultdict(list)]
for r, q in zip(rows, P):
    for h in q:
        if use(h) and h[2] and h[3]: c[season(r["date"]) >= 2022][h[2], h[3]].append(resid(r, h) * 100)
def dev(d):
    J = {j: np.mean(np.concatenate([v for (a, _), v in d.items() if a == j])) for j in {k[0] for k in d}}
    return {k: (np.mean(v) - J[k[0]], len(v)) for k, v in d.items()}
a, b = map(dev, c); ks = [k for k in a if k in b and min(a[k][1], b[k][1]) >= 80]; x, y = (np.array([d[k][0] for k in ks]) for d in (a, b)); w = np.array([min(a[k][1], b[k][1]) for k in ks], float)
cor = lambda i: np.cov(x[i], y[i], aweights=w[i])[0, 1] / np.sqrt(np.cov(x[i], aweights=w[i]) * np.cov(y[i], aweights=w[i]))
js = sorted({k[0] for k in ks}); at = {j: [i for i, k in enumerate(ks) if k[0] == j] for j in js}; rng = np.random.default_rng(0)
bs = [cor(np.concatenate([at[js[z]] for z in rng.integers(0, len(js), len(js))])) for _ in range(2000)]
print("騎師", len(js), "格", len(ks), "前兩季對後兩季相關", round(float(cor(np.arange(len(ks)))), 2), np.percentile(bs, [2.5, 97.5]).round(2))
print("放頭減後上（pp，前兩季 / 後兩季，匹次）")
for j in js:
    if all((j, s) in ks for s in "FB"): print(j, [round(d[j, "F"][0] - d[j, "B"][0], 1) for d in (a, b)], [(d[j, "F"][1], d[j, "B"][1]) for d in (a, b)])
