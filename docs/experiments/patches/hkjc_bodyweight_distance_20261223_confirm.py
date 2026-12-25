"""EXP-20261223-19 holdout 單次確認。preflight：只睇覆蓋；rehearse：dev 2023/24 扮確認窗；open：開封一次。"""
import collections, datetime, gzip, hashlib, json, subprocess, sys
from pathlib import Path
import numpy as np
from scipy.optimize import minimize
A = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive"); M = A / "scratch/hkjc-surface-credit-20261222/current-main"; H = A / "hkjc-history/parsed"
OUT = A / "scratch/hkjc-bodyweight-20261223"; OUT.mkdir(exist_ok=True); MARK = OUT / "HOLDOUT_OPENED_EXP-20261223-19.json"
CMP = Path(__file__).resolve().parents[3] / ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py"
DEV, HOLD = [M / "main-dev.jsonl"], [M / "main-2024.jsonl", M / "main-2025.jsonl"]; LO, HI = "2024-09-01", "2026-07-31"
season = lambda d: int(d[:4]) - (int(d[5:7]) < 9)
load = lambda fs: [r for f in fs for r in map(json.loads, open(f, encoding="utf-8")) if "horses" in r]
ids, bw = {}, {}
for l in gzip.open(H / "sectionals.jsonl.gz", "rt"):
    r = json.loads(l)
    for h in r["horses"]:
        if str(h.get("horse_no")).isdigit(): ids[r["date"], int(r["race_no"]), int(h["horse_no"])] = h["horse_id"]
for l in gzip.open(H / "horses.jsonl.gz", "rt"):
    r = json.loads(l)
    for x in r["runs"]:
        d = x.get("date", "")
        if len(d) == 10 and str(x.get("body_wt", "")).isdigit(): bw[r["horse_id"], f"{d[6:]}-{d[3:5]}-{d[:2]}"] = int(x["body_wt"])
def xs(r):
    w = np.array([bw.get((ids.get((r["date"], int(r["race"]), int(h["n"]))), r["date"]), np.nan) for h in r["horses"]], float)
    ok = ~np.isnan(w); s = np.clip((1800 - float(r["distance"])) / 600, 0, 1)
    return np.nan_to_num((w - (w[ok].mean() if ok.any() else 0)) / 100) * s, int((~ok).sum())
def beta(rows):
    a = []
    for r in rows:
        x, _ = xs(r); hs = r["horses"]; ran = [i for i, h in enumerate(hs) if h["pos"]]; n = len(ran)
        if n > 3:
            m = np.mean([hs[i]["raw"] for i in ran]); a += [(hs[i]["raw"] - m, np.log(3 / (n - 3)), x[i], hs[i]["pos"] <= 3) for i in ran]
    a = np.array(a, float)
    def f(t):
        z = t[0] + a[:, :3] @ t[1:]; return np.mean(np.logaddexp(0, z) - a[:, 3] * z)
    t = minimize(f, [0, .1, 1, 0]).x; return float(np.clip(t[3] / t[1], -5, 5))
def write(path, rows, b, on):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            if b and on(r):
                e = b * xs(r)[0]; e -= e.mean(); o = {n: i for i, n in enumerate(r["picks"])}
                hs = [{**h, "raw": round(h["raw"] + float(v), 6)} for h, v in zip(r["horses"], e)]
                r = {**r, "horses": hs, "picks": [h["n"] for h in sorted(hs, key=lambda h: (-h["raw"], o.get(h["n"], 99)))]}
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
def judge(rows, b, on, window, tag):
    # 校準用 dev 嘅候選分（全部 dev 都套同一個 β），判決只喺確認窗
    write(OUT / f"{tag}-base.jsonl", rows, 0, on); write(OUT / f"{tag}-cand.jsonl", rows, b, on)
    p = subprocess.run([sys.executable, str(CMP), str(OUT / f"{tag}-base.jsonl"), str(OUT / f"{tag}-cand.jsonl"), "--window", window, "--null", "200"], capture_output=True, text=True)
    (OUT / f"{tag}-result.txt").write_text(p.stdout + p.stderr); print(p.stdout[-2500:], p.stderr[-800:]); return p.returncode
mode = sys.argv[1]; dev = load(DEV)
if mode == "rehearse":
    b = beta([r for r in dev if season(r["date"]) < 2023]); print("β", round(b, 4)); sys.exit(judge(dev, b, lambda r: True, "dev", "rehearse"))
hold = [r for r in load(HOLD) if LO <= r["date"] <= HI]; b = beta(dev); c = collections.Counter(season(r["date"]) for r in hold)
miss = sum(xs(r)[1] for r in hold); tot = sum(len(r["horses"]) for r in hold); dup = len(hold) - len({(r["meeting"], r["race"]) for r in hold})
print("凍結 β", round(b, 4), "場數", dict(c), "缺體重", miss, "/", tot, "重複", dup)
if mode == "open":
    raise SystemExit("已停用：功效 <50%、家族同開封前驗證未齊（EXP-20261223-19 決定）")
    if dup or miss / tot > .02: raise SystemExit("覆蓋唔合格，未開封")
    with open(MARK, "x") as f:   # 已開過就會失敗
        json.dump({"at": datetime.datetime.now().isoformat(), "beta": b, "sha": {str(p): hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in [*DEV, *HOLD, CMP, Path(__file__), H / "horses.jsonl.gz", H / "sectionals.jsonl.gz"]}}, f, ensure_ascii=False, indent=1)
    sys.exit(judge(dev + hold, b, lambda r: True, "holdout", "holdout"))
