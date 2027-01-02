"""EXP-20270102-22 功效預估（入隊前本機跑；只讀基線，唔讀任何候選臂結果，唔印任何臂方向）。

基線 = EXP-20261229-08 乾淨表 F2 逐季預測（同本實驗 O 臂同一配方、同一 context；經 study.inputs("clean") 核 stamp）。
合成候選只由基線殘差 r = 1[入頭三] − p 砌：喺範圍 M 入面，殘差越高越易入 S（q = c·(1 + γ·r/sd)，
γ 二分到「S 入面平均殘差 − S 外面平均殘差 = G」）；候選 logit = 基線 logit + δ·1[S]，δ 令 S 嘅平均機率
升返 S 實際超額殘差。即係「基線冇見到、大小 G 嘅資訊」＝上限：真欄同現有輸入重疊，功效只會更低。
判法同主判一樣（judge.decide）；預設用 study.judge 嘅混合頭三 NLL CI＋v5.2 護欄近似、唔跑 null；
--full 先照主判行原裝 v5.2（null 200，慢好多）。

  python3 power.py --base-pred <EXP-20261229-08 clean pred.csv> [--masks <OUT>/columns/features.csv.gz]
                   [--seeds 5] [--only all,debut] [--full] [--out power.json]
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import judge  # noqa: E402  (puts study on sys.path; decide() is the registered rule)

study = judge.study
# (範圍, 範圍內目標入 S 比例, 殘差差 pp)。範圍 ≠ all 要 --masks（只用新欄嘅輸入值定範圍，唔用任何結果）。
SCENARIOS = [
    ("all", 0.10, 2.0), ("all", 0.30, 1.0), ("all", 0.30, 2.0),
    ("pfig", 0.30, 1.0), ("incident", 0.50, 3.0), ("age", 0.50, 2.0), ("debut", 0.50, 4.0),
]
MASKS = {
    "pfig": lambda z: z.z_pfig_figw.notna(),
    "incident": lambda z: (z.z_incident_wide + z.z_incident_medical) > 0,
    "age": lambda z: z.z_age_years_over > 0,
    "debut": lambda z: z.z_debut_trainer_z != 0,
}


def logit(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def sigmoid(x):
    return 1 / (1 + np.exp(-x))


def inclusion(r, mask, c, gap):
    sd = r.std()

    def q(g):
        return np.where(mask, np.clip(c * (1 + g * r / sd), 0, 1), 0.0)

    def excess(g):
        w = q(g)
        s = w.sum()
        return (w * r).sum() / s - ((1 - w) * r).sum() / (len(r) - s)

    lo, hi = 0.0, 1.0
    while excess(hi) < gap:
        hi *= 2
        if hi > 1e4:
            raise ValueError("呢個範圍配唔到咁大嘅殘差差")
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if excess(mid) < gap else (lo, mid)
    return q(hi)


def shift(lt, target):
    base = sigmoid(lt).mean()
    lo, hi = -5.0, 5.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if sigmoid(lt + mid).mean() - base < target else (lo, mid)
    return (lo + hi) / 2


def candidate(base, mask, c, gap, seed):
    y = (base.pos <= 3).to_numpy(float)
    p = base.p.to_numpy(float)
    r = y - p
    S = np.random.default_rng(3000 + seed).random(len(r)) < inclusion(r, mask, c, gap)
    target = r[S].mean() - r[~S].mean()
    lt0 = logit(p)
    d = shift(lt0[S], target)
    cand = base.copy()
    cand["p"] = sigmoid(lt0 + d * S)
    cand["lt"] = logit(cand.p.to_numpy())
    return cand, dict(share=float(S.mean()), realized_gap_pp=round(100 * float(target), 3), delta_logit=round(float(d), 4))


def evaluate(base, cand, full, temp, tag):
    if full:
        dest = temp / tag
        report = study.judge(base, cand, contract_dir=dest)
        text = (dest / "v52.txt").read_text()
        v, d = judge.V52.search(text), judge.LL.search(text)
        if not v or not d:
            raise ValueError("v5.2 輸出搵唔到判決")
        ll, lo, hi = map(float, d.groups())
        v52 = v.group(1) == "PASS"
    else:
        report = study.judge(base, cand)
        m = report["blend_top3_nll"]
        ll, (lo, hi) = m["delta"], m["ci"]
        v52 = hi < 0 and bool(report["v52"]["passed"])
    gap = report["market_gap"]["delta_ci"][0]
    return dict(verdict=judge.decide(lo, hi, v52, gap), ll=[ll, lo, hi], market_gap=gap)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-pred", type=Path, required=True, help="EXP-20261229-08 clean arm pred.csv (manifest.json beside it)")
    p.add_argument("--masks", type=Path, help="make.py columns/features.csv.gz（只用輸入值定範圍）")
    p.add_argument("--seeds", type=int, default=5)
    p.add_argument("--only", default="", help="逗號分隔範圍名，例如 all,debut")
    p.add_argument("--full", action="store_true")
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    if a.seeds < 3:
        p.error("--seeds 最少 3")
    base = study.inputs("clean", a.base_pred).reset_index(drop=True)
    masks = {"all": np.ones(len(base), bool)}
    if a.masks:
        z = base[judge.KEY].merge(pd.read_csv(a.masks), on=judge.KEY, how="left", validate="many_to_one")
        if len(z) != len(base):
            raise ValueError("範圍表同基線對唔齊")
        masks.update({k: f(z).fillna(False).to_numpy(bool) for k, f in MASKS.items()})
    wanted = set(filter(None, a.only.split(",")))
    results = []
    with tempfile.TemporaryDirectory() as temp:
        for scope, c, gap in SCENARIOS:
            if (wanted and scope not in wanted) or scope not in masks:
                continue
            runs = []
            for seed in range(a.seeds):
                cand, info = candidate(base, masks[scope], c, gap / 100, seed)
                runs.append({**info, **evaluate(base, cand, a.full, Path(temp), f"{scope}-{c}-{gap}-{seed}")})
                print(scope, c, gap, seed, runs[-1]["verdict"], flush=True)
            rate = sum(r["verdict"].startswith("過關") for r in runs) / len(runs)
            results.append(dict(scope=scope, scope_share=round(float(masks[scope].mean()), 4), within=c, gap_pp=gap,
                                pass_rate=rate, runs=runs,
                                advice=("照常（≥80%）" if rate >= 0.8 else "邊緣（50–80%）：要寫明點解仲做" if rate >= 0.5
                                        else "預設唔開（<50%）")))
    doc = dict(experiment=judge.EXP, base=str(a.base_pred), races=int(base.race.nunique()), full_v52=a.full, seeds=a.seeds,
               note="合成訊號只由基線殘差砌＝上限；冇讀任何候選臂", scenarios=results)
    text = json.dumps(doc, ensure_ascii=False, indent=1)
    if a.out:
        a.out.write_text(text)
    print(text)


if __name__ == "__main__":
    main()
