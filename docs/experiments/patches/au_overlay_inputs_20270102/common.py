"""EXP-20270102-23 共用：臂定義＋面板＋折內校準（唯一一份；build_table／power／judge 共用）。

校準、softmax log-loss、SP 處理、名次解析全部直接用 `au_tabicl_20261222/evaluate.py`（D11 同一份），唔另寫。
五樣數值唔喺度計：由 `score_logic_data()` 寫出嘅 python_auto 欄攞（見 build_table.py）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

_HERE = Path(__file__).resolve().parent
if str(_HERE.parent / "au_tabicl_20261222") not in sys.path:
    sys.path.insert(0, str(_HERE.parent / "au_tabicl_20261222"))
import evaluate  # noqa: E402

EXPERIMENT_ID = "EXP-20270102-23"
DEV_START, DEV_END, HOLDOUT_START = evaluate.START, "2026-11-23", evaluate.HOLDOUT_START
# 同現行正式版（resources/au_tabicl_frozen.json、EXP-20261224-61）一樣，兩臂同種子同折
SEED, N_ESTIMATORS, WARMUP, STEP = 20261222, 2, 60, 14
TABICL_VERSION = "2.2.1"
N_BOOT = 10000
K = ["race_id", "horse_no"]
KPI = ("gold", "good_positional", "top2_any_hit", "champion")

# 上雲欄名 → 引擎 python_auto 欄（engine_core.py 回傳、replay_official.COMPONENTS 已記）
OVERLAYS = {
    "z_people_trainer_resid": "trainer_residual_feature",   # people_overlays.trainer_feature
    "z_people_prize_leaf": "people_prize_leaf_delta",       # people_overlays.prize_leaf_blend（R2）對綜合分嘅影響
    "z_age_old8": "old_horse_feature",                      # people_overlays.old_horse_feature
    "z_speed_wts": "winning_time_speed_feature",            # winning_time_speed.feature
    "z_wet_overlay": "wet_form_feature",                    # track_going.wet_overlay
}
SHUF_SUFFIX = "_shuf"
ARMS = {
    "BASE": [],
    "ALL5": list(OVERLAYS),
    "SHUF5": [c + SHUF_SUFFIX for c in OVERLAYS],
    **{"ONLY_" + c: [c] for c in OVERLAYS},
}
STAGES = {
    1: ["BASE", "SHUF5"],
    2: ["BASE", "ALL5"],
    3: ["BASE", *("ONLY_" + c for c in OVERLAYS)],
}


def load_pred(path) -> pd.DataFrame:
    """讀 pred.csv；-61 原檔冇 `arm` 欄 = BASE 設定。"""
    p = pd.read_csv(path)
    if "arm" not in p.columns:
        p.insert(0, "arm", "BASE")
    p["date"] = p["date"].astype(str)
    evaluate._check_dev_dates(p["date"], str(path))
    return p


def prepare_panel(features_df: pd.DataFrame, labels_df: pd.DataFrame, pred_df: pd.DataFrame,
                  arms, extra_cols=()) -> pd.DataFrame:
    """同 evaluate.evaluate_predictions 一樣嘅篩選（冇 ability／冇頭馬嘅場剔走），每臂一對 lt 欄。"""
    evaluate._check_dev_dates(features_df["date"].astype(str), "features")
    have = set(pred_df["arm"])
    missing = [a for a in arms if a not in have]
    if missing:
        raise ValueError(f"pred 冇呢啲臂：{missing}")
    merged = None
    for arm in arms:
        p = pred_df.loc[pred_df["arm"] == arm, ["race_id", "horse_no", "date", "fold", "p_win", "p_top3"]].copy()
        if p.empty or p.duplicated(K).any():
            raise ValueError(f"{arm} 冇行或者有重複馬匹")
        p["p_win"] = pd.to_numeric(p["p_win"], errors="raise")
        p["p_top3"] = pd.to_numeric(p["p_top3"], errors="raise")
        p = p.rename(columns={"p_win": f"p_win_{arm}", "p_top3": f"p_top3_{arm}"})
        if merged is None:
            merged = p
            continue
        merged = merged.merge(p, on=["race_id", "horse_no", "date", "fold"], how="outer", indicator=True)
        if (merged["_merge"] != "both").any():
            raise ValueError(f"{arm} 同其他臂嘅馬匹／日期／折唔一樣（唔係同折）")
        merged = merged.drop(columns="_merge")
    feat = features_df[["race_id", "horse_no", "date", "ability", *extra_cols]].copy()
    feat["date"] = feat["date"].astype(str)
    feat["ability"] = pd.to_numeric(feat["ability"], errors="coerce")
    lab = labels_df[["race_id", "horse_no", "finish_pos", "sp"]].copy()
    lab["finish_pos"] = evaluate._parse_finish_pos(lab["finish_pos"])
    lab["sp"] = pd.to_numeric(lab["sp"], errors="coerce")
    df = merged.merge(feat, on=["race_id", "horse_no", "date"], how="inner", validate="one_to_one")
    if len(df) != len(merged):
        raise ValueError(f"pred 有 {len(merged) - len(df)} 匹喺 features 搵唔到")
    df = df.merge(lab, on=K, how="left", validate="one_to_one")
    bad = set(df.loc[df["ability"].isna(), "race_id"])
    has_win = df.groupby("race_id")["finish_pos"].apply(lambda s: bool((s == 1).any()))
    bad |= set(has_win[~has_win].index)
    df = df[~df["race_id"].isin(bad)].copy()
    df["fold"] = df["fold"].astype(int)
    df["z"] = df["ability"] / 10.0
    sp = df["sp"].to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        df["mk"] = np.where((sp > 1.0) & np.isfinite(sp), -np.log(sp), np.nan)
    for arm in arms:
        df[f"lt_win_{arm}"] = evaluate._logit(df[f"p_win_{arm}"])
        df[f"lt_top3_{arm}"] = evaluate._logit(df[f"p_top3_{arm}"])
    df = df.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)
    df.attrs["dropped_races"] = len(bad)
    return df


def prior_fold_scores(df: pd.DataFrame, cols) -> np.ndarray:
    """逐折：權重只用之前折擬合（evaluate.fit_weights，同 _evaluate_subset 一樣）；第 0 折 = NaN。"""
    cols = list(cols)
    out = np.full(len(df), np.nan)
    folds = sorted(int(f) for f in df["fold"].unique())
    for k in folds[1:]:
        hist = df[df["fold"] < k]
        mask = (df["fold"] == k).to_numpy()
        if str(hist["date"].max()) >= str(df.loc[mask, "date"].min()):
            raise RuntimeError(f"fold {k} 校準洩漏")
        w = evaluate.fit_weights(hist, cols)
        out[mask] = df.loc[mask, cols].to_numpy(dtype=float) @ w
    return out


def race_nll_scores(df: pd.DataFrame, scores: np.ndarray) -> pd.Series:
    ok = np.isfinite(scores)
    sub = df.loc[ok]
    u, ix = np.unique(sub["race_id"].to_numpy(), return_inverse=True)
    win = sub["finish_pos"].to_numpy(dtype=float) == 1
    return pd.Series(evaluate.race_nll_from_arrays(scores[ok], ix, win, len(u)), index=u, dtype=float)


def race_nll_prior(df: pd.DataFrame, cols) -> pd.Series:
    return race_nll_scores(df, prior_fold_scores(df, cols))


def race_dates(df: pd.DataFrame) -> pd.Series:
    return df.groupby("race_id")["date"].first().astype(str)


def day_boot(values: pd.Series, dates: pd.Series, *, n_boot: int = N_BOOT, seed: int = SEED) -> dict:
    """賽日 cluster bootstrap（ratio of sums；同 evaluate.paired_day_bootstrap_ci 同種子同抽法），加單邊 p(≤0)。"""
    d = pd.DataFrame({"v": values, "d": dates.reindex(values.index)}).dropna()
    tmp = d.groupby("d", sort=True)["v"].agg(["sum", "count"]).to_numpy()
    n = len(tmp)
    if n < 2:
        raise ValueError("少過 2 個賽日，計唔到 CI")
    mean = float(tmp[:, 0].sum() / tmp[:, 1].sum())
    idx = np.random.default_rng(seed).integers(0, n, size=(n_boot, n))
    bs = tmp[idx, 0].sum(axis=1) / np.maximum(tmp[idx, 1].sum(axis=1), 1.0)
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return {"mean": round(mean, 6), "ci_low": round(float(lo), 6), "ci_high": round(float(hi), 6),
            "p_le0": round(float((1 + int((bs <= 0.0).sum())) / (n_boot + 1)), 6),
            "races": int(len(d)), "days": int(n)}


def holm(pvals: dict) -> dict:
    """Holm 逐步調整（單調）。"""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m, running, out = len(items), 0.0, {}
    for i, (k, p) in enumerate(items):
        running = max(running, min(1.0, (m - i) * float(p)))
        out[k] = round(running, 6)
    return out


def top_pick_agreement(df: pd.DataFrame, col_a: str, col_b: str) -> float:
    """每場最高分嗰匹（同分揀細馬號，因為 df 已按馬號排）一致嘅比例。"""
    a = df.loc[df.groupby("race_id")[col_a].idxmax(), ["race_id", "horse_no"]].set_index("race_id")["horse_no"]
    b = df.loc[df.groupby("race_id")[col_b].idxmax(), ["race_id", "horse_no"]].set_index("race_id")["horse_no"]
    return float((a == b.reindex(a.index)).mean())
