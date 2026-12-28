#!/usr/bin/env python3
"""AU 混合底重擬 Colab 腳本（只收 DOMAIN_COLUMNS['au'] 白名單欄；冇馬名、冇 SP、冇 p_win）。

本檔只喺 dev 期（2026-08-05..2026-11-23）跑嚴格 walk-forward（頭 60 賽日打底、每 14 曆日一折，
同 EXP-20261224-61 同一批折）。輸出：
  - `pred.csv`：每匹馬喺各計分折嘅純引擎基礎分、① 全 leaf 聯立重擬、dim-only 對照、② 逐維度分拆；
    本機 judge_au.py 再用凍結 TabICL p_win 混合，並用官方 au_logloss_ruler v2 ＋ market_ruler 判決。
  - `fit_meta.json`：每折 λ、係數變動摘要、零改動重建誤差核對。

`pack_au.py` 會將 `refit_core.py` 直接嵌入 `# === REFIT_CORE_IMPORT_* ===` 區塊，令 Colab 單檔自足。
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

# === REFIT_CORE_IMPORT_START ===
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
from refit_core import (  # noqa: E402
    DEFAULT_LAMBDAS,
    build_dead_heat_target,
    center_within_race,
    encode_races,
    fit_engine_temp,
    fit_shrunk_conditional_logit,
    select_lambda_timeforward,
    train_std,
)
# === REFIT_CORE_IMPORT_END ===

START = "2026-08-05"
MAX_DEV_END = "2026-11-23"
DEFAULT_WARMUP = 60
DEFAULT_STEP = 14
ZERO_RECON_TOL = 1e-6

FORBIDDEN_COL_RE = re.compile(
    r"(^|_)(odds|market|price|sp|bsp|result|results|profit|roi|pnl|verdict|flucs|opening|closing|starting|dividend)(_|$)"
)

# 現行 AU 引擎權重快照（由 au_racing_engine/dimensions.py 抄錄；pack_au.py 與測試會逐項斷言零偏差）
AU_S2_MULT = 0.177 / 0.108
AU_DIM_WEIGHTS = {
    "stability": 0.3356801031107793,
    "pace_perf": 0.08792517389716135 * AU_S2_MULT,
    "race_shape": 0.0,
    "jockey_trainer": 0.8417176483031119,
    "class_weight": 0.37591890388052396,
    "track": 0.09599163637133952,
    "form_line": 0.0,
    "preparation": 0.18651970492137235,
}
AU_DIM_FORMULAS = {
    "stability": (("form_quality_score", 1.0),),
    "pace_perf": (("pace_figure_score", 1.0),),
    "race_shape": (("pace_map_score", 1.0),),
    "jockey_trainer": (("jockey_score", 0.333333), ("trainer_score", 0.285714), ("jockey_horse_fit_score", 0.380952)),
    "class_weight": (("rating_score", 0.70), ("class_score", 0.15)),
    "track": (("track_score", 1.0),),
    "form_line": (("formline_score", 1.0),),
    "preparation": (("preparation_score", 0.5), ("trial_speed_score", 0.5)),
}
AU_LEAF_COLS = (
    "f_form_score", "f_trial_score", "f_sectional_score", "f_pace_map_score",
    "f_jockey_score", "f_trainer_score", "f_jockey_horse_fit_score", "f_class_score",
    "f_rating_score", "f_weight_score", "f_distance_score", "f_track_score",
    "f_formline_score", "f_consistency_score", "f_performance_quality_score",
    "f_health_score", "f_confidence_score", "f_pace_figure_score",
    "f_preparation_score", "f_form_quality_score", "f_trial_speed_score",
)
AU_DIM_COLS = tuple(f"m_{k}" for k in AU_DIM_WEIGHTS)

# ② 逐維度分拆群組（包含未入分／報告 leaf 歸入所屬維度，只作解釋，唔另判）
AU_DECOMP_GROUPS = {
    "stability": ("f_form_quality_score", "f_form_score", "f_performance_quality_score", "f_consistency_score"),
    "pace_perf": ("f_pace_figure_score", "f_sectional_score"),
    "race_shape": ("f_pace_map_score",),
    "jockey_trainer": ("f_jockey_score", "f_trainer_score", "f_jockey_horse_fit_score"),
    "class_weight": ("f_rating_score", "f_class_score", "f_weight_score", "f_distance_score"),
    "track": ("f_track_score",),
    "form_line": ("f_formline_score",),
    "preparation": ("f_preparation_score", "f_trial_speed_score", "f_trial_score"),
    "meta_health_conf": ("f_health_score", "f_confidence_score"),
}


def effective_leaf_v0() -> dict[str, float]:
    out = {c: 0.0 for c in AU_LEAF_COLS}
    for dim, coef in AU_DIM_WEIGHTS.items():
        if not coef:
            continue
        for leaf_key, share in AU_DIM_FORMULAS[dim]:
            col = f"f_{leaf_key}"
            if col in out:
                out[col] += float(coef) * float(share)
    return out


def make_folds(days, warmup: int = DEFAULT_WARMUP, step: int = DEFAULT_STEP):
    uniq = sorted(set(str(d) for d in days))
    if len(uniq) <= warmup:
        return
    start = date.fromisoformat(uniq[warmup])
    last = date.fromisoformat(uniq[-1])
    while start <= last:
        stop = start + timedelta(days=step)
        tr = [d for d in uniq if d < start.isoformat()]
        te = [d for d in uniq if start.isoformat() <= d < stop.isoformat()]
        if te:
            yield tr, te
        start = stop


def check_frame(df: pd.DataFrame) -> None:
    bad = [c for c in df.columns if FORBIDDEN_COL_RE.search(str(c).lower())]
    if bad:
        raise ValueError(f"AU refit input contains forbidden columns: {bad}")
    req = {"race_id", "date", "horse_no", "finish_pos", "ability", *AU_LEAF_COLS, *AU_DIM_COLS}
    miss = sorted(req - set(df.columns))
    if miss:
        raise ValueError(f"AU refit input missing columns: {miss}")
    ds = df["date"].astype(str)
    if ds.empty:
        raise ValueError("AU refit input is empty")
    if ds.min() < START or ds.max() > MAX_DEV_END:
        raise ValueError(f"AU refit dates outside dev [{START}, {MAX_DEV_END}]: {ds.min()}..{ds.max()}")
    if df.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("duplicate (race_id, horse_no) keys")


def run_refit(df: pd.DataFrame, *, warmup: int = DEFAULT_WARMUP, step: int = DEFAULT_STEP,
              lambdas=DEFAULT_LAMBDAS, allow_empty_folds: bool = False) -> tuple[pd.DataFrame, dict]:
    """嚴格 walk-forward 重擬 AU 引擎比重。回傳 (pred_df, meta)。"""
    check_frame(df)
    work = df.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True).copy()
    dates = work["date"].astype(str).to_numpy()
    _, race_codes = encode_races(work["race_id"].astype(str).to_numpy())
    ability = pd.to_numeric(work["ability"], errors="raise").to_numpy(dtype=float)
    pos = pd.to_numeric(work["finish_pos"], errors="coerce").to_numpy(dtype=float)

    # 建 leaf 矩陣（同 AU engine 一樣以 60 置中），並計算精確 offset 保留所有加成同捨入誤差
    v0_map = effective_leaf_v0()
    X_leaf = work[list(AU_LEAF_COLS)].apply(pd.to_numeric, errors="coerce").fillna(60.0).to_numpy(dtype=float)
    v0_leaf = np.array([v0_map[c] for c in AU_LEAF_COLS], dtype=float)
    pure_leaf = 60.0 + (X_leaf - 60.0) @ v0_leaf
    offset_leaf = ability - pure_leaf
    recon_leaf = offset_leaf + pure_leaf
    max_err_leaf = float(np.max(np.abs(recon_leaf - ability)))
    if max_err_leaf >= ZERO_RECON_TOL:
        raise RuntimeError(f"AU leaf zero-change reconstruction failed: {max_err_leaf}")

    X_dim = work[list(AU_DIM_COLS)].apply(pd.to_numeric, errors="coerce").fillna(60.0).to_numpy(dtype=float)
    v0_dim = np.array([AU_DIM_WEIGHTS[c[2:]] for c in AU_DIM_COLS], dtype=float)
    pure_dim = 60.0 + (X_dim - 60.0) @ v0_dim
    offset_dim = ability - pure_dim
    max_err_dim = float(np.max(np.abs((offset_dim + pure_dim) - ability)))
    if max_err_dim >= ZERO_RECON_TOL:
        raise RuntimeError(f"AU dim zero-change reconstruction failed: {max_err_dim}")

    Z_leaf = center_within_race(X_leaf, race_codes)
    Z_dim = center_within_race(X_dim, race_codes)
    Z_ab = center_within_race(ability[:, None], race_codes)[:, 0]
    y, has_win = build_dead_heat_target(race_codes, pos)

    fold_list = list(make_folds(dates, warmup=warmup, step=step))
    if not fold_list and not allow_empty_folds:
        raise ValueError(f"no walk-forward folds generated (days={len(set(dates))}, warmup={warmup})")

    col_idx = {c: i for i, c in enumerate(AU_LEAF_COLS)}
    rows = []
    meta_folds = []
    for fold_idx, (tr_days, te_days) in enumerate(fold_list):
        if max(tr_days) >= min(te_days):
            raise RuntimeError("fold temporal leakage detected")
        tr_mask = np.isin(dates, tr_days)
        te_mask = np.isin(dates, te_days)
        if not tr_mask.any() or not te_mask.any():
            continue
        # 訓練子集重編 race_codes 0..R_tr-1
        tr_rc_raw = race_codes[tr_mask]
        tr_u, tr_rc = np.unique(tr_rc_raw, return_inverse=True)
        tr_hw = has_win[tr_u]
        tr_y = y[tr_mask]
        tr_dates = dates[tr_mask]

        # 喺訓練段擬合引擎溫度 β0（raw/10 尺度），只用訓練段數據
        beta0 = fit_engine_temp(Z_ab[tr_mask], tr_rc, tr_y, tr_hw, scale=10.0)
        scale_leaf = beta0 / 10.0
        Z_l_tr = Z_leaf[tr_mask] * scale_leaf
        Z_d_tr = Z_dim[tr_mask] * scale_leaf
        off_l_tr = (offset_leaf[tr_mask] - np.mean(offset_leaf[tr_mask])) * scale_leaf
        off_l_tr = center_within_race(off_l_tr[:, None], tr_rc)[:, 0]
        off_d_tr = center_within_race((offset_dim[tr_mask] * scale_leaf)[:, None], tr_rc)[:, 0]

        sd_l, _ = train_std(Z_l_tr)
        sd_d, _ = train_std(Z_d_tr)

        # ① 主判：全部 leaf 聯立重擬（向 v0_leaf 收縮）
        lam_joint, lam_scores_joint = select_lambda_timeforward(
            Z_l_tr, tr_rc, tr_dates, tr_y, tr_hw, off_l_tr, v0_leaf, lambdas=lambdas,
        )
        w_joint, _ = fit_shrunk_conditional_logit(
            Z_l_tr, tr_rc, tr_y, tr_hw, off_l_tr, v0_leaf, lam_joint, sd=sd_l,
        )

        # 對照：dim-only（只放開 8 個外層維度，對比 EXP-20261127-33）
        lam_dim, lam_scores_dim = select_lambda_timeforward(
            Z_d_tr, tr_rc, tr_dates, tr_y, tr_hw, off_d_tr, v0_dim, lambdas=lambdas,
        )
        w_dim, _ = fit_shrunk_conditional_logit(
            Z_d_tr, tr_rc, tr_y, tr_hw, off_d_tr, v0_dim, lam_dim, sd=sd_d,
        )

        out = work.loc[te_mask, ["race_id", "horse_no", "date"]].copy()
        out["fold"] = fold_idx
        out["ability_base"] = ability[te_mask]
        out["ability_joint"] = offset_leaf[te_mask] + 60.0 + (X_leaf[te_mask] - 60.0) @ w_joint
        out["ability_dim_only"] = offset_dim[te_mask] + 60.0 + (X_dim[te_mask] - 60.0) @ w_dim

        # ② 逐維度分拆：只放開嗰一維屬下 leaf（只作解釋，唔另判）
        decomp_lams = {}
        decomp_deltas = {}
        for grp_name, grp_cols in AU_DECOMP_GROUPS.items():
            fmask = np.zeros(len(AU_LEAF_COLS), dtype=bool)
            for c in grp_cols:
                fmask[col_idx[c]] = True
            lam_g, _ = select_lambda_timeforward(
                Z_l_tr, tr_rc, tr_dates, tr_y, tr_hw, off_l_tr, v0_leaf, free_mask=fmask, lambdas=lambdas,
            )
            w_g, _ = fit_shrunk_conditional_logit(
                Z_l_tr, tr_rc, tr_y, tr_hw, off_l_tr, v0_leaf, lam_g, free_mask=fmask, sd=sd_l,
            )
            out[f"ability_free_{grp_name}"] = offset_leaf[te_mask] + 60.0 + (X_leaf[te_mask] - 60.0) @ w_g
            decomp_lams[grp_name] = lam_g
            decomp_deltas[grp_name] = {c: round(float(w_g[col_idx[c]] - v0_leaf[col_idx[c]]), 6) for c in grp_cols}

        rows.append(out)
        meta_folds.append({
            "fold": fold_idx,
            "train_range": [min(tr_days), max(tr_days)],
            "test_range": [min(te_days), max(te_days)],
            "train_rows": int(tr_mask.sum()),
            "test_rows": int(te_mask.sum()),
            "beta0_train": round(float(beta0), 6),
            "lambda_joint": lam_joint,
            "lambda_joint_cv": lam_scores_joint,
            "weights_joint": {c: round(float(w_joint[i]), 6) for i, c in enumerate(AU_LEAF_COLS)},
            "lambda_dim_only": lam_dim,
            "lambda_dim_only_cv": lam_scores_dim,
            "weights_dim_only": {c: round(float(w_dim[i]), 6) for i, c in enumerate(AU_DIM_COLS)},
            "decomp_lambdas": decomp_lams,
            "decomp_deltas": decomp_deltas,
        })

    pred = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    meta = {
        "platform": "au",
        "dev_bounds": [START, MAX_DEV_END],
        "warmup_days": warmup,
        "step_days": step,
        "lambdas": list(lambdas),
        "zero_recon_max_abs_leaf": max_err_leaf,
        "zero_recon_max_abs_dim": max_err_dim,
        "v0_leaf": {k: round(float(v), 8) for k, v in v0_map.items()},
        "v0_dim": {k: round(float(v), 8) for k, v in AU_DIM_WEIGHTS.items()},
        "folds": meta_folds,
        "note": "純引擎 walk-forward 重擬；Colab 唔收 p_win（DOMAIN_COLUMNS['au']）。由 judge_au.py 喺本機混合 TabICL 並用 au_logloss_ruler v2 判決。",
    }
    return pred, meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", nargs="*", help="本地測試用 CSV 路徑（唔傳就讀 /content/au_refit_*.csv）")
    ap.add_argument("--out", default="/content/pred.csv")
    ap.add_argument("--meta", default="/content/fit_meta.json")
    ap.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    ap.add_argument("--step", type=int, default=DEFAULT_STEP)
    a = ap.parse_args(argv)
    paths = a.input if a.input else sorted(glob.glob("/content/au_refit_*.csv"))
    if not paths:
        raise SystemExit("找不到輸入 CSV")
    df = pd.concat([pd.read_csv(p) for p in paths], ignore_index=True)
    pred, meta = run_refit(df, warmup=a.warmup, step=a.step)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pred.to_csv(a.out, index=False)
    Path(a.meta).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成 AU 重擬：{len(meta['folds'])} 折、{len(pred)} 匹；零改動誤差 {meta['zero_recon_max_abs_leaf']:.2e}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
