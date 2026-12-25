"""EXP-20261223-22 設計：父系／外祖父 × 路程段（只計賽日前後代香港成績），只睇 2020/21。"""
import gzip, json, collections, re
import numpy as np
from scipy.optimize import minimize
A = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"; band = lambda d: 0 if d <= 1200 else (1 if d <= 1650 else 2)
ped, ev, prev = {}, [], collections.defaultdict(list)
for l in gzip.open(A + "hkjc-history/parsed/horses.jsonl.gz", "rt"):
    r = json.loads(l); p = r["profile"]; ped[r["horse_id"]] = (p.get("父系"), p.get("外祖父"), p.get("母系"))
    for x in r["runs"]:
        d = x.get("date", ""); q = re.match(r"\d+", str(x.get("pos", "")))
        if len(d) == 10 and x.get("venue_track", "")[:2] in ("沙田", "跑馬") and str(x.get("distance", "")).isdigit() and q:
            iso = f"{d[6:]}-{d[3:5]}-{d[:2]}"; ev.append((iso, r["horse_id"], band(int(x["distance"])), int(q[0]) <= 3)); prev[r["horse_id"]].append((iso, int(x["distance"])))
ev.sort(); ids = {}
for l in gzip.open(A + "hkjc-history/parsed/sectionals.jsonl.gz", "rt"):
    r = json.loads(l)
    for h in r["horses"]:
        if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
rows = sorted((json.loads(l) for l in open(A + "scratch/hkjc-surface-credit-20261222/postblend/current.jsonl")), key=lambda r: r["date"])
tot = [collections.defaultdict(lambda: [0, 0]) for _ in range(2)]; own = collections.defaultdict(lambda: [0, 0]); i = 0; L = []; miss = n0 = 0; K = 40
base = collections.defaultdict(lambda: [0, 0])
for r in rows:
    while i < len(ev) and ev[i][0] < r["date"]:       # 嚴格早過今日
        _, hid, b, y = ev[i]; i += 1; base[b][0] += y; base[b][1] += 1
        own[hid, b][0] += y; own[hid, b][1] += 1; own[hid][0] += y; own[hid][1] += 1
        for t, s in zip(tot, ped[hid][:2]):
            for k in ((s, b), s): t[k][0] += y; t[k][1] += 1
    if r["date"] >= "2021-08-01": break
    hs = [h for h in r["horses"] if h["pos"]]; n = len(hs); m = np.mean([h["raw"] for h in hs]); b = band(int(r["distance"]))
    if n < 4: continue
    for h in hs:
        hid = ids.get((r["date"], r["race"], int(h["n"]))); n0 += 1
        if not hid or not ped.get(hid, (None,))[0]: miss += 1; continue
        x = []
        for t, s in zip(tot, ped[hid][:2]):           # 扣走匹馬自己；傾向 = 該路程段 − 該血統整體，再扣路程段平均
            a, c = t[s, b], t[s]; o1, o = own[hid, b], own[hid]; nb, nt = a[1] - o1[1], c[1] - o[1]
            ob = base[b][0] / max(1, base[b][1]); oa = sum(v[0] for v in base.values()) / max(1, sum(v[1] for v in base.values()))
            x.append((((a[0] - o1[0]) / nb - ob) - ((c[0] - o[0]) / nt - oa)) * nb / (nb + K) * 100 if nb and nt else 0.0)
        pr = [d for q, d in prev[hid] if q < r["date"]]; newd = not pr or int(r["distance"]) - max(pr) >= 200
        L.append((r["date"], h["raw"] - m, np.log(3 / (n - 3)), *x, h["pos"] <= 3, newd))
D = np.array([l[1:] for l in L], float); day = np.array([l[0] for l in L]); by = [np.flatnonzero(day == d) for d in sorted(set(day))]
print("2020/21 匹次", n0, "冇血統", miss, "｜初出或者未跑過咁長佔", round(D[:, 5].mean(), 3))
def fit(a, j):
    X = np.c_[np.ones(len(a)), a[:, 0], a[:, 1], a[:, j]]; y = a[:, 4]
    def f(t):
        z = X @ t; p = 1 / (1 + np.exp(-z)); return np.mean(np.logaddexp(0, z) - y * z), X.T @ (p - y) / len(y)
    return minimize(f, [0, .1, 1, 0], jac=True).x[3]
rng = np.random.default_rng(0)
for nm, j in (("父系", 2), ("外祖父", 3)):
    for sn, m in (("全部", np.ones(len(D), bool)), ("初出／未跑過咁長", D[:, 5] == 1)):
        c = fit(D[m], j); bs = [fit(q[q[:, 5] == 1] if sn != "全部" else q, j) for q in (D[np.concatenate([by[z] for z in rng.integers(0, len(by), len(by))])] for _ in range(300))]
        sd = D[m, j].std(); s = 19 * sd; print(nm, sn, int(m.sum()), "x SD", round(sd, 2), "｜每 1 SD 入三甲 pp", round(c * s, 2), (np.percentile(bs, [2.5, 97.5]) * s).round(2))
