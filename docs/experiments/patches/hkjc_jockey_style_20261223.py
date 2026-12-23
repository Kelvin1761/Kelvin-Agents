"""EXP-20261223-20：騎師 × 馬匹慣性跑法。`design`：只睇 2020/21 估真差異；`run <輸出>`：預先登記候選。"""
import collections, gzip, json, sys
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
from hkjc_racing_engine import run_style as RS  # noqa: E402
A = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"; H = A + "hkjc-history/parsed/"; K = 100.0
season = lambda d: int(d[:4]) - (int(d[5:7]) < 9)
rows = [json.loads(l) for l in open(A + "scratch/hkjc-surface-credit-20261222/postblend/current.jsonl")]
ids, hist, jk = {}, collections.defaultdict(list), {}
for l in gzip.open(H + "sectionals.jsonl.gz", "rt"):
    r = json.loads(l); fin = [h for h in r["horses"] if str(h.get("finish", "")).split()[:1] and str(h["finish"]).split()[0].isdigit()]
    for h in r["horses"]:
        if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
        q = RS.fraction((h.get("sections") or [{}])[0].get("pos"), len(fin))
        if q is not None: hist[h["horse_id"]].append([r["date"], q])
for l in gzip.open(H + "horses.jsonl.gz", "rt"):
    r = json.loads(l)
    for x in r["runs"]:
        d = x.get("date", "")
        if len(d) == 10 and x.get("jockey"): jk[r["horse_id"], f"{d[6:]}-{d[3:5]}-{d[:2]}"] = x["jockey"].strip()
table = {"horses": {k: sorted(v) for k, v in hist.items()}}
def prep(r):
    hs = r["horses"]; ran = [i for i, h in enumerate(hs) if h["pos"]]; n = len(ran); m = np.mean([hs[i]["raw"] for i in ran]) if ran else 0
    out = []
    for h in hs:
        hid = ids.get((r["date"], int(r["race"]), int(h["n"]))); s = RS.habitual(hid, r["date"], table) if hid else None
        out.append([h["raw"] - m, np.log(3 / (n - 3)) if n > 3 else 0.0, jk.get((hid, r["date"])), s["code"] if s else None, h["pos"], n > 3])
    return out
P = [prep(r) for r in rows]
def fit(a, k):
    def f(t):
        z = t[0] + a[:, :k] @ t[1:]; p = 1 / (1 + np.exp(-z)); g = p - a[:, -1]
        return np.mean(np.logaddexp(0, z) - a[:, -1] * z), np.r_[g.mean(), (g[:, None] * a[:, :k]).mean(0)]
    t = minimize(f, np.r_[0, .1, 1, np.zeros(k - 2)], jac=True); assert np.isfinite(t.x).all() and t.x[1] > .01; return t.x
use = lambda h: h[4] and h[5]
base = {}
for s in (2020, 2021, 2022, 2023):      # 殘差用嘅基本機率：只用之前季度（第一季用自己，只供歷史）
    base[s] = fit(np.array([[h[0], h[1], h[4] <= 3] for r, q in zip(rows, P) if (season(r["date"]) < s or s == 2020 == season(r["date"])) for h in q if use(h)], float), 2)
def resid(r, h):
    t = base[season(r["date"])]; return float(h[4] <= 3) - 1 / (1 + np.exp(-(t[0] + t[1] * h[0] + t[2] * h[1])))
if sys.argv[1] == "design":
    c = collections.defaultdict(list); miss = tot = 0
    for r, q in zip(rows, P):
        if season(r["date"]) != 2020: continue
        for h in q:
            tot += 1; miss += not (h[2] and h[3])
            if use(h) and h[2] and h[3]: c[h[2], h[3]].append(resid(r, h))
    J = {j: np.mean(np.concatenate([v for (a, _), v in c.items() if a == j])) for j in {k[0] for k in c}}
    num = den = 0
    for (j, s), v in c.items():
        if len(v) >= 30: v = np.array(v); num += len(v) * ((v.mean() - J[j]) ** 2 - v.var() / len(v) * (1 - len(v) / sum(len(u) for (a, _), u in c.items() if a == j))); den += len(v)
    print("2020/21 匹次", tot, "冇騎師或者跑法未明", miss, "｜格數(>=30)", sum(len(v) >= 30 for v in c.values()), "｜騎師×跑法真差異 SD(pp)", round(np.sign(num) * abs(num / den) ** .5 * 100, 2)); sys.exit()
tj, tc = collections.defaultdict(lambda: [0.0, 0]), collections.defaultdict(lambda: [0.0, 0]); X = [None] * len(rows); days = collections.defaultdict(list)
for i, r in enumerate(rows): days[r["date"]].append(i)
for d in sorted(days):      # 同日賽事只用之前賽日
    for i in days[d]:
        X[i] = np.array([(tc[h[2], h[3]][0] / tc[h[2], h[3]][1] - tj[h[2]][0] / tj[h[2]][1]) * 100 * tc[h[2], h[3]][1] / (tc[h[2], h[3]][1] + K) if h[2] and h[3] and tc[h[2], h[3]][1] else 0.0 for h in P[i]])
    for i in days[d]:
        for h in P[i]:
            if use(h) and h[2] and h[3]:
                e = resid(rows[i], h)
                for t in (tj[h[2]], tc[h[2], h[3]]): t[0] += e; t[1] += 1
beta = {}
for s in (2021, 2022, 2023):
    # β 用之前季度；2021/22 用 2020/21
    t = fit(np.array([[h[0], h[1], x, h[4] <= 3] for r, q, xx in zip(rows, P, X) if season(r["date"]) < s for h, x in zip(q, xx) if use(h)], float), 3)
    beta[s] = float(np.clip(t[3] / t[1], -5, 5)); print(s, "β", round(beta[s], 3), "x SD", round(float(np.std(np.concatenate([x for r, x in zip(rows, X) if season(r["date"]) == s]))), 3))
with open(sys.argv[2], "w", encoding="utf-8") as f:
    for r, x in zip(rows, X):
        e = beta.get(season(r["date"]), 0.0) * x; e = e - e.mean(); o = {n: i for i, n in enumerate(r["picks"])}
        hs = [{**h, "raw": round(h["raw"] + float(v), 6)} for h, v in zip(r["horses"], e)]
        f.write(json.dumps({**r, "horses": hs, "picks": [h["n"] for h in sorted(hs, key=lambda h: (-h["raw"], o.get(h["n"], 99)))]}, ensure_ascii=False) + "\n")
