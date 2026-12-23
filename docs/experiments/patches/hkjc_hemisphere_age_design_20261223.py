"""EXP-20261223-21 設計：南北半球 × 年輕馬 × 季內月份，只睇 2020/21（唔入判決嗰季）。出生地檔由原始馬匹頁補齊。"""
import gzip, json, collections
import numpy as np
from scipy.optimize import minimize
A = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"; org = dict(l.strip().split(",") for l in open(A + "scratch/hkjc-bodyweight-20261223/hemi.csv"))
S = {"澳洲", "紐西蘭", "南非", "巴西", "阿根廷", "智利"}; imp = {}
for l in gzip.open(A + "hkjc-history/parsed/horses.jsonl.gz", "rt"):
    r = json.loads(l); imp[r["horse_id"]] = "新馬" in (r["profile"].get("進口類別") or "")
ids = {}
for l in gzip.open(A + "hkjc-history/parsed/sectionals.jsonl.gz", "rt"):
    r = json.loads(l)
    for h in r["horses"]:
        if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
L = []; cov = collections.Counter()
for l in open(A + "scratch/hkjc-surface-credit-20261222/postblend/current.jsonl"):
    r = json.loads(l); y, mo = int(r["date"][:4]), int(r["date"][5:7]); hs = [h for h in r["horses"] if h["pos"]]; n = len(hs); m = np.mean([h["raw"] for h in hs])
    for h in hs:
        hid = ids.get((r["date"], r["race"], int(h["n"])))
        if not hid or n < 4: continue
        sea = y - (mo < 9); age = sea - int(hid.split("_")[1]) + (3 if imp.get(hid) else 4)   # 推算馬齡（同 EXP-20261119-01）
        north = org[hid] not in S; young = age <= 4; late = 2 <= mo <= 8
        cov["all"] += 1; cov["北"] += north; cov["年輕"] += young; cov["北年輕"] += north and young
        if sea == 2020: L.append((r["date"], h["raw"] - m, np.log(3 / (n - 3)), h["pos"] <= 3, north, young, late))
print("四季覆蓋", {k: round(v / cov["all"], 3) for k, v in cov.items()})
d = np.array([x[1:] for x in L], float); day = np.array([x[0] for x in L])
f = lambda t: np.mean(np.logaddexp(0, t[0] + t[1] * d[:, 0] + t[2] * d[:, 1]) - d[:, 2] * (t[0] + t[1] * d[:, 0] + t[2] * d[:, 1]))
t = minimize(f, [0, .1, 1]).x; e = (d[:, 2] - 1 / (1 + np.exp(-(t[0] + t[1] * d[:, 0] + t[2] * d[:, 1])))) * 100
rng = np.random.default_rng(0); days = sorted(set(day))
def ci(m):
    q = np.array([[e[m & (day == x)].sum(), (m & (day == x)).sum()] for x in days]); b = q[rng.integers(0, len(q), (2000, len(q)))].sum(1); z = np.percentile(b[:, 0] / b[:, 1], [2.5, 97.5])
    return f"{int(m.sum())} 匹次 殘差 {e[m].mean():+.1f} [{z[0]:+.1f},{z[1]:+.1f}]"
N, Y, T = (d[:, i] == 1 for i in (3, 4, 5))
for nm, a in (("北", N), ("南", ~N)):
    for ym, b in (("年輕≤4", Y), ("成熟≥5", ~Y)):
        for tm, c in (("上半季9–1月", ~T), ("下半季2–8月", T)): print(nm, ym, tm, ci(a & b & c))
