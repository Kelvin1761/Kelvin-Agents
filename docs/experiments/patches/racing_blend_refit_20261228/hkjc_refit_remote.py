#!/usr/bin/env python3
"""HKJC 混合底重擬 Colab 腳本（只用 dev 2020-09-01..2024-07-31；冇賠率、冇 SP）。

設計對齊 EXP-20261216-13 與 EXP-20261222-38：
- 嚴格 walk-forward：首季 2020/21 只訓練；評估季 2021/22、2022/23、2023/24，每季擴窗、季內每 20 賽日重擬一次。
- 初出馬（debut==1）保持原始 `raw` 不變（同 EXP-20261216-13）。
- 非冗餘 18 欄基底 = 全部 17 個 `f_*` leaf ＋ `m_distance_fit`（避開 rank-15 共線）。
- ① H1 主判 `raw_joint_on_blend`：固定凍結 TabICL F2 混合 offset，全部 18 欄向現行權重 v0 收縮。
- 對照：`raw_joint_engine`（唔放 TabICL offset，用齊 2020/21 全季訓練）同 `raw_dim_only`（9 維度，固定 TabICL offset）。
- ② 分拆：`raw_free_<dim>` 只放開嗰一維屬下 leaf（固定 TabICL offset，只作解釋，唔另判）。

`pack_hkjc.py` 會將 `refit_core.py` 直接嵌入 `# === REFIT_CORE_IMPORT_* ===` 區塊，令 Colab 單檔自足。
"""
from __future__ import annotations

import argparse
import glob
import json
import re
import sys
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
    logit_clip,
    select_lambda_timeforward,
    train_std,
)
# === REFIT_CORE_IMPORT_END ===

DEV_START = "2020-09-01"
DEV_END = "2024-07-31"
EVAL_SEASONS = (2021, 2022, 2023)
REFIT_EVERY_DAYS = 20
ZERO_RECON_TOL = 1e-6

FORBIDDEN_COL_RE = re.compile(
    r"(^|_)(odds|market|price|sp|bsp|result|results|profit|roi|pnl|verdict|dividend)(_|$)"
)

# 現行 HKJC 凍結混合參數（同 resources/hkjc_model_blend.json 一致；pack_hkjc.py 與測試會逐項斷言）
HKJC_BLEND = {
    "a": 0.18444966,
    "b": 0.76332454,
    "beta0": 1.2664890248583673,
    "clip": 0.0001,
}

# 現行 HKJC 權重快照（由 hkjc_racing_engine/dimensions.py 抄錄；pack_hkjc.py 與測試會逐項斷言）
_CLASS_WEIGHT = 0.1428 + 0.0404 * 0.389
_CLASS_SHARE = 0.1428 * 0.75 / _CLASS_WEIGHT

HKJC_DIM_WEIGHTS = {
    "stability": 0.2451,
    "trainer_signal": 0.3296,
    "sectional": 0.1285,
    "race_shape": 0.1925,
    "horse_health": 0.0344,
    "trackwork": 0.0,
    "distance_fit": 0.02,      # centred 維度：raw += 0.02 * (m_distance_fit - 60)
    "form_line": 0.0699,
    "class_advantage": 0.0,
}
HKJC_DIM_FORMULAS = {
    "stability": (("form_score", 0.5 / 0.9), ("consistency_score", 0.4 / 0.9)),
    "trainer_signal": (("jockey_score", 0.55), ("trainer_score", 0.45)),
    "sectional": (("speed_score", 1.0),),
    "race_shape": (("race_shape_context_score", 1.0),),
    "horse_health": (("risk_score", 1.0),),
    "trackwork": (("trackwork_trend_score", 1.0),),
    "distance_fit": (("distance_fit_score", 1.0),),
    "form_line": (("formline_strength_score", 1.0),),
    "class_advantage": (("class_score", _CLASS_SHARE), ("weight_score", 1.0 - _CLASS_SHARE)),
}

# 非冗餘 18 欄基底：features_*.csv 冇 f_distance_fit_score，所以用 m_distance_fit 代替
HKJC_LEAF_COLS = (
    "f_class_score", "f_confidence_score", "f_consistency_score", "f_distance_score",
    "f_draw_score", "f_form_score", "f_formline_strength_score", "f_jockey_score",
    "f_margin_trend_score", "f_race_shape_context_score", "f_risk_score",
    "f_same_distance_signal_score", "f_speed_score", "f_track_going_score",
    "f_trackwork_trend_score", "f_trainer_score", "f_weight_score",
    "m_distance_fit",
)
HKJC_DIM_COLS = tuple(f"m_{k}" for k in HKJC_DIM_WEIGHTS)

# ② 逐維度分拆群組（只作解釋，唔另判）
HKJC_DECOMP_GROUPS = {
    "stability": ("f_form_score", "f_consistency_score", "f_margin_trend_score"),
    "trainer_signal": ("f_jockey_score", "f_trainer_score"),
    "sectional": ("f_speed_score",),
    "race_shape": ("f_race_shape_context_score", "f_draw_score"),
    "horse_health": ("f_risk_score",),
    "trackwork": ("f_trackwork_trend_score",),
    "distance_fit": ("m_distance_fit", "f_distance_score", "f_same_distance_signal_score"),
    "form_line": ("f_formline_strength_score",),
    "class_advantage": ("f_class_score", "f_weight_score"),
    "meta_going_conf": ("f_track_going_score", "f_confidence_score"),
}


def season_of(date_str: str) -> int:
    return int(date_str[:4]) if int(date_str[5:7]) >= 9 else int(date_str[:4]) - 1


def effective_basis_v0() -> dict[str, float]:
    out = {c: 0.0 for c in HKJC_LEAF_COLS}
    for dim, coef in HKJC_DIM_WEIGHTS.items():
        if not coef:
            continue
        if dim == "distance_fit":
            out["m_distance_fit"] += float(coef)
            continue
        for leaf_key, share in HKJC_DIM_FORMULAS[dim]:
            col = f"f_{leaf_key}"
            if col in out:
                out[col] += float(coef) * float(share)
    return out


def check_frame(df: pd.DataFrame) -> None:
    bad = [c for c in df.columns if FORBIDDEN_COL_RE.search(str(c).lower())]
    if bad:
        raise ValueError(f"HKJC refit input contains forbidden columns: {bad}")
    req = {"meeting", "race", "date", "n", "pos", "debut", "raw", "tabicl_p", *HKJC_LEAF_COLS, *HKJC_DIM_COLS}
    miss = sorted(req - set(df.columns))
    if miss:
        raise ValueError(f"HKJC refit input missing columns: {miss}")
    ds = df["date"].astype(str)
    if ds.empty:
        raise ValueError("HKJC refit input is empty")
    if ds.min() < DEV_START or ds.max() > DEV_END:
        raise ValueError(f"HKJC refit dates outside dev [{DEV_START}, {DEV_END}]: {ds.min()}..{ds.max()}")
    if df.duplicated(subset=["meeting", "race", "n"]).any():
        raise ValueError("duplicate (meeting, race, n) keys")


def _windows_for_seasons(dates: np.ndarray, seasons: tuple[int, ...] = EVAL_SEASONS,
                         step_days: int = REFIT_EVERY_DAYS) -> list[tuple[int, list[str], str]]:
    """產生 (season, test_days, train_cutoff_exclusive) 窗口。"""
    out = []
    uniq_days = sorted(set(str(d) for d in dates))
    for s in seasons:
        s_days = [d for d in uniq_days if season_of(d) == s]
        for start in range(0, len(s_days), step_days):
            block = s_days[start:start + step_days]
            if block:
                out.append((s, block, block[0]))
    return out


def run_refit(df: pd.DataFrame, *, lambdas=DEFAULT_LAMBDAS, fix_formline: bool = False,
              eval_seasons: tuple[int, ...] = EVAL_SEASONS, step_days: int = REFIT_EVERY_DAYS) -> tuple[pd.DataFrame, dict]:
    """嚴格 walk-forward 重擬 HKJC 引擎比重（非初出馬；初出馬原樣保留）。"""
    check_frame(df)
    work = df.sort_values(["date", "meeting", "race", "n"]).reset_index(drop=True).copy()
    dates = work["date"].astype(str).to_numpy()
    race_keys = (work["meeting"].astype(str) + "|" + work["race"].astype(str)).to_numpy()
    _, race_codes = encode_races(race_keys)
    raw = pd.to_numeric(work["raw"], errors="raise").to_numpy(dtype=float)
    pos = pd.to_numeric(work["pos"], errors="coerce").to_numpy(dtype=float)
    debut = pd.to_numeric(work["debut"], errors="coerce").fillna(0).to_numpy(dtype=float) > 0.5
    tab_p = pd.to_numeric(work["tabicl_p"], errors="coerce").to_numpy(dtype=float)

    v0_map = effective_basis_v0()
    X_leaf = work[list(HKJC_LEAF_COLS)].apply(pd.to_numeric, errors="coerce").fillna(60.0).to_numpy(dtype=float)
    v0_leaf = np.array([v0_map[c] for c in HKJC_LEAF_COLS], dtype=float)
    X_dim = work[list(HKJC_DIM_COLS)].apply(pd.to_numeric, errors="coerce").fillna(60.0).to_numpy(dtype=float)
    v0_dim = np.array([HKJC_DIM_WEIGHTS[c[2:]] for c in HKJC_DIM_COLS], dtype=float)

    # 非初出馬精確 offset 重建；初出馬一律唔郁（delta=0）
    non_debut = ~debut
    pure_leaf = 60.0 + (X_leaf - 60.0) @ v0_leaf
    offset_leaf = np.where(non_debut, raw - pure_leaf, raw)
    recon_leaf = np.where(non_debut, offset_leaf + pure_leaf, raw)
    max_err_leaf = float(np.max(np.abs(recon_leaf - raw)))
    if max_err_leaf >= ZERO_RECON_TOL:
        raise RuntimeError(f"HKJC leaf zero-change reconstruction failed: {max_err_leaf}")

    pure_dim = 60.0 + (X_dim - 60.0) @ v0_dim
    offset_dim = np.where(non_debut, raw - pure_dim, raw)
    recon_dim = np.where(non_debut, offset_dim + pure_dim, raw)
    max_err_dim = float(np.max(np.abs(recon_dim - raw)))
    if max_err_dim >= ZERO_RECON_TOL:
        raise RuntimeError(f"HKJC dim zero-change reconstruction failed: {max_err_dim}")

    # 初出馬嘅特徵偏離強制置 0，令場內條件 logit 只會調非初出馬嘅權重
    nd_col = non_debut[:, None].astype(float)
    Z_leaf_raw = (X_leaf - 60.0) * nd_col
    Z_dim_raw = (X_dim - 60.0) * nd_col
    Z_leaf = center_within_race(Z_leaf_raw, race_codes)
    Z_dim = center_within_race(Z_dim_raw, race_codes)
    Z_raw = center_within_race(raw[:, None], race_codes)[:, 0]
    y, has_win = build_dead_heat_target(race_codes, pos)

    # 預先計 TabICL logit(p)（只喺全場都有有效 tabicl_p 嘅場次標記 valid_blend_race）
    n_races = int(race_codes.max()) + 1
    p_valid = np.isfinite(tab_p) & (tab_p >= 0.0) & (tab_p <= 1.0)
    bad_in_race = np.bincount(race_codes, weights=(~p_valid).astype(float), minlength=n_races)
    blend_race_ok = bad_in_race == 0
    blend_row_ok = blend_race_ok[race_codes]
    lt_safe = np.where(p_valid, logit_clip(np.where(p_valid, tab_p, 0.5), HKJC_BLEND["clip"]), 0.0)
    lt_centered = center_within_race(lt_safe[:, None], race_codes)[:, 0]

    a_b, b_b, beta0_b = HKJC_BLEND["a"], HKJC_BLEND["b"], HKJC_BLEND["beta0"]
    scale_blend = a_b / 10.0  # 同混合公式 u = a*raw/10 + b*logit(p) 一致
    formline_idx = HKJC_LEAF_COLS.index("f_formline_strength_score")
    formline_dim_idx = HKJC_DIM_COLS.index("m_form_line")
    base_free_leaf = np.ones(len(HKJC_LEAF_COLS), dtype=bool)
    base_free_dim = np.ones(len(HKJC_DIM_COLS), dtype=bool)
    if fix_formline:
        base_free_leaf[formline_idx] = False
        base_free_dim[formline_dim_idx] = False

    col_idx = {c: i for i, c in enumerate(HKJC_LEAF_COLS)}
    windows = _windows_for_seasons(dates, seasons=eval_seasons, step_days=step_days)
    if not windows:
        raise ValueError("no HKJC walk-forward windows generated")

    def _subset_fit_prep(mask: np.ndarray):
        tr_u, tr_rc = np.unique(race_codes[mask], return_inverse=True)
        return tr_rc, has_win[tr_u], y[mask], dates[mask]

    rows = []
    meta_windows = []
    for win_idx, (s, te_days, cutoff) in enumerate(windows):
        if any(d < cutoff for d in te_days):
            raise RuntimeError("window cutoff ordering violated")
        te_mask = np.isin(dates, te_days)
        tr_eng_mask = dates < cutoff
        tr_bl_mask = (dates < cutoff) & blend_row_ok
        if not te_mask.any():
            continue
        if not tr_eng_mask.any():
            raise ValueError(f"no training rows strictly before {cutoff}")

        # ── A. 純引擎重擬（用齊 2020/21 全季起全部嚴格較早賽日）
        e_rc, e_hw, e_y, e_d = _subset_fit_prep(tr_eng_mask)
        beta_e = fit_engine_temp(Z_raw[tr_eng_mask], e_rc, e_y, e_hw, scale=10.0)
        sc_e = beta_e / 10.0
        Z_le = Z_leaf[tr_eng_mask] * sc_e
        off_le = center_within_race((offset_leaf[tr_eng_mask] * sc_e)[:, None], e_rc)[:, 0]
        sd_le, _ = train_std(Z_le)
        lam_eng, cv_eng = select_lambda_timeforward(
            Z_le, e_rc, e_d, e_y, e_hw, off_le, v0_leaf, free_mask=base_free_leaf, lambdas=lambdas,
        )
        w_eng, _ = fit_shrunk_conditional_logit(
            Z_le, e_rc, e_y, e_hw, off_le, v0_leaf, lam_eng, free_mask=base_free_leaf, sd=sd_le,
        )

        # ── B. 混合底重擬（固定凍結 TabICL offset：u = (a/10)·raw_cand + b·logit(p)）
        if tr_bl_mask.any():
            b_rc, b_hw, b_y, b_d = _subset_fit_prep(tr_bl_mask)
            Z_lb = Z_leaf[tr_bl_mask] * scale_blend
            Z_db = Z_dim[tr_bl_mask] * scale_blend
            off_lb = center_within_race((offset_leaf[tr_bl_mask] * scale_blend + b_b * lt_centered[tr_bl_mask])[:, None], b_rc)[:, 0]
            off_db = center_within_race((offset_dim[tr_bl_mask] * scale_blend + b_b * lt_centered[tr_bl_mask])[:, None], b_rc)[:, 0]
            sd_lb, _ = train_std(Z_lb)
            sd_db, _ = train_std(Z_db)

            lam_bl, cv_bl = select_lambda_timeforward(
                Z_lb, b_rc, b_d, b_y, b_hw, off_lb, v0_leaf, free_mask=base_free_leaf, lambdas=lambdas,
            )
            w_bl, _ = fit_shrunk_conditional_logit(
                Z_lb, b_rc, b_y, b_hw, off_lb, v0_leaf, lam_bl, free_mask=base_free_leaf, sd=sd_lb,
            )
            lam_dim, cv_dim = select_lambda_timeforward(
                Z_db, b_rc, b_d, b_y, b_hw, off_db, v0_dim, free_mask=base_free_dim, lambdas=lambdas,
            )
            w_dim, _ = fit_shrunk_conditional_logit(
                Z_db, b_rc, b_y, b_hw, off_db, v0_dim, lam_dim, free_mask=base_free_dim, sd=sd_db,
            )
            bl_fallback = False
        else:
            w_bl, lam_bl, cv_bl = v0_leaf.copy(), float(max(lambdas)), {"fallback_no_tabicl_train": 1.0}
            w_dim, lam_dim, cv_dim = v0_dim.copy(), float(max(lambdas)), {"fallback_no_tabicl_train": 1.0}
            bl_fallback = True

        out = work.loc[te_mask, ["meeting", "race", "date", "n"]].copy()
        out["season"] = s
        out["window"] = win_idx
        out["debut"] = debut[te_mask].astype(int)
        nd_te = non_debut[te_mask]
        out["raw_base"] = raw[te_mask]
        out["raw_joint_on_blend"] = np.where(nd_te, offset_leaf[te_mask] + 60.0 + (X_leaf[te_mask] - 60.0) @ w_bl, raw[te_mask])
        out["raw_joint_engine"] = np.where(nd_te, offset_leaf[te_mask] + 60.0 + (X_leaf[te_mask] - 60.0) @ w_eng, raw[te_mask])
        out["raw_dim_only"] = np.where(nd_te, offset_dim[te_mask] + 60.0 + (X_dim[te_mask] - 60.0) @ w_dim, raw[te_mask])

        # ② 逐維度分拆（固定 TabICL offset，只作解釋，唔另判）
        decomp_lams = {}
        decomp_deltas = {}
        for grp_name, grp_cols in HKJC_DECOMP_GROUPS.items():
            fmask = np.zeros(len(HKJC_LEAF_COLS), dtype=bool)
            for c in grp_cols:
                fmask[col_idx[c]] = True
            if fix_formline:
                fmask[formline_idx] = False
            if tr_bl_mask.any() and fmask.any():
                lam_g, _ = select_lambda_timeforward(
                    Z_lb, b_rc, b_d, b_y, b_hw, off_lb, v0_leaf, free_mask=fmask, lambdas=lambdas,
                )
                w_g, _ = fit_shrunk_conditional_logit(
                    Z_lb, b_rc, b_y, b_hw, off_lb, v0_leaf, lam_g, free_mask=fmask, sd=sd_lb,
                )
            else:
                lam_g, w_g = float(max(lambdas)), v0_leaf.copy()
            out[f"raw_free_{grp_name}"] = np.where(nd_te, offset_leaf[te_mask] + 60.0 + (X_leaf[te_mask] - 60.0) @ w_g, raw[te_mask])
            decomp_lams[grp_name] = lam_g
            decomp_deltas[grp_name] = {c: round(float(w_g[col_idx[c]] - v0_leaf[col_idx[c]]), 6) for c in grp_cols}

        rows.append(out)
        meta_windows.append({
            "window": win_idx,
            "season": s,
            "cutoff": cutoff,
            "test_range": [te_days[0], te_days[-1]],
            "train_rows_engine": int(tr_eng_mask.sum()),
            "train_rows_blend": int(tr_bl_mask.sum()),
            "blend_fallback": bl_fallback,
            "test_rows": int(te_mask.sum()),
            "beta_engine_train": round(float(beta_e), 6),
            "lambda_on_blend": lam_bl,
            "lambda_on_blend_cv": cv_bl,
            "weights_on_blend": {c: round(float(w_bl[i]), 6) for i, c in enumerate(HKJC_LEAF_COLS)},
            "lambda_engine": lam_eng,
            "lambda_engine_cv": cv_eng,
            "weights_engine": {c: round(float(w_eng[i]), 6) for i, c in enumerate(HKJC_LEAF_COLS)},
            "lambda_dim_only": lam_dim,
            "lambda_dim_only_cv": cv_dim,
            "weights_dim_only": {c: round(float(w_dim[i]), 6) for i, c in enumerate(HKJC_DIM_COLS)},
            "decomp_lambdas": decomp_lams,
            "decomp_deltas": decomp_deltas,
        })

    pred = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    meta = {
        "platform": "hkjc",
        "dev_bounds": [DEV_START, DEV_END],
        "eval_seasons": list(eval_seasons),
        "refit_every_days": step_days,
        "fix_formline": bool(fix_formline),
        "lambdas": list(lambdas),
        "blend_params_frozen": dict(HKJC_BLEND),
        "zero_recon_max_abs_leaf": max_err_leaf,
        "zero_recon_max_abs_dim": max_err_dim,
        "v0_leaf": {k: round(float(v), 8) for k, v in v0_map.items()},
        "v0_dim": {k: round(float(v), 8) for k, v in HKJC_DIM_WEIGHTS.items()},
        "windows": meta_windows,
        "note": "非初出馬重擬；初出馬原樣保留。2020/21 季冇完整 TabICL 預測，混合底重擬只用有 tabicl_p 嘅嚴格較早賽日（2020/21 oof＋前季 test）。回放 form_line 同 live 有已知差異（EXP-20261216-13）。",
    }
    return pred, meta


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", nargs="*", help="本地測試用 CSV 路徑（唔傳就讀 /content/hkjc_refit_*.csv）")
    ap.add_argument("--out", default="/content/pred.csv")
    ap.add_argument("--meta", default="/content/fit_meta.json")
    ap.add_argument("--fix-formline", action="store_true", help="敏感度選項：鎖定 f_formline_strength_score / m_form_line")
    a = ap.parse_args(argv)
    paths = a.input if a.input else sorted(glob.glob("/content/hkjc_refit_*.csv"))
    if not paths:
        raise SystemExit("找不到輸入 CSV")
    df = pd.concat([pd.read_csv(p) for p in paths], ignore_index=True)
    pred, meta = run_refit(df, fix_formline=a.fix_formline)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    pred.to_csv(a.out, index=False)
    Path(a.meta).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成 HKJC 重擬：{len(meta['windows'])} 窗、{len(pred)} 匹；零改動誤差 {meta['zero_recon_max_abs_leaf']:.2e}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
