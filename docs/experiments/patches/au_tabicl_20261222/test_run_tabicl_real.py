"""Integration tests for AU TabICL run_tabicl.py real-data & leakage guards."""
from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

PATCH_DIR = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("au_run_tabicl", PATCH_DIR / "run_tabicl.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def _write_synthetic(tmp_path: Path, n_days: int = 80, include_holdout: bool = False):
    feat_rows = []
    lbl_rows = []
    start = date(2026, 8, 5)
    for i in range(n_days):
        d = (start + timedelta(days=i)).isoformat()
        if include_holdout and i == n_days - 1:
            d = "2026-11-24"
        for h in range(1, 6):
            rid = f"{d}|Test|1"
            feat_rows.append({
                "race_id": rid,
                "date": d,
                "horse_no": h,
                "horse": f"H{h}",
                "ability": float(70 - h * 2),
                "m_stability": float(65 - h),
                "barrier": h,
                "weight_kg": 56.0,
                "distance_m": 1200,
                "field_size": 5,
            })
            lbl_rows.append({
                "race_id": rid,
                "horse_no": h,
                "finish_pos": h,
                "sp": 2.0 + h,
            })
    fp = tmp_path / "features.csv.gz"
    lp = tmp_path / "labels.csv.gz"
    pd.DataFrame(feat_rows).to_csv(fp, index=False, compression="gzip")
    pd.DataFrame(lbl_rows).to_csv(lp, index=False, compression="gzip")
    return fp, lp


def test_real_data_pipeline_fake_mode_and_output_schema(tmp_path):
    fp, lp = _write_synthetic(tmp_path, n_days=80)
    out = tmp_path / "pred.csv"
    rc = m.main([
        "--features", str(fp),
        "--labels", str(lp),
        "--out", str(out),
        "--fake",
        "--warmup", "60",
        "--step", "14",
    ])
    assert rc == 0
    df = pd.read_csv(out)
    assert list(df.columns) == ["race_id", "horse_no", "date", "fold", "p_win", "p_top3"]
    assert df["fold"].nunique() == 2
    assert df["date"].min() >= "2026-10-04"
    assert df["p_win"].between(0.0, 1.0).all()
    assert df["p_top3"].between(0.0, 1.0).all()


def test_refuses_holdout_dates_and_forbidden_columns(tmp_path):
    fp, lp = _write_synthetic(tmp_path, n_days=75, include_holdout=True)
    with pytest.raises(RuntimeError):
        m.load_real_data(fp, lp, "2026-11-23")
    with pytest.raises(RuntimeError):
        m.load_real_data(fp, lp, "2026-11-24")

    fp2, lp2 = _write_synthetic(tmp_path, n_days=75, include_holdout=False)
    df = pd.read_csv(fp2)
    df["win_odds"] = 3.0
    bad_fp = tmp_path / "bad_features.csv.gz"
    df.to_csv(bad_fp, index=False, compression="gzip")
    with pytest.raises(ValueError):
        m.load_real_data(bad_fp, lp2, "2026-11-23")


def test_smoke_mode_runs():
    assert m.main(["--smoke"]) == 0
