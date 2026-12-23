# ruff: noqa: F821  — np／pd／oof／ll／test 等由下面 exec(hunt.py) 提供
"""主檢定過關後：將修正層變成正式尺輸入。候選分 = 原分 + (z1−z0)/α（α＝該折校準斜率）；未有向前預測嘅場次 = 原分。
同 hunt.py 一樣嘅折、參數、特徵，冇新選擇。用法：ruler_inputs.py <in> <out>"""
import glob, json, sys
from pathlib import Path
I, OUT = Path(sys.argv[1]), Path(sys.argv[2]); sys.argv = ["x", "/tmp", "/tmp/x"]
exec(Path(__file__).with_name("hunt.py").read_text().split("res = {}")[0])
S = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch"); OUT.mkdir(exist_ok=True)
for name in ("hkjc", "au"):
    d = pd.concat([pd.read_csv(f) for f in sorted((I / name).glob(name + ".*csv.gz"))], ignore_index=True)
    y = d.y.to_numpy(float); day = d.date.rank(method="dense").astype(int).to_numpy(); B = d[["b1", "b2"]].to_numpy(); F = d.drop(columns=["date", "unit", "y"])
    for c in F.columns:
        if F[c].dtype == object or F[c].dtype == bool: F[c] = F[c].astype("category").cat.codes
    D = day.max(); st = int(D * .4) + 1; ed = np.linspace(st, D + 1, 7).round().astype(int); folds = list(zip(ed[:-1], ed[1:]))
    z0, z1 = oof(F.to_numpy(float), y, B, day, folds); ok = np.isfinite(z0); print(name, "主檢定重現", test(ll(y, z1)[ok] - ll(y, z0)[ok], day[ok])[:2])
    al = np.full(len(y), np.nan)
    for a, b in folds: al[(day >= a) & (day < b)] = LogisticRegression(C=1e6, max_iter=5000).fit(B[day < a], y[day < a]).coef_[0][0]
    sh = np.where(ok, (z1 - z0) / al, 0.); print(name, "修正 SD（原分單位）", sh[ok].std().round(3), "原分場內 SD", d.b1.std().round(3), "α", np.unique(al[ok]).round(4))
    if name == "hkjc":   # 逐行次序同 build.py 一樣
        it = iter(range(len(d))); base = [json.loads(l) for l in open(S / "hkjc-surface-credit-20261222/f50blend/x_base.jsonl")]
        with open(OUT / "hkjc_base.jsonl", "w") as fb, open(OUT / "hkjc_cand.jsonl", "w") as fc:
            for x in base:
                if "horses" not in x or not x["date"] <= "2024-07-31": continue
                fb.write(json.dumps(x, ensure_ascii=False) + "\n")
                if x["date"] >= "2021-09-01":
                    for h in x["horses"]:
                        if h["pos"]:
                            i = next(it); assert d.date[i] == x["date"] and d.y[i] == int(h["pos"] <= 3); h["raw"] += float(sh[i])
                    order = [h["n"] for h in sorted(x["horses"], key=lambda h: (-h["raw"], h["n"]))]; x["picks"] = order
                    for k in ("gold", "gold_strict", "good_positional", "champion", "top3_capture_at5", "ndcg_at5", "competitive_recall_at5", "mean_top3_model_rank", "top2_any_hit"): x.pop(k, None)   # 舊排名指標作廢，由尺重計
                fc.write(json.dumps(x, ensure_ascii=False) + "\n")
            assert next(it, None) is None
    else:
        f = pd.read_csv(S / "au-tabicl-20261222/full_v3/features.csv.gz", usecols=["race_id", "date", "horse_no", "ability"]); l = pd.read_csv(S / "au-tabicl-20261222/full_v3/labels.csv.gz")
        r = f.merge(l, on=["race_id", "horse_no"], validate="1:1"); r = r[(r.date <= "2026-11-19") & r.finish_pos.notna() & (r.finish_pos > 0)]
        r["y"] = (r.finish_pos <= 3).astype(int); g = r.groupby("race_id"); r = r[(g.y.transform("sum") >= 3) & (g.y.transform("size") >= 5)].reset_index(drop=True)
        assert len(r) == len(d) and (r.date == d.date).all() and (r.y == d.y).all() and np.allclose(r.ability - r.groupby("race_id").ability.transform("mean"), d.b1, atol=1e-4)
        r["cand"] = r.ability + sh; o = {"base": [], "cand": []}
        for rid, q in r.groupby("race_id", sort=False):
            dt, mt, no = rid.split("|")
            for k, c in (("base", "ability"), ("cand", "cand")):
                o[k].append(dict(date=dt, meeting=mt, race=int(no), rows=[dict(name=str(n), ability=float(a), pos=int(p), sp=None if s != s else float(s)) for n, a, p, s in zip(q.horse_no, q[c], q.finish_pos, q.sp)]))
        for k in o: (OUT / f"au_{k}.json").write_text(json.dumps(dict(races=o[k])))
