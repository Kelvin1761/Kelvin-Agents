"""EXP-20261223-33 起：由封存 features.csv.gz 加賽前欄位，每條實驗一個資料夾、只有自己嗰組 z_ 欄。
用法：make.py <features.csv.gz> <v2 base.jsonl> <flags.py 輸出> <輸出資料夾>
全部統計只用今仗日期之前嘅賽事（同日全部排除）；冇賠率；只輸出 dev 日期。"""
import collections, gzip, json, re, sys
from datetime import date
from pathlib import Path
import numpy as np, pandas as pd
H = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/parsed/"; END = "2024-07-31"; K = 40
d = pd.read_csv(sys.argv[1]); out = Path(sys.argv[4]); assert d.date.min() >= "2020-09-01" and d.date.max() <= END
key = lambda dt, prs: (dt, frozenset((int(n), round(float(w), 3)) for n, w in prs))
ix = {key(r["date"], ((h["n"], h["raw"]) for h in r["horses"])): r["race"] for r in map(json.loads, open(sys.argv[2], encoding="utf-8")) if "horses" in r}
meta = {k: ix[key(g.date.iloc[0], zip(g.n, g.raw))] for k, g in d.groupby("race")}
acts = {(r["date"], int(r["race"]), int(r["n"])): r["flags"] for r in map(json.loads, open(sys.argv[3], encoding="utf-8"))}
ids = {}
for l in gzip.open(H + "sectionals.jsonl.gz", "rt"):
    r = json.loads(l)
    if r["date"] <= END:
        for h in r["horses"]:
            if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
place = {(dt, i): (no, n) for (dt, no, n), i in ids.items()}
clean = lambda s: re.sub(r"[（(].*?[)）]", "", s or "").strip()
runs, pps, visit = {}, set(), set()                                  # runs[馬][日子] = 今仗人配（賽前已知）；名次只畀日後用
for l in gzip.open(H + "horses.jsonl.gz", "rt"):
    r = json.loads(l); i = r["horse_id"]; pps |= {i} if (r["profile"].get("進口類別") or "").strip() == "自購馬" else set(); visit |= {i} if "訪港" in (r["profile"].get("進口類別") or "") else set(); q = []
    for x in r["runs"]:
        t = x.get("date", ""); v = x.get("venue_track") or ""
        if len(t) != 10 or v[:2] not in ("沙田", "跑馬"): continue
        iso = f"{t[6:]}-{t[3:5]}-{t[:2]}"; p = re.match(r"\d+", str(x.get("pos", "")).strip())
        if iso <= END: q.append(dict(iso=iso, cls=int(str(x["class"])[0]) if re.fullmatch(r"[1-5]R?", str(x.get("class") or "").strip()) else None, tr=clean(x.get("trainer")), jk=clean(x.get("jockey")), st=v[:2] == "沙田" and "全天候" not in v and str(x.get("distance")) == "1000", out=str(x.get("pos") or "").strip().upper().startswith(("WV", "WX")), y=None if not p else int(p[0]) <= 3))
    q.sort(key=lambda x: x["iso"])
    n, b = 0, None                                  # 退出唔算一仗；但賽前仍然係出賽馬，所以照賽前資料計欄位
    for x in q:
        a = x["cls"]; x["past"] = n; x["move"] = 0 if a is None or b is None or a == b else (1 if a > b else -1)          # +1 降班、-1 升班
        if not x["out"]: n, b = n + 1, a
    runs[i] = {x["iso"]: x for x in q}
ev = sorted((x["iso"], i) for i, q in runs.items() for x in q.values() if not x["out"])
T = collections.defaultdict(lambda: [0, 0]); rides = collections.defaultdict(list); j = 0; Z = {}
rate = lambda k: T[k][0] / T[k][1] if T[k][1] else 0.0
def edge(who, kind):                                # 呢個人喺呢類馬，減佢自己整體，再減全港同類差；向零收縮
    a = T[who, kind]
    return 0.0 if not a[1] else ((rate((who, kind)) - rate((who, "all"))) - (rate(("*", kind)) - rate(("*", "all")))) * a[1] / (a[1] + K) * 100
def level(who, kind="all", K=K):                         # 呢個人喺呢類馬對全港同類；向零收縮
    a = T[who, kind]; return (rate((who, kind)) - rate(("*", kind))) * a[1] / (a[1] + K) * 100
hit = 0
for dt, day in sorted(d.groupby("date")):
    while j < len(ev) and ev[j][0] < dt:
        iso, i = ev[j]; j += 1; x = runs[i][iso]; o = date.fromisoformat(iso).toordinal(); rides[x["jk"]].append(o)
        if x["y"] is None: continue                    # 冇跑完：計策騎，唔計上名率
        kinds = ["all", ("move", x["move"])] + (["debut"] if x["past"] == 0 and i not in visit else []) + (["pp"] if i in pps and x["past"] < 6 else []) + (["st"] if x["st"] else [])
        kinds += [("act", k) for k, v in acts.get((iso, *place.get((iso, i), (0, 0))), {}).items() if v]
        for k in kinds:
            for who in ("*", ("t", x["tr"]), ("j", x["jk"]), *([("h", i)] if k == "st" else [])): T[who, k][0] += x["y"]; T[who, k][1] += 1
    for r in day.itertuples():
        no = int(meta[r.race]); i = ids.get((dt, no, int(r.n))); x = runs.get(i, {}).get(dt); z = {}; fl = acts.get((dt, no, int(r.n)), {})
        if x:
            hit += 1; t, k = ("t", x["tr"]), ("j", x["jk"]); mv = ("move", x["move"]); n, today = x["past"], date.fromisoformat(dt).toordinal(); on = [a for a, v in fl.items() if v]
            pp = i in pps; few = sum(today - 365 <= o < today for o in rides[x["jk"]]) if rides[x["jk"]] else 0
            z = {**{"a_" + a: v for a, v in fl.items()}, "a_count": len(on), "a_trainer": sum(edge(t, ("act", a)) for a in on),
                 "c_move": x["move"], "c_trainer": edge(t, mv) if x["move"] else 0.0, "c_jockey": edge(k, mv) if x["move"] else 0.0,
                 "i_pp": float(pp), "i_pp_start": n + 1 if pp else np.nan, "i_trainer": level(t, "pp") if pp and n < 6 else 0.0,
                 "b_trainer": level(t, "debut") if n == 0 and i not in visit else 0.0, "b_jockey": level(k, "debut") if n == 0 and i not in visit else 0.0,
                 "g_rides365": few, "g_low": float(few < 30), "g_level": level(k),
                 "s_own_n": T[("h", i), "st"][1] if x["st"] else 0.0, "s_own": level(("h", i), "st", 3) if x["st"] else 0.0, "s_trainer": level(t, "st") if x["st"] else 0.0,
                 "s_jockey": level(k, "st") if x["st"] else 0.0, "s_draw": r.x_draw / r.x_field if x["st"] else np.nan}
        Z[r.Index] = z
Z = pd.DataFrame.from_dict(Z, orient="index").reindex(d.index).astype(float); print("今仗人配對到", round(hit / len(d), 4))
assert hit == len(d) and all(Z.notna()[c].all() for c in ("c_move", "i_pp", "g_rides365"))
for name, pre in (("trainer_action", "a_"), ("class_people", "c_"), ("imported", "i_"), ("debut", "b_"), ("guest_jockey", "g_"), ("straight", "s_")):
    e = pd.concat([d, Z[[c for c in Z if c.startswith(pre)]].add_prefix("z_")], axis=1); f = out / name; f.mkdir(parents=True, exist_ok=True); k = (len(e) + 2) // 3
    for q in range(3): e.iloc[q * k:(q + 1) * k].to_csv(f / f"features_{q}.csv", index=False)
    print(name, {c: (round(float(Z[c].notna().mean()), 3), round(float(Z[c].std()), 3), round(float((Z[c].fillna(0) != 0).mean()), 3)) for c in Z if c.startswith(pre)})
