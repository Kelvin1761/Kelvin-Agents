"""Unit tests for AU TabICL evaluate.py (prior-fold calibration + blind power)."""
from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PATCH_DIR = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("au_evaluate", PATCH_DIR / "evaluate.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


def _synthetic_dataset(n_days: int = 100, races_per_day: int = 4, field_size: int = 6, seed: int = 7):
    rng = np.random.default_rng(seed)
    start = date(2026, 8, 5)
    feats, lbls, preds = [], [], []
    # 60 warmup + 3 folds of 14 days
    for i in range(n_days):
        d = (start + timedelta(days=i)).isoformat()
        for r in range(1, races_per_day + 1):
            rid = f"{d}|Track|R{r}"
            ability = rng.normal(60.0, 5.0, size=field_size)
            signal = rng.normal(0.0, 1.0, size=field_size)
            logits = 0.2 * (ability - 60.0) + 0.6 * signal
            p_true = np.exp(logits - logits.max())
            p_true /= p_true.sum()
            order = list(rng.choice(field_size, size=field_size, replace=False, p=p_true))
            pos_of = {idx: rank + 1 for rank, idx in enumerate(order)}
            for idx in range(field_size):
                h = idx + 1
                feats.append({
                    "race_id": rid,
                    "horse_no": h,
                    "date": d,
                    "ability": float(ability[idx]),
                })
                lbls.append({
                    "race_id": rid,
                    "horse_no": h,
                    "finish_pos": pos_of[idx],
                    "sp": float(np.clip(1.2 / p_true[idx], 1.1, 100.0)),
                })
                if i >= 60:
                    fold = (i - 60) // 14
                    p_win = float(np.clip(1 / (1 + np.exp(-(signal[idx] - 1.2))), 1e-3, 1 - 1e-3))
                    p_top3 = float(np.clip(1 / (1 + np.exp(-(signal[idx] - 0.1))), 1e-3, 1 - 1e-3))
                    preds.append({
                        "race_id": rid,
                        "horse_no": h,
                        "date": d,
                        "fold": fold,
                        "p_win": p_win,
                        "p_top3": p_top3,
                    })
    return pd.DataFrame(feats), pd.DataFrame(lbls), pd.DataFrame(preds)


def test_evaluate_predictions_strict_prior_fold_calibration():
    feats, lbls, preds = _synthetic_dataset(n_days=102, races_per_day=4)
    res = ev.evaluate_predictions(feats, lbls, preds, n_boot=200, seed=20261222)
    assert res["calibration_warmup_fold"] == 0
    assert res["scored_races"] > 0
    assert res["market_sp"]["sp_coverage_rate"] == 1.0
    assert "mix_vs_engine" in res["comparisons"]
    assert "delta_ll" in res["comparisons"]["mix_vs_engine"]
    for k in ("delta_gold", "delta_good_positional", "delta_top2_any_hit"):
        assert k in res["comparisons"]["mix_vs_engine"]
    # True signal was injected into p_win, so blend should beat engine.
    assert res["comparisons"]["mix_vs_engine"]["delta_ll"]["mean"] > 0.0
    # Verify scored folds did not leak future dates into calibration.
    assert res["folds"][0]["role"] == "calibration_warmup"
    assert all(f["role"] == "scored" for f in res["folds"][1:])


def test_power_mode_refuses_pred_and_is_monotone(tmp_path):
    feats, lbls, _preds = _synthetic_dataset(n_days=102, races_per_day=6)
    fp = tmp_path / "features.csv.gz"
    lp = tmp_path / "labels.csv.gz"
    pp = tmp_path / "poisoned_pred.csv"
    feats.to_csv(fp, index=False, compression="gzip")
    lbls.to_csv(lp, index=False, compression="gzip")
    pp.write_text("NOT,VALID,CSV", encoding="utf-8")

    # Passing --pred with --power must raise.
    with pytest.raises(ValueError):
        ev.main(["--power", "--features", str(fp), "--labels", str(lp), "--pred", str(pp)])

    # Without --pred, power succeeds even though poisoned_pred.csv exists on disk.
    out_json = tmp_path / "power.json"
    rc = ev.main([
        "--power",
        "--features", str(fp),
        "--labels", str(lp),
        "--out", str(out_json),
        "--effects", "0.005,0.010,0.015",
        "--sims", "40",
        "--bootstrap", "200",
        "--seed", "20261222",
    ])
    assert rc == 0
    import json
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["prediction_blind"] is True
    probs = [e["pass_probability"] for e in payload["effects"]]
    assert len(probs) == 3
    assert probs[0] <= probs[1] + 0.15
    assert probs[1] <= probs[2] + 0.15


def test_evaluate_missing_labels_denominator_missing_winner_and_guardrails():
    feats, lbls, preds = _synthetic_dataset(n_days=102, races_per_day=4, field_size=6, seed=11)
    # 1. Remove winner in one scored race (fold >= 1) and one warmup race (fold == 0).
    scored_rids = sorted(preds.loc[preds["fold"] >= 1, "race_id"].unique())
    warmup_rids = sorted(preds.loc[preds["fold"] == 0, "race_id"].unique())
    drop_winner_scored = scored_rids[0]
    drop_winner_warmup = warmup_rids[0]
    partial_keep = scored_rids[1]

    lbls_mod = lbls.copy()
    lbls_mod.loc[(lbls_mod["race_id"] == drop_winner_scored) & (lbls_mod["finish_pos"] == 1), "finish_pos"] = np.nan
    lbls_mod.loc[(lbls_mod["race_id"] == drop_winner_warmup) & (lbls_mod["finish_pos"] == 1), "finish_pos"] = np.nan
    # 2. Remove a non-winner in `partial_keep`: race stays in main sample with full softmax denominator.
    lbls_mod.loc[(lbls_mod["race_id"] == partial_keep) & (lbls_mod["finish_pos"] == 6), "finish_pos"] = np.nan

    total_scored_orig = int(preds.loc[preds["fold"] >= 1, "race_id"].nunique())
    res = ev.evaluate_predictions(feats, lbls_mod, preds, n_boot=200, seed=20261222)

    assert res["schema"] == "au-tabicl-eval/v2"
    assert res["dropped_missing_winner_races_scored"] == 1
    assert res["dropped_missing_winner_races_warmup"] == 1
    assert res["dropped_missing_winner_races_total"] == 2
    assert res["scored_races"] == total_scored_orig - 1
    assert res["partial_races_scored"] == 1
    assert res["complete_races_scored"] == total_scored_orig - 2
    assert res["missing_label_runners_in_kept_races"] == 1

    # Complete-race sensitivity excludes the partial race too.
    sens = res["complete_races_sensitivity"]
    assert sens["skipped"] is False
    assert sens["scored_races"] == total_scored_orig - 2

    # Contract verdict stays honestly leakage-gated when leakage_audit_passed=False.
    assert res["contract_verdict_leakage_gated"]["reason"] == "leakage_audit_failed"
    # Diagnostic ranking guardrails reuse shared_racing.model_evaluation_decision.
    diag = res["contract_ranking_guardrails"]
    assert diag["diagnostic_only_assuming_leakage_audit_passed"] is True
    assert "verdict" in diag["mix_vs_engine"]
    assert "primary" in diag["mix_vs_engine"]["detail"]
    assert "ranking" in diag["mix_vs_engine"]["detail"]
    assert "auc_guardrail_passed" in res["au_v2_guardrail_check"]

    # Power mode also tolerates missing-label / missing-winner races.
    pwr = ev.run_power(feats, lbls_mod, effects=(0.010,), sims=10, n_boot=100, seed=7)
    assert pwr["scored_races"] == total_scored_orig - 1
