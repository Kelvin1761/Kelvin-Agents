"""EXP-20261223-22 預先登記候選。用法：python3 本檔 <輸出.jsonl>"""
import gzip, json, collections, re, sys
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
tot = [collections.defaultdict(lambda: [0, 0]) for _ in range(2)]; own = collections.defaultdict(lambda: [0, 0]); i = 0; L = []; XS = []; season = lambda d: int(d[:4]) - (int(d[5:7]) < 9); miss = n0 = 0; K = 40
base = collections.defaultdict(lambda: [0, 0])
for r in rows:
    while i < len(ev) and ev[i][0] < r["date"]:       # 嚴格早過今日
        _, hid, b, y = ev[i]; i += 1; base[b][0] += y; base[b][1] += 1
        own[hid, b][0] += y; own[hid, b][1] += 1; own[hid][0] += y; own[hid][1] += 1
        for t, s in zip(tot, ped[hid][:2]):
            for k in ((s, b), s): t[k][0] += y; t[k][1] += 1
    hs = [h for h in r["horses"] if h["pos"]]; n = len(hs); m = np.mean([h["raw"] for h in hs]); b = band(int(r["distance"])); XR = []
    for h in r["horses"]:
        hid = ids.get((r["date"], r["race"], int(h["n"]))); n0 += 1
        if not hid or not ped.get(hid, (None,))[0]: miss += 1; XR.append(0.0); continue
        x = []
        for t, s in zip(tot, ped[hid][:2]):           # 扣走匹馬自己；傾向 = 該路程段 − 該血統整體，再扣路程段平均
            a, c = t[s, b], t[s]; o1, o = own[hid, b], own[hid]; nb, nt = a[1] - o1[1], c[1] - o[1]
            ob = base[b][0] / max(1, base[b][1]); oa = sum(v[0] for v in base.values()) / max(1, sum(v[1] for v in base.values()))
            x.append((((a[0] - o1[0]) / nb - ob) - ((c[0] - o[0]) / nt - oa)) * nb / (nb + K) * 100 if nb and nt else 0.0)
        pr = [d for q, d in prev[hid] if q < r["date"]]; newd = not pr or int(r["distance"]) - max(pr) >= 200
        v = x[0] if newd else 0.0; XR.append(v)
        if h["pos"] and n >= 4: L.append((season(r["date"]), h["raw"] - m, np.log(3 / (n - 3)), v, h["pos"] <= 3))
    XS.append(np.array(XR))
D = np.array(L, float); beta = {}
for s in (2021, 2022, 2023):
    a = D[D[:, 0] < s]; X = np.c_[np.ones(len(a)), a[:, 1:4]]; y = a[:, 4]
    def f(t):
        z = X @ t; p = 1 / (1 + np.exp(-z)); return np.mean(np.logaddexp(0, z) - y * z), X.T @ (p - y) / len(y)
    t = minimize(f, [0, .1, 1, 0], jac=True).x; assert np.isfinite(t).all() and t[1] > .01
    beta[s] = float(np.clip(t[3] / t[1], -2, 2)); print(s, "β", round(beta[s], 4))
print("缺血統", miss, "/", n0, "有值佔", round(float(np.mean(np.concatenate(XS) != 0)), 3))
with open(sys.argv[1], "w", encoding="utf-8") as g:
    for r, x in zip(rows, XS):
        e = beta.get(season(r["date"]), 0.0) * x; e = e - e.mean(); o = {q: k for k, q in enumerate(r["picks"])}
        hs = [{**h, "raw": round(h["raw"] + float(v), 6)} for h, v in zip(r["horses"], e)]
        g.write(json.dumps({**r, "horses": hs, "picks": [h["n"] for h in sorted(hs, key=lambda h: (-h["raw"], o.get(h["n"], 99)))]}, ensure_ascii=False) + "\n")
