"""Unit tests for AU TabICL controls.py (EXP-20261222-41 aligned linear control)."""
from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

PATCH_DIR = Path(__file__).resolve().parent


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, PATCH_DIR / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ctl = _load("au_controls", "controls.py")
ev = _load("au_evaluate_for_controls", "evaluate.py")


def _synthetic_full_dataset(n_days: int = 102, races_per_day: int = 4, field_size: int = 6, seed: int = 19):
    rng = np.random.default_rng(seed)
    start = date(2026, 8, 5)
    feats, lbls, preds = [], [], []
    for i in range(n_days):
        d = (start + timedelta(days=i)).isoformat()
        for r in range(1, races_per_day + 1):
            rid = f"{d}|Track|R{r}"
            ability = rng.normal(60.0, 5.0, size=field_size)
            m_stab = ability + rng.normal(0.0, 2.0, size=field_size)
            f_form = ability + rng.normal(0.0, 2.0, size=field_size)
            signal = 0.5 * (f_form - f_form.mean()) / 5.0 + rng.normal(0.0, 0.5, size=field_size)
            logits = 0.15 * (ability - 60.0) + 0.5 * signal
            p_true = np.exp(logits - logits.max())
            p_true /= p_true.sum()
            order = list(rng.choice(field_size, size=field_size, replace=False, p=p_true))
            pos_of = {idx: rank + 1 for rank, idx in enumerate(order)}
            for idx in range(field_size):
                h = idx + 1
                feats.append({
                    "race_id": rid,
                    "date": d,
                    "horse_no": h,
                    "horse": f"H{h}",
                    "ability": float(ability[idx]),
                    "m_stability": float(m_stab[idx]),
                    "f_form_score": float(f_form[idx]),
                    "barrier": float(h),
                    "weight_kg": float(55.0 + idx * 0.5),
                    "distance_m": 1200,
                    "field_size": field_size,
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


def test_dead_heat_target_and_missing_label_denominator():
    rids = np.array(["R1", "R1", "R1", "R2", "R2", "R2"])
    pos = np.array([1.0, 1.0, np.nan, 2.0, 3.0, np.nan])
    y, has_win = ctl.build_dead_heat_target(rids, pos)
    assert list(y[:3]) == pytest.approx([0.5, 0.5, 0.0])
    assert list(has_win[:3]) == [True, True, True]
    assert list(y[3:]) == [0.0, 0.0, 0.0]
    assert list(has_win[3:]) == [False, False, False]


def test_standardize_by_train_ignores_future_outliers():
    Z = np.array([[1.0, 2.0], [-1.0, -2.0], [1000.0, -1000.0]])
    tr_mask = np.array([True, True, False])
    Z_std, sd = ctl.standardize_by_train(Z, tr_mask)
    assert sd[0] == pytest.approx(np.sqrt(2.0))
    assert sd[1] == pytest.approx(np.sqrt(8.0))
    # Changing the future row must not change training SD.
    Z2 = Z.copy()
    Z2[2] = [999999.0, -999999.0]
    _Z2_std, sd2 = ctl.standardize_by_train(Z2, tr_mask)
    assert np.allclose(sd, sd2)


def test_controls_matches_evaluate_mix_and_handles_dead_heat_and_missing_labels():
    feats, lbls, preds = _synthetic_full_dataset()
    # Add a dead heat in one scored race, a missing winner in another, and a missing non-winner.
    scored_rids = sorted(preds.loc[preds["fold"] >= 1, "race_id"].unique())
    lbls.loc[(lbls["race_id"] == scored_rids[0]) & (lbls["finish_pos"] == 2), "finish_pos"] = 1
    lbls.loc[(lbls["race_id"] == scored_rids[1]) & (lbls["finish_pos"] == 1), "finish_pos"] = np.nan
    lbls.loc[(lbls["race_id"] == scored_rids[2]) & (lbls["finish_pos"] == 6), "finish_pos"] = np.nan

    res_ev = ev.evaluate_predictions(feats, lbls, preds, n_boot=200, seed=20261222)
    res_ct = ctl.run_controls(feats, lbls, preds, ridge=0.002, n_boot=200, seed=20261222)

    assert res_ct["schema"] == "au-tabicl-controls/v2"
    assert res_ct["scored_races"] == res_ev["scored_races"]
    assert res_ct["dropped_missing_winner_races_scored"] == 1
    assert res_ct["missing_label_runners_in_eval"] == 1
    # Mix delta_ll must match evaluate.py identically on the same sample/seed/bootstrap.
    assert res_ct["comparisons"]["mix_vs_engine"]["delta_ll"]["mean"] == pytest.approx(
        res_ev["comparisons"]["mix_vs_engine"]["delta_ll"]["mean"], abs=1e-5
    )
    assert res_ct["full_dev_interpretation_only"] is True
    cols_out = {row["column"] for row in res_ct["feature_weights_full_dev"]}
    assert cols_out == {"ability", "m_stability", "f_form_score", "barrier", "weight_kg"}


def test_controls_cli_flags_and_holdout_guard(tmp_path):
    feats, lbls, preds = _synthetic_full_dataset(n_days=88, races_per_day=2)
    fp = tmp_path / "features.csv.gz"
    lp = tmp_path / "labels.csv.gz"
    pp = tmp_path / "pred.csv"
    out_json = tmp_path / "controls.json"
    feats.to_csv(fp, index=False, compression="gzip")
    lbls.to_csv(lp, index=False, compression="gzip")
    preds.to_csv(pp, index=False)

    rc = ctl.main([
        "--features", str(fp),
        "--labels", str(lp),
        "--pred", str(pp),
        "--out", str(out_json),
        "--bootstrap", "100",
    ])
    assert rc == 0
    assert out_json.is_file()

    bad_feats = feats.copy()
    bad_feats.loc[0, "date"] = "2026-11-24"
    with pytest.raises(RuntimeError):
        ctl.run_controls(bad_feats, lbls, preds, n_boot=50)
