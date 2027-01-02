#!/usr/bin/env python3
"""EXP-20270102-23 功效預估（睇任何候選臂之前跑；只准讀 BASE／SHUF5，唔印任何候選臂方向）。

骨架 = BASE 混合分（引擎 z＋TabICL 頭馬 logit，權重只用之前折；即係 base 殘差結構：真實場數、馬數、賽日、
BASE 校準後機率）。同 evaluate.run_power 一樣嘅理想化模擬：真相 = BASE + τ·雜訊（τ 用
evaluate._calibrate_tau_for_effect 校到目標 Δll），按真相抽頭馬，判 Δll 賽日 bootstrap 95% 下界 > 0。
第二階段加 `--pred` 含 SHUF5：每場再加真實「多五欄雜訊重訓」嘅 Δll（BASE − SHUF5），即係重訓雜訊地板。

部件預算（合約 §6）：引擎分拎走五樣（或者逐樣）之後頭馬 log-loss 變幾多，只報絕對值。
決定點 E* = 0.5 × 五樣合計預算（寬鬆上限：TabICL 要喺引擎已經線性用咗嘅基礎上再攞返一半）。

  python3 power.py --features features_local.csv.gz --labels labels.csv.gz --pred <-61 pred.csv 或第一階段 pred.csv> [--out power.json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import common as C  # noqa: E402

ev = C.evaluate
ALLOWED = {"BASE", "SHUF5"}
FIXED_EFFECTS = (0.002, 0.005, 0.010)
OPEN_AT = 0.80      # E* PASS 率 ≥ 80% 先開；50–80% 冇特別理由，一樣停


def budget(df: pd.DataFrame) -> dict:
    """引擎分（ability/10，每折用之前折擬合溫度）拎走五樣前後嘅每場頭馬 nll 差，取絕對值。"""
    cols5 = list(C.OVERLAYS)
    work = df.assign(z_full=df["ability"] / 10.0, z_minus=(df["ability"] - df[cols5].sum(axis=1)) / 10.0)
    for c in cols5:
        work[f"z_no_{c}"] = (df["ability"] - df[c]) / 10.0
    full = C.race_nll_prior(work, ["z_full"])
    out = {"all5": abs(float((C.race_nll_prior(work, ["z_minus"]) - full).mean()))}
    for c in cols5:
        out[c] = abs(float((C.race_nll_prior(work, [f"z_no_{c}"]) - full).mean()))
    return {k: round(v, 6) for k, v in out.items()}


def log_softmax(scores: np.ndarray, codes: np.ndarray, n: int) -> np.ndarray:
    mx = np.full(n, -np.inf)
    np.maximum.at(mx, codes, scores)
    e = np.exp(scores - mx[codes])
    den = np.bincount(codes, weights=e, minlength=n)
    return scores - mx[codes] - np.log(den[codes])


def simulate(base: np.ndarray, codes: np.ndarray, race_day: np.ndarray, n_days: int, tau: float, *,
             sims: int, n_boot: int, rng: np.random.Generator, null_delta: np.ndarray | None) -> dict:
    n = int(codes.max()) + 1
    log_pb = log_softmax(base, codes, n)
    day_counts = np.bincount(race_day, minlength=n_days).astype(float)
    passes, means, ses = 0, np.empty(sims), np.empty(sims)
    for t in range(sims):
        log_pp = log_softmax(base + tau * rng.standard_normal(len(base)), codes, n)
        g = log_pp + rng.gumbel(size=len(base))          # Gumbel-max：每場按真相抽一匹頭馬
        gmax = np.full(n, -np.inf)
        np.maximum.at(gmax, codes, g)
        is_w = g == gmax[codes]
        delta = np.bincount(codes, weights=np.where(is_w, log_pp - log_pb, 0.0), minlength=n)
        if null_delta is not None:
            delta = delta + null_delta
        day_sums = np.bincount(race_day, weights=delta, minlength=n_days)
        b = rng.integers(0, n_days, size=(n_boot, n_days))
        bs = day_sums[b].sum(axis=1) / np.maximum(day_counts[b].sum(axis=1), 1.0)
        means[t], ses[t] = day_sums.sum() / n, bs.std(ddof=1)
        passes += int(np.percentile(bs, 2.5) > 0.0)
    return {"pass_rate": round(passes / sims, 4), "mean_sim_delta_ll": round(float(means.mean()), 6),
            "mean_day_se": round(float(ses.mean()), 6)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--features", required=True, help="build_table.py 嘅 features_local.csv.gz")
    ap.add_argument("--labels", required=True)
    ap.add_argument("--pred", required=True, help="只可以有 BASE（-61 原檔冇 arm 欄 = BASE）同 SHUF5")
    ap.add_argument("--sims", type=int, default=400)
    ap.add_argument("--boot", type=int, default=2000)
    ap.add_argument("--out")
    a = ap.parse_args(argv)

    P = C.load_pred(a.pred)
    arms = set(P["arm"])
    if not arms <= ALLOWED:
        raise SystemExit(f"功效預估唔准讀候選臂：{sorted(arms - ALLOWED)}")
    use = ["BASE", *(["SHUF5"] if "SHUF5" in arms else [])]
    F = pd.read_csv(a.features)
    L = pd.read_csv(a.labels)
    df = C.prepare_panel(F, L, P, use, extra_cols=list(C.OVERLAYS))

    base_all = C.prior_fold_scores(df, ["z", "lt_win_BASE"])
    ok = np.isfinite(base_all)
    sc = df.loc[ok].reset_index(drop=True)            # 已按 date, race_id, horse_no 排 → 每場連續
    base = base_all[ok]
    races, codes = np.unique(sc["race_id"].to_numpy(), return_inverse=True)
    # np.unique 按 race_id 字母排；race_id 以日期開頭，所以同日期次序一致，slices 連續
    bounds = np.flatnonzero(np.diff(codes)) + 1
    starts = np.concatenate([[0], bounds])
    ends = np.concatenate([bounds, [len(codes)]])
    if len(starts) != len(races) or np.any(np.diff(codes) < 0):
        raise RuntimeError("計分場唔連續")
    slices = list(zip(starts.tolist(), ends.tolist()))
    rdates = C.race_dates(sc).reindex(races)
    days = sorted(rdates.unique())
    race_day = rdates.map({d: i for i, d in enumerate(days)}).to_numpy(dtype=int)

    null_delta, null_summary = None, None
    if "SHUF5" in use:
        nd = C.race_nll_prior(df, ["z", "lt_win_BASE"]) - C.race_nll_prior(df, ["z", "lt_win_SHUF5"])
        null_delta = nd.reindex(races).to_numpy(dtype=float)
        if not np.isfinite(null_delta).all():
            raise RuntimeError("SHUF5 null 同計分場對唔齊")
        null_summary = {"mean": round(float(nd.mean()), 6), "race_sd": round(float(nd.std()), 6)}

    bud = budget(df)
    e_star = 0.5 * bud["all5"]
    effects = sorted({*FIXED_EFFECTS, round(e_star, 6), round(bud["all5"], 6)})
    rng = np.random.default_rng(C.SEED)
    rows = []
    for eff in effects:
        if eff <= 1e-5:
            rows.append({"effect": eff, "pass_rate": 0.0, "note": "預算≈0，唔使模擬"})
            continue
        tau = ev._calibrate_tau_for_effect(slices, base, float(eff), rng)
        r = simulate(base, codes, race_day, len(days), tau, sims=a.sims, n_boot=a.boot, rng=rng,
                     null_delta=null_delta)
        rows.append({"effect": eff, "tau": round(tau, 5), **r})
    se = [r["mean_day_se"] for r in rows if "mean_day_se" in r]
    mde80 = round(2.8016 * float(np.mean(se)), 5) if se else None
    star = next(r for r in rows if r["effect"] == round(e_star, 6))
    decision = "開" if star["pass_rate"] >= OPEN_AT else "停"
    res = {"experiment": C.EXPERIMENT_ID, "prediction_blind_to_candidates": True, "arms_read": use,
           "scored_races": int(len(races)), "scored_days": int(len(days)),
           "scored_range": [days[0], days[-1]], "budget_abs_nll_per_race": bud, "e_star": round(e_star, 6),
           "null_shuf5": null_summary, "effects": rows, "approx_mde_80": mde80,
           "decision": decision, "open_at": OPEN_AT,
           "caveat": "理想化上限：假設候選完全知道模擬訊號；真 TabICL 要自己學，功效更低。頭二有中、護欄、追市場未計入。"}
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    print(text)
    print(f"計分 {len(races)} 場／{len(days)} 賽日；五樣合計預算 |Δll| {bud['all5']:.5f}；E* {e_star:.5f}；"
          f"E* PASS 率 {star['pass_rate']:.0%}；約 80% 功效 MDE {mde80}"
          + ("；已加 SHUF5 重訓雜訊" if null_delta is not None else "；未加重訓雜訊（上限）"))
    print(f"功效結論：{decision}（E* PASS 率要 ≥ {OPEN_AT:.0%} 先開）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
