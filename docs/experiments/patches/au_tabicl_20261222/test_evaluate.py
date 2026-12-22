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


def test_market_gap_change_and_missing_winner_distribution():
    feats, lbls, preds = _synthetic_dataset(n_days=90, races_per_day=2)
    race = preds.loc[preds['fold'] == 1, 'race_id'].iloc[0]
    lbls.loc[lbls['race_id'] == race, 'finish_pos'] = np.nan
    result = ev.evaluate_predictions(feats, lbls, preds, n_boot=20, seed=17)
    distribution = result['missing_winner_distribution']
    assert sum(distribution['scored_by_date'].values()) == 1
    assert sum(distribution['scored_by_venue'].values()) == 1
    assert distribution['scored_by_date_venue'][0]['venue'] == 'Track'
    gap = result['market_sp']['gap_change_mix_vs_engine']
    assert gap['races'] == result['market_sp']['sp_races']
    assert gap['ci_low'] <= gap['ci_high']


def _synthetic_variable_field_dataset(
    n_days: int = 102,
    races_per_day: int = 4,
    *,
    signal_strength: float = 0.6,
    pred_signal: float = 1.0,
    seed: int = 23,
):
    rng = np.random.default_rng(seed)
    start = date(2026, 8, 5)
    feats, lbls, preds = [], [], []
    for i in range(n_days):
        d = (start + timedelta(days=i)).isoformat()
        for r in range(1, races_per_day + 1):
            field_size = 6 if (r % 2 == 1) else 10
            rid = f"{d}|Track|R{r}"
            ability = rng.normal(60.0, 5.0, size=field_size)
            signal = rng.normal(0.0, 1.0, size=field_size)
            logits = 0.2 * (ability - 60.0) + signal_strength * signal
            p_true = np.exp(logits - logits.max())
            p_true /= p_true.sum()
            order = list(rng.choice(field_size, size=field_size, replace=False, p=p_true))
            pos_of = {idx: rank + 1 for rank, idx in enumerate(order)}
            pred_sig = signal if pred_signal > 0 else rng.normal(0.0, 1.0, size=field_size)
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
                    p_win = float(np.clip(1 / (1 + np.exp(-(pred_sig[idx] - 1.2))), 1e-3, 1 - 1e-3))
                    p_top3 = float(np.clip(1 / (1 + np.exp(-(pred_sig[idx] - 0.1))), 1e-3, 1 - 1e-3))
                    preds.append({
                        "race_id": rid,
                        "horse_no": h,
                        "date": d,
                        "fold": fold,
                        "p_win": p_win,
                        "p_top3": p_top3,
                    })
    return pd.DataFrame(feats), pd.DataFrame(lbls), pd.DataFrame(preds)


def test_top3_logloss_contract_v2_and_missing_labels():
    feats, lbls, preds = _synthetic_variable_field_dataset(n_days=102, races_per_day=4, seed=29)
    # Remove 3rd-place label in one scored race so it has < 3 labeled top-3 runners -> excluded from top3_logloss.
    scored_rids = sorted(preds.loc[preds["fold"] >= 1, "race_id"].unique())
    lbls_mod = lbls.copy()
    lbls_mod.loc[(lbls_mod["race_id"] == scored_rids[0]) & (lbls_mod["finish_pos"] == 3), "finish_pos"] = np.nan

    res = ev.evaluate_predictions(feats, lbls_mod, preds, n_boot=200, seed=20261222, null_draws=0)
    t3 = res["top3_logloss"]
    assert t3["skipped"] is False
    assert t3["diagnostic_only"] is True
    assert t3["excluded_lt3_top3_races"] == 1
    assert t3["scored_runners"] > 0
    # Contract sign convention: cand - engine < 0 means candidate is better.
    cmps = t3["comparisons_cand_minus_engine"]
    # 人造數據入面引擎訊號強過 TabICL：混合要贏引擎，亦要贏 TabICL 單獨。
    assert cmps["mix_top3_cal_vs_engine_cal"]["mean"] < 0.0
    assert cmps["mix_top3_cal_vs_engine_cal"]["mean"] < cmps["tabicl_cal_vs_engine_cal"]["mean"]
    assert "tabicl_raw_vs_engine_cal" in cmps
    assert 0.0 < cmps["mix_top3_cal_vs_engine_cal"]["p_dlogloss_ge0_boot"] <= 1.0
    assert "au_logloss_ruler" in t3["contract_alignment_note"]


def test_permutation_null_no_signal_p_not_small_and_deterministic():
    # Pure noise predictions unrelated to outcomes -> p-value must NOT be small.
    feats_n, lbls_n, preds_n = _synthetic_variable_field_dataset(
        n_days=102, races_per_day=4, signal_strength=0.0, pred_signal=0.0, seed=101,
    )
    res1 = ev.evaluate_predictions(feats_n, lbls_n, preds_n, n_boot=100, seed=20261222, null_draws=60)
    res2 = ev.evaluate_predictions(feats_n, lbls_n, preds_n, n_boot=100, seed=20261222, null_draws=60)
    nt1 = res1["null_test"]
    nt2 = res2["null_test"]
    assert nt1["skipped"] is False
    assert nt1["draws"] == 60
    assert len(nt1["null_values"]) == 60
    assert nt1["p_value"] > 0.10
    assert nt1["p_value"] == nt2["p_value"]
    assert nt1["null_values"] == nt2["null_values"]

    # Strong real signal -> p-value must be small.
    feats_s, lbls_s, preds_s = _synthetic_variable_field_dataset(
        n_days=102, races_per_day=4, signal_strength=0.8, pred_signal=1.0, seed=102,
    )
    res_s = ev.evaluate_predictions(feats_s, lbls_s, preds_s, n_boot=100, seed=20261222, null_draws=40)
    assert res_s["null_test"]["p_value"] < 0.05


def test_m3_market_check_and_existing_fields_unchanged(tmp_path):
    feats, lbls, preds = _synthetic_dataset(n_days=102, races_per_day=4, seed=7)
    res0 = ev.evaluate_predictions(feats, lbls, preds, n_boot=200, seed=20261222, null_draws=0)
    res1 = ev.evaluate_predictions(feats, lbls, preds, n_boot=200, seed=20261222, null_draws=20)

    # All original v2 top-level keys remain present and numerically identical regardless of null_draws.
    original_top_keys = (
        "schema", "bootstrap", "seed", "dropped_missing_ability_races",
        "dropped_missing_winner_races_total", "dropped_missing_winner_races_warmup",
        "dropped_missing_winner_races_scored", "missing_winner_distribution",
        "missing_label_runners_in_kept_races", "scored_races", "scored_days",
        "scored_date_range", "complete_races_scored", "partial_races_scored",
        "calibration_warmup_fold", "folds", "arms", "comparisons", "market_sp",
        "contract_verdict_leakage_gated", "contract_ranking_guardrails",
        "au_v2_guardrail_check", "proposal_check", "complete_races_sensitivity",
    )
    for k in original_top_keys:
        assert k in res1
    assert res0["arms"] == res1["arms"]
    assert res0["comparisons"] == res1["comparisons"]
    assert res0["market_sp"]["gap_change_mix_vs_engine"] == res1["market_sp"]["gap_change_mix_vs_engine"]
    assert res0["market_sp"]["gap_vs_sp"] == res1["market_sp"]["gap_vs_sp"]
    assert res0["null_test"]["skipped"] is True
    assert res1["null_test"]["skipped"] is False
    assert res1["null_test"]["draws"] == 20

    # New m3 market check metadata present.
    assert "m3_comparison_note" in res1["market_sp"]
    assert "gap_change_mix_vs_engine_m3_flags" in res1["market_sp"]
    m3 = res1["market_sp"]["gap_change_m3_exact"]
    assert m3["skipped"] is False
    assert m3["market_ruler_version"] == "m3"
    assert m3["internal_warmup_days"] == 20

    # CLI --null-draws flag works.
    fp = tmp_path / "features.csv.gz"
    lp = tmp_path / "labels.csv.gz"
    pp = tmp_path / "pred.csv"
    out_json = tmp_path / "eval.json"
    feats.to_csv(fp, index=False, compression="gzip")
    lbls.to_csv(lp, index=False, compression="gzip")
    preds.to_csv(pp, index=False)
    rc = ev.main([
        "--features", str(fp),
        "--labels", str(lp),
        "--pred", str(pp),
        "--out", str(out_json),
        "--bootstrap", "100",
        "--null-draws", "10",
    ])
    assert rc == 0
    import json
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["null_test"]["draws"] == 10
    assert payload["top3_logloss"]["skipped"] is False
