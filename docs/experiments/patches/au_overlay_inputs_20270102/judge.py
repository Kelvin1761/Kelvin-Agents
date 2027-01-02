#!/usr/bin/env python3
"""EXP-20270102-23 判決（睇結果前寫死；每階段只跑一次）。喺 repo 根目錄行：

  judge.py <pred.csv> <features_local.csv.gz> <labels.csv.gz> <out> [--ref61 <-61 pred.csv>] [--stage1 <第一階段 pred.csv>]

階段由 pred 入面嘅臂認：{BASE,SHUF5}=1（對數＋null，純分析）、{BASE,ALL5}=2（主判，要 --stage1）、
{BASE,ONLY_×5}=3（消融，Holm）。比較全部係「候選混合 vs BASE 混合」，兩邊各自只用之前折擬合權重。
第 2 階段重用 evaluate._evaluate_subset：arms 名 "engine" = BASE 混合、"mix" = ALL5 混合（只係借名）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path.cwd() / "docs/experiments/patches/au_overlay_inputs_20270102"))
import common as C  # noqa: E402

ev = C.evaluate
REPRO_MIN_AGREE = 0.99      # BASE 重跑同參考首選一致率
REPRO_MAX_DLL = 0.001       # BASE 重跑同參考混合 Δll 絕對值上限
HOLM_ALPHA = 0.025          # 單邊，對應 95% CI 下界 > 0


def detect_stage(arms) -> int:
    for s, want in C.STAGES.items():
        if set(arms) == set(want):
            return s
    raise SystemExit(f"認唔到階段：{sorted(arms)}")


def mix_nll(df: pd.DataFrame, arm: str) -> pd.Series:
    return C.race_nll_prior(df, ["z", f"lt_win_{arm}"])


def repro_check(F, L, P, ref_path) -> dict:
    """今次 BASE vs 參考 BASE（-61 原檔或者第一階段）：同一設定應該幾乎一樣。"""
    ref = C.load_pred(ref_path)
    ref = ref[ref["arm"] == "BASE"].assign(arm="REF")
    try:
        d = C.prepare_panel(F, L, pd.concat([P[P["arm"] == "BASE"], ref], ignore_index=True), ["BASE", "REF"])
    except ValueError as exc:
        return {"ok": False, "reason": str(exc)[:300]}
    agree = C.top_pick_agreement(d, "p_win_BASE", "p_win_REF")
    dll = float((mix_nll(d, "REF") - mix_nll(d, "BASE")).mean())
    ok = agree >= REPRO_MIN_AGREE and abs(dll) <= REPRO_MAX_DLL
    return {"ok": bool(ok), "top_pick_agreement": round(agree, 4), "mix_dll_ref_minus_base": round(dll, 6),
            "max_abs_dp_win": round(float((d["p_win_BASE"] - d["p_win_REF"]).abs().max()), 6)}


def null_check(F, L, P1) -> dict:
    """SHUF5 vs BASE：雜訊欄唔應該顯著「幫到手」；下界 > 0 = 尺失靈。"""
    d = C.prepare_panel(F, L, P1, C.STAGES[1])
    r = C.day_boot(mix_nll(d, "BASE") - mix_nll(d, "SHUF5"), C.race_dates(d))
    return {**r, "ok": bool(r["ci_low"] <= 0.0)}


def fmt(x: dict, k: float = 1.0) -> str:
    return f"{x['mean'] * k:+.4f} [{x['ci_low'] * k:+.4f}, {x['ci_high'] * k:+.4f}]"


def stage1(F, L, P, a) -> tuple[dict, list[str]]:
    if not a.ref61:
        raise SystemExit("第一階段要 --ref61（-61 pred.csv）")
    rep, nul = repro_check(F, L, P, a.ref61), null_check(F, L, P)
    lines = [f"BASE 重跑對 -61：{rep}",
             f"SHUF5 對 BASE（正＝雜訊幫到手）Δll {fmt(nul)}，{nul['races']} 場／{nul['days']} 賽日",
             "第一階段（純分析）：" + ("對數同 null 都正常，可以跑 power.py 第二輪" if rep["ok"] and nul["ok"]
                                  else "對數或者 null 唔過 → 尺失靈，停，唔開第二階段")]
    return {"stage": 1, "repro_vs_61": rep, "null_shuf5": nul}, lines


def stage2(F, L, P, a) -> tuple[dict, list[str]]:
    if not a.stage1:
        raise SystemExit("第二階段要 --stage1（第一階段 pred.csv）")
    P1 = C.load_pred(a.stage1)
    rep, nul = repro_check(F, L, P, a.stage1), null_check(F, L, P1)
    d = C.prepare_panel(F, L, P, C.STAGES[2])
    d["lt_b"], d["lt_c"], d["lt3_c"] = d["lt_win_BASE"], d["lt_win_ALL5"], d["lt_top3_ALL5"]
    arms = {"engine": ["z", "lt_b"], "mix": ["z", "lt_c"], "tabicl": ["lt_c"],
            "tabicl_top3": ["lt3_c"], "mix_win_top3": ["z", "lt_c", "lt3_c"]}
    r = ev._evaluate_subset(d, arms, C.KPI, n_boot=C.N_BOOT, seed=C.SEED, include_diagnostics=False)
    sb, sc = C.prior_fold_scores(d, arms["engine"]), C.prior_fold_scores(d, arms["mix"])
    ok = np.isfinite(sb)
    panel = d.loc[ok, ["race_id", "date", "horse_no", "finish_pos", "sp"]].assign(ability=sb[ok], score_mix=sc[ok])
    m3 = ev._compute_m3_market_check(panel)
    moved = 1.0 - C.top_pick_agreement(panel.assign(sb=sb[ok], sc=sc[ok]), "sb", "sc")

    c, g = r["comparisons"]["mix_vs_engine"], r["au_v2_guardrail_check"]
    prim, top2 = c["delta_ll"], c["delta_top2_any_hit"]
    checks = {
        "主指標": bool(prim["ci_low"] > 0.0 and top2["ci_high"] >= 0.0),
        "護欄": bool(g["auc_guardrail_passed"]),
        "追市場": bool(m3.get("skipped") is False and m3.get("paired_gap_change_point_le_0") is True),
        "尺有效": bool(rep["ok"] and nul["ok"]),
    }
    if not checks["尺有效"]:
        verdict = "判決：樣本分唔到（尺失靈：BASE 重跑對唔上或者 SHUF5 雜訊顯著幫到手；結果作廢，唔准換設定重跑救）"
    elif prim["ci_high"] < 0.0:
        verdict = "判決：REJECT（明顯變差）"
    elif all(checks.values()):
        verdict = "判決：值得再驗（過關：五樣獨立入欄頭馬 Δll 下界 > 0、護欄同追市場都過；同一段 dev 再睇，未上線、要 forward 確認同第三階段消融）"
    elif prim["ci_low"] > 0.0:
        verdict = "判決：REJECT（主指標過但 " + "、".join(k for k, v in checks.items() if not v) + " 唔過）"
    else:
        verdict = "判決：樣本分唔到"
    lines = [f"計分 {r['scored_races']} 場／{r['scored_days']} 賽日；ALL5 混合對 BASE 混合 頭馬 Δll {fmt(prim)}",
             *(f"{n} pp {fmt(c[k], 100)}" for k, n in (("delta_champion", "首選贏"), ("delta_top2_any_hit", "頭二有中"),
                                                      ("delta_good_positional", "Good"), ("delta_gold", "Gold"))),
             f"場內 AUC {fmt(g['all_pairwise_auc_delta'])}；首選變咗 {moved:.1%} 場",
             "合約 m3 差距變化 " + ("冇合資格樣本" if m3.get("skipped") else
                                f"{m3['paired_gap_change']}（{m3.get('common_races')} 場）｜市場尺 B {m3.get('paired_verdict')}"),
             f"尺有效：BASE 對第一階段 {rep}；SHUF5 null Δll {fmt(nul)}",
             f"四條：{checks}", verdict]
    return {"stage": 2, "eval": r, "m3": m3, "repro_vs_stage1": rep, "null_shuf5": nul,
            "top_pick_changed_share": round(moved, 4), "checks": checks, "arm_name_map":
            {"engine": "BASE 混合", "mix": "ALL5 混合"}}, lines


def stage3(F, L, P, a) -> tuple[dict, list[str]]:
    arms = C.STAGES[3]
    d = C.prepare_panel(F, L, P, arms)
    base, dates = mix_nll(d, "BASE"), C.race_dates(d)
    res = {x: C.day_boot(base - mix_nll(d, x), dates) for x in arms[1:]}
    adj = C.holm({x: v["p_le0"] for x, v in res.items()})
    passed = [x for x in res if adj[x] <= HOLM_ALPHA and res[x]["ci_low"] > 0.0]
    worse = [x for x in res if res[x]["ci_high"] < 0.0]
    if passed:
        verdict = "判決：值得再驗（過 Holm：" + "、".join(passed) + "；只係歸因，唔自動上線）"
    elif worse:
        verdict = "判決：REJECT（明顯變差：" + "、".join(worse) + "）"
    else:
        verdict = "判決：樣本分唔到（分唔開邊樣有用 → 照規矩分唔開就唔留）"
    lines = [f"{x}：Δll {fmt(v)}，Holm p {adj[x]}" for x, v in res.items()] + [verdict]
    return {"stage": 3, "singles": res, "holm": adj, "alpha_one_sided": HOLM_ALPHA}, lines


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pred")
    ap.add_argument("features")
    ap.add_argument("labels")
    ap.add_argument("out")
    ap.add_argument("--ref61")
    ap.add_argument("--stage1")
    a = ap.parse_args(argv)
    P = C.load_pred(a.pred)
    F = pd.read_csv(a.features)
    L = pd.read_csv(a.labels)
    stage = detect_stage(set(P["arm"]))
    payload, lines = {1: stage1, 2: stage2, 3: stage3}[stage](F, L, P, a)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"judge_stage{stage}.json").write_text(
        json.dumps({"experiment": C.EXPERIMENT_ID, **payload}, ensure_ascii=False, indent=1, default=str),
        encoding="utf-8")
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
