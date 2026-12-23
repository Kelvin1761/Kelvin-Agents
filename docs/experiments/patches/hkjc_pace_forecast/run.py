"""EXP-20261223-20：HKJC 步速預測＋完全估中上限。用法：run.py <base.jsonl> <out_dir>。只讀 dev；見協議。"""
import gzip, json, re, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
from scipy.stats import spearmanr
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import LogisticRegression, Ridge
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"))
import hkjc_history_replay_build as b
END = "2024-07-31"; START = "2020-09-01"
SEC = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/parsed/sectionals.jsonl.gz"
base_path, out = sys.argv[1], Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
month = lambda d: d[:7]
card = {}
for (d, n), v in b.load_index()["results"].items():
    if d <= END and isinstance(v.get("results"), list):
        card[(d, int(n))] = {str(r.get("horse_no")): (re.sub(r"\(.*", "", str(r.get("jockey") or "")).strip(),
                             int(r["draw"]) if str(r.get("draw") or "").isdigit() else None) for r in v["results"]}
# ---- 1. 按日前進：先造特徵（只睇之前日），日完先更新歷史
races = []; days = defaultdict(list)
with gzip.open(SEC, "rt") as f:
    for line in f:
        r = json.loads(line)
        if r["date"] > END: break
        days[r["date"]].append(r)
hist = defaultdict(list); jock = defaultdict(list); gE = defaultdict(list); gS = defaultdict(list)
def z(v, prior): return (np.mean(prior) - v) / np.std(prior) if len(prior) >= 20 and np.std(prior) > 0 else None   # 大＝快
for d in sorted(days):
    upd = []
    for r in days[d]:
        g = (r["venue"], r["surface"], r["distance"]); k = (d, int(r["race_no"])); meta = card.get(k, {})
        hs = [h for h in r["horses"] if h.get("sections")]; N = len(hs)
        if N < 4: continue
        H = {}
        for h in hs:
            no = str(h["horse_no"]); j, dr = meta.get(no, ("", None)); past = hist[h["code"]][-6:]
            fr = [x[0] for x in past if x[0] is not None]; sp = [x[1] for x in past if x[1] is not None]; jj = jock[j][-100:] if j else []
            H[no] = dict(e=np.mean(fr) if len(fr) >= 2 else None, s=np.mean(sp) if sp else None,
                         j=np.mean(jj) if len(jj) >= 20 else None, dr=dr)
        K = max(len(h["sections"]) for h in hs)
        cum = []
        for h in hs:
            t = [s.get("time") for s in h["sections"]]
            if len(t) == K and all(isinstance(x, (int, float)) and x > 0 for x in t[:-1]): cum.append(sum(t[:-1]))
        zE = z(min(cum), gE[g]) if cum else None
        e = sorted((v["e"], no) for no, v in H.items() if v["e"] is not None); s = sorted((v["s"] for v in H.values() if v["s"] is not None), reverse=True)
        lead = [H[no] for _, no in e[:3]]; mean = lambda a, dflt: float(np.mean(a)) if len(a) else dflt
        nF = sum(x <= .3 for x, _ in e)
        X = [nF, nF / N, e[0][0] if e else .5, e[1][0] if len(e) > 1 else .5, mean([x for x, _ in e], .5),
             s[0] if s else 0, s[1] if len(s) > 1 else 0, mean(s[:3], 0), mean(s, 0), (s[0] - s[1]) if len(s) > 1 else 0,
             mean([v["dr"] / N for v in lead if v["dr"]], .5), mean([v["j"] for v in lead if v["j"] is not None], .5),
             mean([v["j"] for v in H.values() if v["j"] is not None], .5), 1 - len(e) / N]
        races.append(dict(k=k, d=d, g=g, y=zE, X=X, H=H, N=N, nF=nF, cond=dict(g=str(g), going=r.get("going"), cls=r.get("class"), rail=f"{r['venue']}{r.get('course')}")))
        for h in hs:
            s0 = h["sections"][0]; p, t = s0.get("pos"), s0.get("time")
            fr = p / N if isinstance(p, int) and p > 0 else None; t = t if isinstance(t, (int, float)) and t > 0 else None
            upd.append((h["code"], meta.get(str(h["horse_no"]), ("",))[0], fr, z(t, gS[g]) if t else None, g, t))
        if cum: upd.append((None, None, None, None, g, min(cum)))
    for code, j, fr, sp, g, t in upd:
        if code is None: gE[g].append(t); continue
        hist[code].append((fr, sp))
        if j and fr is not None: jock[j].append(fr)
        if t: gS[g].append(t)
ok = [r for r in races if r["y"] is not None]
print("場次", len(races), "有目標", len(ok), "dev 有目標", sum(r["d"] >= START for r in ok), flush=True)
# ---- 2. 逐月向前：條件基準 → U → 特徵模型
keys = sorted({(a, v) for r in ok for a, v in r["cond"].items()}, key=str); ki = {k: i for i, k in enumerate(keys)}
C = np.zeros((len(ok), len(keys) + 1)); Y = np.clip([r["y"] for r in ok], -4, 4); M = np.array([month(r["d"]) for r in ok]); D = np.array([r["d"] for r in ok])
for i, r in enumerate(ok):
    for a, v in r["cond"].items(): C[i, ki[(a, v)]] = 1
    C[i, -1] = (r["N"] - 12) / 2
X = np.array([r["X"] for r in ok], float); months = sorted(set(M)); n = len(ok)
res = np.full(n, np.nan)
for m in months:
    tr, te = M < m, M == m
    if tr.sum() >= 150: res[te] = Y[te] - Ridge(alpha=10).fit(C[tr], Y[tr]).predict(C[te])
U = np.full(n, np.nan); grp = defaultdict(list)
for i, r in enumerate(ok):
    if np.isfinite(res[i]): grp[(r["d"], r["g"][1])].append(i)
for ix in grp.values():
    for i in ix:
        o = [res[j] for j in ix if j != i]; U[i] = res[i] - (sum(o) / (len(o) + 2) if o else 0)
P = {"ridge": np.full(n, np.nan), "hgb": np.full(n, np.nan)}
for m in months:
    tr, te = (M < m) & np.isfinite(U), M == m
    if tr.sum() < 200: continue
    mu, sd = X[tr].mean(0), X[tr].std(0) + 1e-9
    P["ridge"][te] = Ridge(alpha=30).fit((X[tr] - mu) / sd, U[tr]).predict((X[te] - mu) / sd)
    P["hgb"][te] = HistGradientBoostingRegressor(max_depth=3, learning_rate=.04, max_iter=120, min_samples_leaf=60, l2_regularization=10, random_state=1).fit(X[tr], U[tr]).predict(X[te])
dev = (D >= START) & np.isfinite(U) & np.isfinite(P["ridge"])
rng = np.random.default_rng(20261223); dd = sorted(set(D[dev])); byd = {x: np.flatnonzero(dev & (D == x)) for x in dd}
samples = [np.concatenate([byd[dd[q]] for q in rng.integers(0, len(dd), len(dd))]) for _ in range(2000)]
report = {"n": int(dev.sum()), "days": len(dd)}
def line(name, p, mask=dev):
    r = spearmanr(p[mask], U[mask])[0]; bs = [spearmanr(p[s[mask[s]]], U[s[mask[s]]])[0] for s in samples]
    report[name] = [round(float(x), 4) for x in (r, *np.quantile(bs, [.025, .975]))]; print("ρ", name, report[name], flush=True)
line("舊法_放頭馬數", X[:, 0]); line("ridge", P["ridge"]); line("hgb", P["hgb"])
V = np.array([r["g"][0] for r in ok]); dist = np.array([r["g"][2] for r in ok])
for nm, q in (("沙田", V == "沙田"), ("跑馬地", V == "跑馬地"), ("短途≤1200", dist <= 1200), ("長途>1200", dist > 1200)): line("ridge_" + nm, P["ridge"], dev & q)
for y in range(2020, 2024): line(f"ridge_{y}", P["ridge"], dev & (D >= f"{y}-09-01") & (D <= f"{y+1}-07-31"))
q = np.quantile(P["ridge"][dev], [1/3, 2/3]); hi = np.quantile(U[dev], [1/3, 2/3])
report["估快組實際快／慢%"] = [round(100 * float(np.mean(c)), 1) for c in (U[dev & (P["ridge"] > q[1])] > hi[1], U[dev & (P["ridge"] > q[1])] < hi[0])]
print(report["估快組實際快／慢%"])
# ---- 3. 疊落引擎 raw
sdU = np.nanstd(U[dev]); sdP = np.nanstd(P["ridge"][dev]); uz = {r["k"]: (U[i] / sdU, P["ridge"][i] / sdP) for i, r in enumerate(ok) if np.isfinite(U[i]) and np.isfinite(P["ridge"][i])}
info = {r["k"]: r for r in races}
rows = [json.loads(l) for l in open(base_path)]; rows = [x for x in rows if "horses" in x]; assert all(START <= x["date"] <= END for x in rows)
def feats(x, u):
    r = info.get((x["date"], int(x["race"]))); H = r["H"] if r else {}; N = len(x["horses"]); F = []
    for h in x["horses"]:
        v = H.get(str(h["n"]), {}); fr = 1 - 2 * v["e"] if v.get("e") is not None else 0.; dr = (v["dr"] - 1) / max(N - 1, 1) - .5 if v.get("dr") else 0.
        F.append([fr, dr, fr * dr, u * fr, u * dr, u * fr * dr])
    F = np.array(F, float); return F - F.mean(0)
def arm(name, uf, cols):
    FF = [feats(x, uf.get((x["date"], int(x["race"])), 0.))[:, cols] for x in rows]; ms = sorted({month(x["date"]) for x in rows}); coefs = []
    addv = [None] * len(rows); prep = []
    for x, f in zip(rows, FF):
        keep = [i for i, h in enumerate(x["horses"]) if h["pos"]]; w = np.array([h["raw"] for h in x["horses"]]); prep.append(((w - w.mean())[keep], f[keep], [int(x["horses"][i]["pos"] <= 3) for i in keep]))
    for m in ms:
        tr = [i for i, x in enumerate(rows) if month(x["date"]) < m]
        if len(tr) < 300: continue
        W = np.concatenate([prep[i][0] for i in tr]); Z = np.concatenate([prep[i][1] for i in tr]); y = np.concatenate([prep[i][2] for i in tr]); sw, sz = W.std(), Z.std(0) + 1e-9
        c = LogisticRegression(C=1.0, max_iter=2000).fit(np.column_stack([W / sw, Z / sz]), y).coef_[0]; bt = c[1:] / sz / (c[0] / sw); coefs.append(bt)
        for i, x in enumerate(rows):
            if month(x["date"]) == m: addv[i] = FF[i] @ bt
    if not name.startswith("_"): print(name, "最後一月 β", np.round(coefs[-1], 2).tolist(), flush=True)
    with open(out / f"{name}.jsonl", "w") as f:
        for x, a in zip(rows, addv):
            y = dict(x, arm=name)
            if a is not None:
                y["horses"] = [dict(h, raw=round(h["raw"] + float(v), 4)) for h, v in zip(x["horses"], a)]; y["picks"] = [h["n"] for h in sorted(y["horses"], key=lambda h: -h["raw"])]
            f.write(json.dumps(y, ensure_ascii=False) + "\n")
arm("C", {}, [0, 1, 2]); A = list(range(6))
arm("O", {k: v[0] for k, v in uz.items()}, A); arm("R", {k: v[1] for k, v in uz.items()}, A)
for rho in (.2, .3, .4, .5, .7):
    for seed in range(5):
        g = np.random.default_rng([seed, int(rho * 100)]); arm(f"_N{int(rho*100)}_{seed}", {k: rho * v[0] + np.sqrt(1 - rho**2) * g.standard_normal() for k, v in sorted(uz.items())}, A)
report["步速配到場次"] = sum((x["date"], int(x["race"])) in uz for x in rows)
(out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1)); print(json.dumps(report, ensure_ascii=False))
# ---- 4. 目標健全性（跑完第 1、2 關之後加，只描述）：U 三分位 × 今仗實際位置／慣性跑法 嘅上名率
tab = defaultdict(list); act = {}
for d in days:
    if d < START: continue
    for r in days[d]:
        hs = [h for h in r["horses"] if h.get("sections")]
        for h in hs:
            p = h["sections"][0].get("pos")
            if isinstance(p, int) and p > 0: act[(d, int(r["race_no"]), str(h["horse_no"]))] = p / len(hs)
cls = lambda e: None if e is None else ("前" if e <= .3 else "中" if e <= .6 else "後")
for x in rows:
    k = (x["date"], int(x["race"]))
    if k not in uz: continue
    u = uz[k][0] * sdU; pace = "慢" if u < hi[0] else "快" if u > hi[1] else "中"
    for h in x["horses"]:
        if not h["pos"]: continue
        for typ, e in (("實際", act.get((*k, str(h["n"])))), ("慣性", info[k]["H"].get(str(h["n"]), {}).get("e"))):
            if cls(e): tab[(typ, pace, cls(e))].append(h["pos"] <= 3)
for typ in ("實際", "慣性"):
    for pace in "慢中快": print(typ, pace, {c: (round(100 * float(np.mean(tab[(typ, pace, c)])), 1), len(tab[(typ, pace, c)])) for c in "前中後"})
