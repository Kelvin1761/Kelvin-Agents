"""EXP-20261223-23 描述：性別殘差（檔案係現時性別，後閹馬會倒灌，只描述）。"""
import gzip, json, collections
import numpy as np
from scipy.optimize import minimize
A = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"; sx, ids, L = {}, {}, []
for l in gzip.open(A + "hkjc-history/parsed/horses.jsonl.gz", "rt"):
    r = json.loads(l); sx[r["horse_id"]] = (r["profile"].get("毛色 / 性別") or "?").split("/")[-1].strip()
for l in gzip.open(A + "hkjc-history/parsed/sectionals.jsonl.gz", "rt"):
    r = json.loads(l)
    for h in r["horses"]:
        if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
for l in open(A + "scratch/hkjc-surface-credit-20261222/postblend/current.jsonl"):
    r = json.loads(l); hs = [h for h in r["horses"] if h["pos"]]; n = len(hs); m = np.mean([h["raw"] for h in hs])
    if n > 3: L += [(h["raw"] - m, np.log(3 / (n - 3)), h["pos"] <= 3, ids.get((r["date"], r["race"], int(h["n"])))) for h in hs]
d = np.array([x[:3] for x in L], float); H = np.array([x[3] or "?" for x in L]); X = np.c_[np.ones(len(d)), d[:, :2]]
t = minimize(lambda t: np.mean(np.logaddexp(0, X @ t) - d[:, 2] * (X @ t)), [0, .1, 1]).x; e = (d[:, 2] - 1 / (1 + np.exp(-(X @ t)))) * 100
rng = np.random.default_rng(0); S = np.array([sx.get(h, "?") for h in H])
for s in ("閹", "雄", "雌"):
    m = S == s; g = collections.defaultdict(list); [g[h].append(v) for h, v in zip(H[m], e[m])]; q = np.array([(sum(v), len(v)) for v in g.values()])
    b = np.array([q[rng.integers(0, len(q), len(q))].sum(0) for _ in range(1000)]); print(s, "匹次", m.sum(), "馬", len(q), f"殘差 {e[m].mean():+.1f}pp", np.percentile(b[:, 0] / b[:, 1], [2.5, 97.5]).round(1).tolist())
