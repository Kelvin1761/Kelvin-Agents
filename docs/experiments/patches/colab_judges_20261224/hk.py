"""HKJC 新模型 O 對 A（EXP-20261223-27 至 -30、-32）：砌混合檔再行原裝 v5.2。用法：hk.py <pred.csv> <輸出資料夾>"""
import json, os, subprocess, sys
from pathlib import Path
import pandas as pd
R = Path(os.environ.get("WC_REPO_ROOT") or Path(__file__).resolve().parents[4]); sys.path.insert(0, str(R / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
from hkjc_racing_engine import model_blend  # noqa: E402
W = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222")


def build(pred, out, cand="A"):
    P = pd.read_csv(pred); P = P[P.arm.isin(["O", cand])]
    assert P.groupby(["arm", "seed"]).size().nunique() == 1 and P.groupby(["arm", "seed"]).ngroups == 6, "種子／版本未齊"
    wide = P.pivot(index=["race", "date", "n", "raw"], columns=["arm", "seed"], values="p"); assert wide.notna().all().all(), "各版本／種子嘅馬唔一致"
    P = wide.T.groupby(level="arm").mean().T.reset_index()
    load = lambda f: [json.loads(x) for x in open(f, encoding="utf-8")]; key = lambda d, prs: (d, frozenset((int(n), round(float(w), 3)) for n, w in prs))
    ix = {key(r["date"], ((h["n"], h["raw"]) for h in r["horses"])): (r["meeting"], r["race"]) for r in load(W / "v2/base.jsonl")}
    prob = {ix[key(g.date.iloc[0], zip(g.n, g.raw))]: g.set_index("n") for _, g in P.groupby("race")}
    par = model_blend.frozen(); fix = model_blend.deltas({1: 70., 2: 66.5, 3: 61., 4: 58.2, 5: 49.}, {1: .31, 2: .42, 3: .2, 4: .35, 5: .08}, par)
    assert [round(fix[i], 6) for i in range(1, 6)] == [-5.848036, 0.019237, -1.691714, 5.324815, 2.195697], "混合計法同登記時唔同，唔判"
    out.mkdir(parents=True, exist_ok=True); base = load(W / "current-main/main-dev.jsonl")
    first = min(r["date"] for r in base if (r["meeting"], r["race"]) in prob); used = 0; fs = {k: open(out / f"{k}.jsonl", "w") for k in ("O", cand)}
    for r in base:
        g = prob.get((r["meeting"], r["race"])); ra = {int(h["n"]): h["raw"] for h in r["horses"]}; ok = g is not None and set(g.index) == set(ra)
        if not ok and r["date"] >= first: continue
        used += ok; o = {n: i for i, n in enumerate(r["picks"])}
        for k, f in fs.items():
            v = {n: ra[n] + d for n, d in model_blend.deltas(ra, g[k].to_dict(), par).items()} if ok else ra
            hs = [{**h, "raw": round(v[int(h["n"])], 6)} for h in r["horses"]]
            f.write(json.dumps({**r, "horses": hs, "picks": [h["n"] for h in sorted(hs, key=lambda h: (-h["raw"], o.get(h["n"], 99)))]}, ensure_ascii=False) + "\n")
    for f in fs.values(): f.close()
    assert used == len(prob) == 2488, f"場數唔齊：對到 {used}，結果有 {len(prob)}，應該 2488"
    return used


if __name__ == "__main__":
    out = Path(sys.argv[2]); print("對到", build(sys.argv[1], out), "場")
    subprocess.run([sys.executable, str(R / ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py"), str(out / "O.jsonl"), str(out / "A.jsonl"),
                    "--window", "dev", "--null", "200"], check=True)
