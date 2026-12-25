"""EXP-20261223-27/28/29/30：由封存 features.csv.gz 加賽前欄位。用法：make.py <features.csv.gz> <v2 base.jsonl> <hemi.csv> <輸出資料夾>
每條實驗自己一個資料夾，只有自己嗰組 z_ 欄；全部只用今仗日期之前嘅紀錄。只輸出 dev 日期。"""
import collections, gzip, json, re, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
from hkjc_racing_engine import run_style as RS  # noqa: E402
H = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/parsed/"; END = "2024-07-31"
SOUTH = {"澳洲", "紐西蘭", "南非", "巴西", "阿根廷", "智利"}
d = pd.read_csv(sys.argv[1]); out = Path(sys.argv[4]); assert d.date.min() >= "2020-09-01" and d.date.max() <= END
key = lambda dt, prs: (dt, frozenset((int(n), round(float(w), 3)) for n, w in prs))
ix = {key(r["date"], ((h["n"], h["raw"]) for h in r["horses"])): (r["race"], r["distance"]) for r in map(json.loads, open(sys.argv[2], encoding="utf-8"))}
meta = {k: ix[key(g.date.iloc[0], zip(g.n, g.raw))] for k, g in d.groupby("race")}
ids, hist = {}, collections.defaultdict(list)
for l in gzip.open(H + "sectionals.jsonl.gz", "rt"):
    r = json.loads(l)
    if r["date"] > END: continue
    fin = sum(str(h.get("finish", "")).split()[:1] != [] and str(h["finish"]).split()[0].isdigit() for h in r["horses"])
    for h in r["horses"]:
        if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
        q = RS.fraction((h.get("sections") or [{}])[0].get("pos"), fin)
        if q is not None: hist[h["horse_id"]].append([r["date"], q])
table = {"horses": {k: sorted(v) for k, v in hist.items()}}; org = dict(l.strip().split(",") for l in open(sys.argv[3]))
band = lambda x: 0 if x <= 1200 else (1 if x <= 1650 else 2); season = lambda s: int(s[:4]) - (int(s[5:7]) < 9)
ped, new, bw, ev = {}, {}, {}, []
for l in gzip.open(H + "horses.jsonl.gz", "rt"):
    r = json.loads(l); p = r["profile"]; i = r["horse_id"]; ped[i] = (p.get("父系"), p.get("外祖父")); new[i] = "新馬" in (p.get("進口類別") or "")
    for x in r["runs"]:
        t = x.get("date", "")
        if len(t) != 10: continue
        iso = f"{t[6:]}-{t[3:5]}-{t[:2]}"; q = re.match(r"\d+", str(x.get("pos", ""))); v = x.get("venue_track", "")
        if iso > END: continue
        if str(x.get("body_wt", "")).isdigit() and 700 <= int(x["body_wt"]) <= 1500: bw[i, iso] = int(x["body_wt"])
        if q and v[:2] in ("沙田", "跑馬") and str(x.get("distance", "")).isdigit(): ev.append((iso, i, band(int(x["distance"])), "全天候" in v, int(q[0]) <= 3))
age = lambda i, dt: season(dt) - int(i.split("_")[1]) + (3 if new.get(i) else 4)
ev.sort(); T = collections.defaultdict(lambda: [0, 0]); O = collections.defaultdict(lambda: [0, 0]); j = 0; Z = {}; K = 40
def tend(s, i, k):        # 後代喺該類減後代整體，再減全體同類差；扣走匹馬自己；向零收縮
    a, c, oa, oc = T[s, k], T[s, "all"], O[i, k], O[i, "all"]; na, nc = a[1] - oa[1], c[1] - oc[1]
    if na < 1 or nc < 1: return 0.0
    g, ga = T["*", k], T["*", "all"]; return (((a[0] - oa[0]) / na - g[0] / g[1]) - ((c[0] - oc[0]) / nc - ga[0] / ga[1])) * na / (na + K) * 100
for dt, day in sorted(d.groupby("date")):
    while j < len(ev) and ev[j][0] < dt:
        iso, i, b, awt, y = ev[j]; j += 1
        for k in ["all", ("b", b)] + (["awt"] if awt else []) + (["young"] if age(i, iso) <= 4 else []):
            for q in ((ped[i][0], k), (("d", ped[i][1]), k), ("*", k)): T[q][0] += y; T[q][1] += 1
            O[i, k][0] += y; O[i, k][1] += 1
    for x in day.itertuples():
        no, dist = meta[x.race]; i = ids.get((dt, int(no), int(x.n))); z = {}
        if i:
            w = bw.get((i, dt)); s0, s1 = ped[i][0], ("d", ped[i][1]); ga = T["*", "all"]; c, o = T[s0, "all"], O[i, "all"]; a = age(i, dt); st = RS.habitual(i, dt, table)
            z = {"w_bw": w if w else np.nan, "w_bw_short": (w - 1130) * float(np.clip((1800 - dist) / 600, 0, 1)) if w else np.nan,
                 "h_north": float(org[i] not in SOUTH), "h_age": a, "h_north_young": float(org[i] not in SOUTH and a <= 4), "h_month": (int(dt[5:7]) - 9) % 12,
                 "p_sire_all": ((c[0] - o[0]) / (c[1] - o[1]) - ga[0] / ga[1]) * (c[1] - o[1]) / (c[1] - o[1] + K) * 100 if c[1] > o[1] else 0.0,
                 "p_sire_dist": tend(s0, i, ("b", band(dist))), "p_dam_dist": tend(s1, i, ("b", band(dist))), "p_sire_awt": tend(s0, i, "awt") if x.x_awt else 0.0,
                 "p_sire_young": tend(s0, i, "young") if a <= 4 else 0.0,
                 "r_habit": st["habit"] if st else np.nan, "r_same": st["same"] / len(st["runs"]) if st else np.nan}
        Z[x.Index] = z
Z = pd.DataFrame.from_dict(Z, orient="index").reindex(d.index)
for name, pre in (("weight", "w_"), ("hemisphere", "h_"), ("pedigree", "p_"), ("runstyle", "r_")):
    e = pd.concat([d, Z[[c for c in Z if c.startswith(pre)]].add_prefix("z_")], axis=1); f = out / name; f.mkdir(parents=True, exist_ok=True); k = (len(e) + 2) // 3
    for i in range(3): e.iloc[i * k:(i + 1) * k].to_csv(f / f"features_{i}.csv", index=False)
    print(name, {c: (round(float(Z[c].notna().mean()), 3), round(float(Z[c].std()), 2)) for c in Z if c.startswith(pre)})
