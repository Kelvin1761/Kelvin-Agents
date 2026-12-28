#!/usr/bin/env python3
"""AU 混合底重擬本機判決（官方 au_logloss_ruler v2 ＋ market_ruler m3 ＋ 本機混合 offset 補充）。

用法：
  # 1. 睇結果前先跑功效預估（禁止傳 --pred，盲測）：
  python3 docs/experiments/patches/racing_blend_refit_20261228/judge_au.py --power \
      --features <features.csv.gz> --labels <labels.csv.gz> --tabicl-pred <tabicl_pred.csv> --out <dir>

  # 2. 正式判決（Colab pred.csv 下載返嚟之後，只跑一次）：
  python3 docs/experiments/patches/racing_blend_refit_20261228/judge_au.py \
      --pred <colab_pred.csv> --features <features.csv.gz> --labels <labels.csv.gz> \
      --tabicl-pred <tabicl_pred.csv> --out <dir>
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
REPO_ROOT = Path(os.environ.get("WC_REPO_ROOT") or HERE.parents[3])
AU_SCRIPTS = REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
SHARED_RACING = REPO_ROOT / ".agents/skills/shared_racing/scripts"
for _p in (HERE, AU_SCRIPTS, SHARED_RACING):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import au_logloss_ruler as L  # noqa: E402
import au_refit_remote as remote  # noqa: E402
import blend_receipt  # noqa: E402
import market_ruler  # noqa: E402
from refit_core import (  # noqa: E402
    DEFAULT_LAMBDAS,
    blend_delta_vectorized,
    build_dead_heat_target,
    center_within_race,
    encode_races,
    fit_shrunk_conditional_logit,
    logit_clip,
    select_lambda_timeforward,
    train_std,
)


def _to_ruler_races(df: pd.DataFrame, score_col: str) -> list[dict]:
    """轉做 au_logloss_ruler / market_ruler 共用嘅場次 JSON 格式（只收有限 finish_pos）。"""
    out = []
    for (d, rid), g in df.groupby(["date", "race_id"], sort=True):
        parts = str(rid).split("|")
        meeting = parts[1] if len(parts) >= 2 else str(rid)
        race_no = int(parts[2]) if len(parts) >= 3 and parts[2].isdigit() else 1
        rows = []
        for _, r in g.sort_values("horse_no").iterrows():
            fp = r.get("finish_pos")
            if pd.isna(fp) or not np.isfinite(float(fp)):
                continue
            sp = r.get("sp")
            sp_val = float(sp) if (sp is not None and pd.notna(sp) and np.isfinite(float(sp)) and float(sp) > 1.0) else None
            rows.append({"n": int(r["horse_no"]), "name": str(int(r["horse_no"])),
                         "ability": float(r[score_col]), "pos": int(round(float(fp))), "sp": sp_val})
        if rows:
            out.append({"date": str(d), "meeting": meeting, "race": race_no, "rows": rows})
    return L.eligible(out)


def _run_local_blend_offset_refit(feat: pd.DataFrame, tab_pred: pd.DataFrame,
                                  params: dict, *, lambdas=DEFAULT_LAMBDAS) -> pd.DataFrame:
    """本機補充診斷：因為 DOMAIN_COLUMNS['au'] 唔准上載 p_win 去 Colab，喺本機補做一套
    真正固定凍結 TabICL offset 嘅全 leaf walk-forward 重擬（同一批折、同一個 refit_core）。"""
    key = ["race_id", "horse_no"]
    m = feat.merge(tab_pred[key + ["fold", "p_win"]], on=key, how="left", validate="one_to_one")
    m = m.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)
    dates = m["date"].astype(str).to_numpy()
    _, rc = encode_races(m["race_id"].astype(str).to_numpy())
    ability = pd.to_numeric(m["ability"], errors="raise").to_numpy(dtype=float)
    pos = pd.to_numeric(m["finish_pos"], errors="coerce").to_numpy(dtype=float)
    p_win = pd.to_numeric(m["p_win"], errors="coerce").to_numpy(dtype=float)
    folds = pd.to_numeric(m["fold"], errors="coerce").to_numpy(dtype=float)

    v0_map = remote.effective_leaf_v0()
    X_l = m[list(remote.AU_LEAF_COLS)].apply(pd.to_numeric, errors="coerce").fillna(60.0).to_numpy(dtype=float)
    v0_l = np.array([v0_map[c] for c in remote.AU_LEAF_COLS], dtype=float)
    off_l = ability - (60.0 + (X_l - 60.0) @ v0_l)
    Z_l = center_within_race(X_l, rc)
    y, hw = build_dead_heat_target(rc, pos)

    n_races = int(rc.max()) + 1
    p_ok = np.isfinite(p_win) & (p_win >= 0.0) & (p_win <= 1.0)
    race_ok = np.bincount(rc, weights=(~p_ok).astype(float), minlength=n_races) == 0
    row_ok = race_ok[rc]
    lt = center_within_race(np.where(p_ok, logit_clip(np.where(p_ok, p_win, 0.5), params["clip"]), 0.0)[:, None], rc)[:, 0]
    scale_b = float(params["a"]) / 10.0

    scored_folds = sorted(int(f) for f in np.unique(folds[np.isfinite(folds)]))
    out_chunks = []
    for f in scored_folds:
        te_mask = (folds == f) & row_ok
        if not te_mask.any():
            continue
        te_start = dates[te_mask].min()
        tr_mask = (dates < te_start) & row_ok
        if not tr_mask.any():
            w = v0_l.copy()
        else:
            tr_u, tr_rc = np.unique(rc[tr_mask], return_inverse=True)
            tr_hw = hw[tr_u]
            Z_tr = Z_l[tr_mask] * scale_b
            off_tr = center_within_race((off_l[tr_mask] * scale_b + float(params["b"]) * lt[tr_mask])[:, None], tr_rc)[:, 0]
            sd_tr, _ = train_std(Z_tr)
            lam, _ = select_lambda_timeforward(Z_tr, tr_rc, dates[tr_mask], y[tr_mask], tr_hw, off_tr, v0_l, lambdas=lambdas)
            w, _ = fit_shrunk_conditional_logit(Z_tr, tr_rc, y[tr_mask], tr_hw, off_tr, v0_l, lam, sd=sd_tr)
        chunk = m.loc[te_mask, key].copy()
        chunk["ability_joint_on_blend_local"] = off_l[te_mask] + 60.0 + (X_l[te_mask] - 60.0) @ w
        out_chunks.append(chunk)
    return pd.concat(out_chunks, ignore_index=True) if out_chunks else pd.DataFrame(columns=key + ["ability_joint_on_blend_local"])


def _diag_full_window_nll(df: pd.DataFrame, base_col: str, cand_col: str, seed: int = 20261228) -> dict:
    """全計分窗診斷（避免 20 日 warm-up 吞走大部分賽日）：場內頭馬 Δll 同原始 SP 差距。"""
    work = df.copy()
    work["finish_pos"] = pd.to_numeric(work["finish_pos"], errors="coerce")
    rows = []
    for (d, rid), g in work.groupby(["date", "race_id"], sort=True):
        pos = g["finish_pos"].to_numpy(dtype=float)
        if not (np.isfinite(pos) & (pos == 1.0)).any():
            continue
        is_win = (pos == 1.0).astype(float)
        w_y = is_win / is_win.sum()
        def _win_nll(col: str) -> float:
            s = g[col].to_numpy(dtype=float) / 10.0
            s = s - s.max()
            return float(np.log(np.exp(s).sum()) - (s * w_y).sum())
        rec = {"date": str(d), "dl_win": _win_nll(cand_col) - _win_nll(base_col)}
        sp = pd.to_numeric(g["sp"], errors="coerce").to_numpy(dtype=float)
        if np.isfinite(sp).all() and (sp > 1.0).all():
            lp = np.log((1.0 / sp) / (1.0 / sp).sum())
            lp = lp - lp.max()
            rec["mkt_nll"] = float(np.log(np.exp(lp).sum()) - (lp * w_y).sum())
            rec["gap_base"] = _win_nll(base_col) - rec["mkt_nll"]
            rec["gap_cand"] = _win_nll(cand_col) - rec["mkt_nll"]
        rows.append(rec)
    if not rows:
        return {"races": 0}
    D = pd.DataFrame(rows)
    days = sorted(D["date"].unique())
    rng = np.random.default_rng(seed)
    day_sum = D.groupby("date")["dl_win"].agg(["sum", "count"]).to_numpy()
    idx = rng.integers(0, len(days), size=(2000, len(days)))
    bs = day_sum[idx, 0].sum(axis=1) / np.maximum(day_sum[idx, 1].sum(axis=1), 1.0)
    out = {
        "races": int(len(D)),
        "days": int(len(days)),
        "win_dll_cand_minus_base": [round(float(D["dl_win"].mean()), 6), round(float(np.percentile(bs, 2.5)), 6), round(float(np.percentile(bs, 97.5)), 6)],
    }
    if "gap_cand" in D.columns:
        sp_d = D.dropna(subset=["gap_cand"])
        out["raw_sp_gap_change_cand_minus_base"] = round(float((sp_d["gap_cand"] - sp_d["gap_base"]).mean()), 6)
        out["raw_sp_races"] = int(len(sp_d))
    return out


def _blend_series(df: pd.DataFrame, eng_col: str, params: dict) -> np.ndarray:
    _, rc = encode_races(df["race_id"].astype(str).to_numpy())
    raw = df[eng_col].to_numpy(dtype=float)
    prob = df["p_win"].to_numpy(dtype=float)
    return raw + blend_delta_vectorized(raw, prob, rc, params["a"], params["b"], params["engine_weight"], params["clip"])


def _run_power_blind(features_path: Path, labels_path: Path, tabicl_path: Path, out_dir: Path) -> dict:
    """預測盲測功效預估：只用 baseline 混合分同實測賽日波幅（唔讀候選 pred.csv）。"""
    params = blend_receipt.frozen()
    params["clip"] = blend_receipt.CLIP
    key = ["race_id", "horse_no"]
    feat = pd.read_csv(features_path)
    lab = pd.read_csv(labels_path)[key + ["finish_pos", "sp"]]
    tab = pd.read_csv(tabicl_path)[key + ["fold", "p_win"]]
    m = feat.merge(lab, on=key, how="left", validate="one_to_one").merge(tab, on=key, how="inner", validate="one_to_one")
    m["date"] = m["date"].astype(str)
    m["base_blended"] = _blend_series(m, "ability", params)
    races = _to_ruler_races(m, "base_blended")
    cals = L.calibrations(races, "v2")
    day_cnt = {}
    for r in races:
        if r["date"] in cals:
            day_cnt[r["date"]] = day_cnt.get(r["date"], 0) + len(r["rows"])
    out_dir.mkdir(parents=True, exist_ok=True)
    res = {
        "mode": "prediction_blind_power",
        "eligible_races_total": int(len(races)),
        "ruler_v2_scored_days_after_20d_warmup": int(len(day_cnt)),
        "ruler_v2_scored_runners": int(sum(day_cnt.values())),
        "market_ruler_min_days": market_ruler.MIN_DAYS,
        "note": "詳細功效曲線請同時用 shared_racing/scripts/power_precheck.py --platform au 喺 baseline_blended.json 跑。",
    }
    (out_dir / "au_power_blind.json").write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return res


def judge(pred_path: Path, features_path: Path, labels_path: Path, tabicl_path: Path,
          out_dir: Path, *, nnull: int = 200) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    params = blend_receipt.frozen()
    params["clip"] = blend_receipt.CLIP
    key = ["race_id", "horse_no"]

    feat = pd.read_csv(features_path)
    lab = pd.read_csv(labels_path)[key + ["finish_pos", "sp"]]
    tab = pd.read_csv(tabicl_path)[key + ["fold", "p_win"]]
    cand = pd.read_csv(pred_path)
    feat_lab = feat.merge(lab, on=key, how="left", validate="one_to_one")
    feat_lab["date"] = feat_lab["date"].astype(str)
    if feat_lab["date"].max() > remote.MAX_DEV_END:
        raise RuntimeError(f"holdout date detected: {feat_lab['date'].max()}")

    # 零改動核對
    merged = cand.merge(feat_lab[key + ["ability", "finish_pos", "sp"]], on=key, how="left", validate="one_to_one")
    merged = merged.merge(tab[key + ["p_win"]], on=key, how="inner", validate="one_to_one")
    max_zero = float(np.max(np.abs(merged["ability_base"].to_numpy(dtype=float) - merged["ability"].to_numpy(dtype=float))))
    if max_zero >= remote.ZERO_RECON_TOL:
        raise AssertionError(f"Colab ability_base != live ability: max_abs={max_zero}")

    # 本機補充：固定凍結 TabICL offset 嘅全 leaf 重擬
    local_bl = _run_local_blend_offset_refit(feat_lab, tab, params)
    merged = merged.merge(local_bl, on=key, how="left", validate="one_to_one")

    # 對所有 arm 混合凍結 TabICL p_win
    merged["base_blended"] = _blend_series(merged, "ability_base", params)
    merged["joint_blended"] = _blend_series(merged, "ability_joint", params)
    merged["dim_only_blended"] = _blend_series(merged, "ability_dim_only", params)
    if merged["ability_joint_on_blend_local"].notna().all():
        merged["joint_on_blend_local_blended"] = _blend_series(merged, "ability_joint_on_blend_local", params)
    else:
        merged["joint_on_blend_local_blended"] = merged["base_blended"]

    decomp_cols = [c for c in cand.columns if c.startswith("ability_free_")]
    for c in decomp_cols:
        merged[c + "_blended"] = _blend_series(merged, c, params)

    base_bl_races = _to_ruler_races(merged, "base_blended")
    joint_bl_races = _to_ruler_races(merged, "joint_blended")
    (out_dir / "baseline_blended.json").write_text(json.dumps({"races": base_bl_races}, ensure_ascii=False), encoding="utf-8")
    (out_dir / "joint_blended.json").write_text(json.dumps({"races": joint_bl_races}, ensure_ascii=False), encoding="utf-8")

    # ① H1 主判：正式 au_logloss_ruler v2 ＋ market_ruler m3
    v2_main = L.evaluate(base_bl_races, joint_bl_races, nnull=nnull, seed=0, version="v2")
    v21_diag = L.evaluate(base_bl_races, joint_bl_races, nnull=nnull, seed=0, version="v2.1")
    mkt = market_ruler.evaluate(base_bl_races, joint_bl_races, price_key="sp", since="2026-08-05")
    full_win_diag = _diag_full_window_nll(merged, "base_blended", "joint_blended")

    # 次要對照（唔入 Holm，唔替代 H1）
    dim_bl_races = _to_ruler_races(merged, "dim_only_blended")
    local_bl_races = _to_ruler_races(merged, "joint_on_blend_local_blended")
    base_eng_races = _to_ruler_races(merged, "ability_base")
    joint_eng_races = _to_ruler_races(merged, "ability_joint")
    secondary = {
        "dim_only_blended_vs_base_blended_v2": L.evaluate(base_bl_races, dim_bl_races, nnull=50, seed=0, version="v2"),
        "joint_on_blend_local_vs_base_blended_v2": L.evaluate(base_bl_races, local_bl_races, nnull=50, seed=0, version="v2"),
        "joint_on_blend_local_full_win_diag": _diag_full_window_nll(merged, "base_blended", "joint_on_blend_local_blended"),
        "pure_engine_joint_vs_base_v2": L.evaluate(base_eng_races, joint_eng_races, nnull=50, seed=0, version="v2"),
        "base_blended_vs_pure_engine_v2": L.evaluate(base_eng_races, base_bl_races, nnull=50, seed=0, version="v2"),
    }

    # ② 分拆（只作解釋，唔另判）
    decomp = {}
    for c in decomp_cols:
        grp = c.replace("ability_free_", "")
        dr = _to_ruler_races(merged, c + "_blended")
        decomp[grp] = {
            "dlogloss_v2": L.evaluate(base_bl_races, dr, nnull=0, seed=0, version="v2")["dlogloss"],
            "full_win_diag": _diag_full_window_nll(merged, "base_blended", c + "_blended"),
        }

    summary = {
        "platform": "au",
        "primary_arm": "joint_engine_then_blend",
        "zero_recon_max_abs": max_zero,
        "frozen_blend_sha256": params["frozen_sha256"],
        "primary_au_logloss_v2": v2_main,
        "primary_au_logloss_v21_diag": v21_diag,
        "primary_market_sp_m3": mkt,
        "primary_full_window_win_diag": full_win_diag,
        "secondary_not_primary": secondary,
        "decomposition_explanation_only": decomp,
        "caveat": "EXP-20261224-61 計分窗只有 36 賽日；au_logloss_ruler v2 同 market_ruler m3 各自 warm-up 20 日後淨餘 16 日（少於市場尺 MIN_DAYS=30）。",
    }
    (out_dir / "au_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--power", action="store_true", help="預測盲測功效預估（唔准傳 --pred）")
    ap.add_argument("--pred", type=Path)
    ap.add_argument("--features", required=True, type=Path)
    ap.add_argument("--labels", required=True, type=Path)
    ap.add_argument("--tabicl-pred", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--null", type=int, default=200)
    a = ap.parse_args(argv)
    if a.power:
        if a.pred is not None:
            raise ValueError("--power mode must NOT read candidate --pred")
        r = _run_power_blind(a.features, a.labels, a.tabicl_pred, a.out)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    if a.pred is None:
        raise ValueError("--pred is required when not in --power mode")
    s = judge(a.pred, a.features, a.labels, a.tabicl_pred, a.out, nnull=a.null)
    v = s["primary_au_logloss_v2"]
    gc = s["primary_market_sp_m3"].get("paired", {}).get("gap_change", {})
    print(f"AU 主判（au_logloss_ruler v2，{v.get('races')} 場／{v.get('days')} 日）：Δll={v.get('dlogloss')}｜verdict={v.get('verdict')} ({v.get('reason')})")
    print(f"AU 市場尺 m3 gap_change={gc.get('dll_per_race')} CI={gc.get('ci')}｜days={gc.get('days')}（注意：<30 日）")
    print(f"AU 全 36 日診斷：{s['primary_full_window_win_diag']}")
    closer = gc.get("dll_per_race") is not None and gc.get("dll_per_race") <= 0.0
    ok = v["verdict"] == "PASS" and (closer or s["primary_market_sp_m3"].get("paired", {}).get("verdict") == "PASS")
    print("判決：" + ("值得再驗（AU v2 PASS 且追市場唔變差；仍須連同 HKJC 做 Holm m=2 及新賽日確認）" if ok else "REJECT（AU 混合底全權重重擬未過正式 v2 尺／市場條件）"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
