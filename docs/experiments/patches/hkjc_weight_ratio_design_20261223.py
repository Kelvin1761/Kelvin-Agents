"""EXP-20261223-26 設計：負磅÷體重，扣走體重×路程之後仲有冇嘢。只睇 2020/21（唔入判決嗰季）。"""
import gzip, json
import numpy as np
from scipy.optimize import minimize
A = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"; ids, W, L = {}, {}, []
for l in gzip.open(A + "hkjc-history/parsed/sectionals.jsonl.gz", "rt"):
    r = json.loads(l)
    for h in r["horses"]:
        if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
for l in gzip.open(A + "hkjc-history/parsed/horses.jsonl.gz", "rt"):
    r = json.loads(l)
    for x in r["runs"]:
        d = x.get("date", "")
        if len(d) == 10 and str(x.get("body_wt", "")).isdigit() and str(x.get("actual_wt", "")).isdigit(): W[r["horse_id"], f"{d[6:]}-{d[3:5]}-{d[:2]}"] = (int(x["body_wt"]), int(x["actual_wt"]))
for l in open(A + "scratch/hkjc-surface-credit-20261222/postblend/current.jsonl"):
    r = json.loads(l)
    if not "2020-09-01" <= r["date"] <= "2021-07-31": continue
    hs = [h for h in r["horses"] if h["pos"]]; w = [W.get((ids.get((r["date"], r["race"], int(h["n"]))), r["date"])) for h in hs]; n = len(hs)
    if n < 4 or None in w: continue
    raw, b, c = np.array([h["raw"] for h in hs]), *np.array(w, float).T; q = c / b * 100; s = np.clip((1800 - r["distance"]) / 600, 0, 1)
    L.append((r["date"], np.c_[np.ones(n), raw - raw.mean(), np.full(n, np.log(3 / (n - 3))), q - q.mean(), (b - b.mean()) / 100 * s, (b - b.mean()) / 100, c - c.mean()], np.array([h["pos"] <= 3 for h in hs], float)))
def fit(D, cols):
    X = np.concatenate([d[1][:, cols] for d in D]); y = np.concatenate([d[2] for d in D])
    def f(t):
        z = X @ t; p = 1 / (1 + np.exp(-z)); return np.mean(np.logaddexp(0, z) - y * z), X.T @ (p - y) / len(y)
    return minimize(f, np.zeros(len(cols)), jac=True).x[3]
days = sorted({d[0] for d in L}); by = {d: [x for x in L if x[0] == d] for d in days}; rng = np.random.default_rng(0); sd = np.concatenate([d[1][:, 3] for d in L]).std()
print("匹次", sum(len(d[2]) for d in L), "比率場內 SD", round(sd, 3), "同體重相關", round(np.corrcoef(np.concatenate([d[1][:, 3] for d in L]), np.concatenate([d[1][:, 5] for d in L]))[0, 1], 2))
for nm, c in (("單獨", [0, 1, 2, 3]), ("扣走體重×路程", [0, 1, 2, 3, 4]), ("扣走體重同負磅本身", [0, 1, 2, 3, 5, 6])):
    v = fit(L, c); bs = [fit([x for d in rng.choice(days, len(days)) for x in by[d]], c) for _ in range(300)]; print(nm, "每 1 SD 入三甲 pp", round(v * sd * 19, 2), (np.percentile(bs, [2.5, 97.5]) * sd * 19).round(2))
