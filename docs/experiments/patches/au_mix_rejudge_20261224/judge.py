#!/usr/bin/env python3
"""EXP-20261224-61 判決（睇結果前寫死）。judge.py <pred.csv> <features> <labels> <out>；喺 repo 根目錄行。"""
import json, sys
from pathlib import Path
import pandas as pd

sys.path.insert(0, str(Path.cwd() / "docs/experiments/patches/au_tabicl_20261222"))
import controls, evaluate  # noqa: E402

pred, feat, lab, out = (Path(x) for x in sys.argv[1:5])
F, L, P = pd.read_csv(feat), pd.read_csv(lab), pd.read_csv(pred)
r = evaluate.evaluate_predictions(F, L, P)
c = controls.run_controls(F, L[["race_id", "horse_no", "finish_pos", "sp"]], P)
out.mkdir(parents=True, exist_ok=True)
for name, d in (("eval_summary", r), ("controls", c)):
    (out / f"{name}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
m, g = r["comparisons"]["mix_vs_engine"], r["au_v2_guardrail_check"]
gap = r["market_sp"]["gap_change_mix_vs_engine"]
ok = {"主判決": r["proposal_check"]["proposal_pass"], "護欄": g["auc_guardrail_passed"] and g["gold_pp_gt_threshold"] and g["good_pp_gt_threshold"],
      "追市場": gap["mean"] <= 0}
f = lambda x, k=1: f"{x['mean']*k:+.4f} [{x['ci_low']*k:+.4f}, {x['ci_high']*k:+.4f}]"
print(f"計分 {r['scored_races']} 場／{r['scored_days']} 賽日；混合對引擎 Δll {f(m['delta_ll'])}")
for k, n in (("delta_champion", "首選贏"), ("delta_top2_any_hit", "頭二有中"), ("delta_good_positional", "Good"), ("delta_gold", "Gold")):
    print(n, "pp", f(m[k], 100))
print("AUC", f(g["all_pairwise_auc_delta"]), "｜對 SP 差距變化", f(gap), "｜null p", r["null_test"]["p_value"])
print("頭三 log-loss", f(r["top3_logloss"]["comparisons_cand_minus_engine"]["mix_top3_cal_vs_engine_cal"]), "｜市場尺 B", r["market_sp"]["gap_change_m3_exact"].get("paired_verdict"))
print("三條：", ok)
print("判決：" + ("三條都過，開決定卡問 Kelvin 試唔試上線（值得再驗）" if all(ok.values()) else "唔過，唔提早上線，等 EXP-20261222-43（樣本分唔到）"))
