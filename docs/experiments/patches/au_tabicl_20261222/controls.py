#!/usr/bin/env python3
"""EXP-20261222-40/41 linear control & interpretation tool (diagnostic only).

Aligns sample selection, dead-heat equal-split targets, prior-fold calibration,
missing-label denominator handling, and paired day-cluster bootstrap with
`evaluate.py`. Standardizes features using ONLY each fold's training-set SD.
Outputs a full-dev ridge weight table (for interpretation ONLY, never scored)
contrasted with the current AU engine's active ranking direction.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import minimize

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[3]
SHARED_RACING = REPO_ROOT / ".agents/skills/shared_racing"
AU_SCRIPTS = REPO_ROOT / ".agents/skills/au_racing/au_wong_choi_auto/scripts"
for _p in (HERE, SHARED_RACING):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from eval_metrics import race_metrics  # noqa: E402
from evaluate import (  # noqa: E402
    DEFAULT_BOOTSTRAP,
    DEFAULT_SEED,
    DEFAULT_STEP,
    DEFAULT_WARMUP,
    _check_dev_dates,
    _logit,
    _parse_finish_pos,
    paired_day_bootstrap_ci,
    race_nll_from_arrays,
)
from run_tabicl import check_feature_columns, folds  # noqa: E402

DEFAULT_RIDGE = 0.002


def build_dead_heat_target(race_ids: np.ndarray, finish_pos: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return `(y, has_winner_mask)` with dead-heat equal split `1/k` among winners.

    Missing-label runners (`NaN`) receive `y = 0.0` so they stay in the softmax
    denominator. Races with `k == 0` winners have `has_winner_mask = False`.
    """
    pos = np.asarray(finish_pos, dtype=float)
    is_win = pos == 1.0
    _, codes = np.unique(race_ids, return_inverse=True)
    n_races = int(codes.max()) + 1 if len(codes) else 0
    k = np.bincount(codes, weights=is_win.astype(float), minlength=n_races)
    has_winner_race = k > 0
    denom = np.where(has_winner_race, k, 1.0)[codes]
    y = np.where(is_win, 1.0 / denom, 0.0)
    return y, has_winner_race[codes]


def fit_conditional_logit(X: np.ndarray, race_ids: np.ndarray, y: np.ndarray, ridge: float = 0.0) -> np.ndarray:
    """Fit ridge-regularized conditional logit (dead-heat safe via fractional `y`)."""
    if len(X) == 0:
        raise ValueError("Cannot fit conditional logit on empty matrix")
    _, r = np.unique(race_ids, return_inverse=True)
    n = int(r.max()) + 1

    def obj(w: np.ndarray) -> tuple[float, np.ndarray]:
        u = X @ w
        mx = np.full(n, -np.inf, dtype=float)
        np.maximum.at(mx, r, u)
        e = np.exp(np.clip(u - mx[r], -60.0, 0.0))
        s = np.bincount(r, weights=e, minlength=n)
        q = e / np.maximum(s[r], 1e-300)
        loss = (np.log(np.maximum(s, 1e-300)).sum() + mx.sum() - (u * y).sum()) / n + ridge * float(w @ w)
        grad = X.T @ (q - y) / n + 2.0 * ridge * w
        return float(loss), grad

    res = minimize(obj, np.zeros(X.shape[1], dtype=float), jac=True, method="L-BFGS-B")
    return np.asarray(res.x, dtype=float)


def fit_nonneg_cal_weights(X: np.ndarray, race_ids: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Non-negative MLE softmax weights matching `evaluate.fit_weights` exactly."""
    _, r = np.unique(race_ids, return_inverse=True)
    n = int(r.max()) + 1

    def obj(w: np.ndarray) -> float:
        u = X @ w
        mx = np.full(n, -np.inf, dtype=float)
        np.maximum.at(mx, r, u)
        e = np.exp(np.clip(u - mx[r], -60.0, 0.0))
        s = np.bincount(r, weights=e, minlength=n)
        nll_i = -(np.log(e + 1e-300) - np.log(s[r] + 1e-300))
        k = np.bincount(r, weights=y, minlength=n)
        # Note: y already equals (1/n_win) for winners, so sum(y * nll_i) == dead-heat avg NLL.
        v = np.bincount(r, weights=y * nll_i, minlength=n)
        return float(np.nanmean(np.where(k > 0, v, np.nan)))

    x0 = np.full(X.shape[1], 0.5, dtype=float)
    res = minimize(obj, x0, method="L-BFGS-B", bounds=[(0.0, 20.0)] * X.shape[1])
    return np.asarray(res.x, dtype=float)


def standardize_by_train(Z_centered: np.ndarray, train_mask: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Compute column SD strictly on `train_mask` (`ddof=1`), guarding zero/NaN SD."""
    sub = Z_centered[train_mask]
    if len(sub) > 1:
        sd = np.std(sub, axis=0, ddof=1)
    else:
        sd = np.ones(Z_centered.shape[1], dtype=float)
    sd = np.where(np.isfinite(sd) & (sd > 1e-12), sd, 1.0)
    return Z_centered / sd, sd


def center_within_race(df: pd.DataFrame, cols: list[str]) -> np.ndarray:
    """Within-race demean over the FULL locked roster; missing deviations become 0.0."""
    raw = df[cols].apply(pd.to_numeric, errors="coerce")
    centered = raw - raw.groupby(df["race_id"]).transform("mean")
    return centered.fillna(0.0).to_numpy(dtype=float)


def _engine_direction_map(cols: list[str]) -> dict[str, dict[str, Any]]:
    """Inspect current AU engine registry for each feature column's active role/direction."""
    meta: dict[str, dict[str, Any]] = {}
    try:
        if str(AU_SCRIPTS) not in sys.path:
            sys.path.insert(0, str(AU_SCRIPTS))
        from au_racing_engine import dimensions as dims
    except Exception as exc:
        for c in cols:
            meta[c] = {
                "engine_role": f"unavailable ({type(exc).__name__})",
                "engine_effective_weight": None,
                "engine_direction": "?",
            }
        return meta

    leaf_eff: dict[str, float] = {}
    for spec in dims.DIMENSION_SPECS:
        if spec.coefficient is None or spec.coefficient == 0:
            continue
        for leaf_key, leaf_w in spec.leaves:
            leaf_eff[leaf_key] = leaf_eff.get(leaf_key, 0.0) + float(spec.coefficient) * float(leaf_w)

    report_only_leaves = set(dims.REPORT_ONLY_FEATURE_KEYS)
    matrix_weights = dict(dims.MATRIX_WEIGHTS)

    for c in cols:
        if c == "ability":
            meta[c] = {"engine_role": "composite_score", "engine_effective_weight": 1.0, "engine_direction": "+"}
        elif c.startswith("f_"):
            lk = c[2:]
            eff = leaf_eff.get(lk, 0.0)
            if abs(eff) > 0.0:
                meta[c] = {
                    "engine_role": "ranking_leaf",
                    "engine_effective_weight": round(eff, 6),
                    "engine_direction": "+" if eff > 0 else "-",
                }
            elif lk in report_only_leaves:
                meta[c] = {
                    "engine_role": "report_only_leaf",
                    "engine_effective_weight": 0.0,
                    "engine_direction": "0",
                }
            else:
                meta[c] = {
                    "engine_role": "unweighted_leaf",
                    "engine_effective_weight": 0.0,
                    "engine_direction": "0",
                }
        elif c.startswith("m_"):
            dk = c[2:]
            coef = float(matrix_weights.get(dk, 0.0))
            if abs(coef) > 0.0:
                meta[c] = {
                    "engine_role": "ranking_dimension",
                    "engine_effective_weight": round(coef, 6),
                    "engine_direction": "+" if coef > 0 else "-",
                }
            else:
                meta[c] = {
                    "engine_role": "report_only_dimension",
                    "engine_effective_weight": 0.0,
                    "engine_direction": "0",
                }
        elif c == "barrier":
            meta[c] = {
                "engine_role": "overlay_input (draw_feature, field>=8 inner +)",
                "engine_effective_weight": None,
                "engine_direction": "-",
            }
        elif c == "weight_kg":
            meta[c] = {
                "engine_role": "proxy_input (unrated handicap proxy)",
                "engine_effective_weight": None,
                "engine_direction": "0",
            }
        else:
            meta[c] = {"engine_role": "other", "engine_effective_weight": None, "engine_direction": "?"}
    return meta


def _direction_comparison(weight: float, engine_dir: str, tol: float = 1e-3) -> str:
    if engine_dir in ("?", ""):
        return "unknown"
    if abs(weight) < tol:
        return "near_zero"
    w_dir = "+" if weight > 0 else "-"
    if engine_dir == "0":
        return "new_nonzero"
    return "same" if w_dir == engine_dir else "opposite"


def run_controls(
    features_df: pd.DataFrame,
    labels_df: pd.DataFrame,
    pred_df: pd.DataFrame,
    *,
    ridge: float = DEFAULT_RIDGE,
    n_boot: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
    warmup: int = DEFAULT_WARMUP,
    step: int = DEFAULT_STEP,
) -> dict[str, Any]:
    """Run EXP-20261222-41 aligned linear control and full-dev interpretation weights."""
    _check_dev_dates(features_df["date"], "features")
    _check_dev_dates(pred_df["date"], "pred")

    feat_df = features_df.copy()
    feat_df["date"] = feat_df["date"].astype(str)
    feat_df["ability"] = pd.to_numeric(feat_df["ability"], errors="coerce")

    lbl_sub = labels_df[["race_id", "horse_no", "finish_pos", "sp"]].copy()
    lbl_sub["finish_pos"] = _parse_finish_pos(lbl_sub["finish_pos"])
    lbl_sub["sp"] = pd.to_numeric(lbl_sub["sp"], errors="coerce")

    pred_sub = pred_df[["race_id", "horse_no", "date", "fold", "p_win"]].copy()
    pred_sub["date"] = pred_sub["date"].astype(str)
    pred_sub["p_win"] = pd.to_numeric(pred_sub["p_win"], errors="raise")

    cols = [c for c in check_feature_columns(list(feat_df.columns)) if c not in ("distance_m", "field_size")]
    if not cols:
        raise ValueError("No feature columns left for linear control")

    # Join full locked roster with labels (left) and predictions (left) so warmup days
    # are available to train the linear model identically to TabICL.
    j = (
        feat_df.merge(lbl_sub, on=["race_id", "horse_no"], how="left", validate="one_to_one")
        .merge(pred_sub, on=["race_id", "horse_no", "date"], how="left", validate="one_to_one")
        .sort_values(["date", "race_id", "horse_no"])
        .reset_index(drop=True)
    )
    if j["ability"].isna().any():
        bad_ids = set(j.loc[j["ability"].isna(), "race_id"])
        dropped_missing_ability_races = len(bad_ids)
        j = j[~j["race_id"].isin(bad_ids)].reset_index(drop=True)
    else:
        dropped_missing_ability_races = 0

    rid = j["race_id"].to_numpy()
    days = j["date"].to_numpy()
    pos = j["finish_pos"].to_numpy(dtype=float)
    y, has_winner = build_dead_heat_target(rid, pos)

    # Track missing-winner counts overall and in eval window (fold >= 0).
    race_first = j.groupby("race_id", sort=False).first()
    race_has_win = pd.Series(has_winner, index=j.index).groupby(j["race_id"], sort=False).first()
    dropped_mw_total = int((~race_has_win).sum())
    eval_fold_ids = sorted(int(f) for f in j["fold"].dropna().unique())
    if len(eval_fold_ids) < 2:
        raise ValueError("Need at least 2 folds in pred.csv (first fold calibrates, remaining folds are scored)")
    warmup_fold = eval_fold_ids[0]
    race_fold = race_first["fold"]
    dropped_mw_warmup = int(((~race_has_win) & (race_fold == warmup_fold)).sum())
    dropped_mw_scored = int(((~race_has_win) & race_fold.notna() & (race_fold != warmup_fold)).sum())

    Z_centered = center_within_race(j, cols)
    ab = (j["ability"] / 10.0).to_numpy(dtype=float)
    j["mk"] = np.where((j["sp"] > 1.0) & np.isfinite(j["sp"]), -np.log(j["sp"]), np.nan)

    # Walk-forward linear predictions using training-only SD per fold.
    fold_list = list(folds(days, warmup=warmup, step=step))
    if len(fold_list) < 2:
        raise ValueError(f"Insufficient race days for linear walk-forward (warmup={warmup}, step={step})")
    lin = np.full(len(j), np.nan, dtype=float)
    fold_sds: dict[int, list[float]] = {}
    for fold_idx, (tr_days, te_days) in enumerate(fold_list):
        if max(tr_days) >= min(te_days):
            raise RuntimeError(f"Linear fold leakage detected at fold {fold_idx}")
        tr_m = np.isin(days, tr_days) & has_winner
        te_m = np.isin(days, te_days)
        Z_std, sd = standardize_by_train(Z_centered, tr_m)
        w = fit_conditional_logit(Z_std[tr_m], rid[tr_m], y[tr_m], ridge=ridge)
        lin[te_m] = Z_std[te_m] @ w
        fold_sds[fold_idx] = [round(float(x), 6) for x in sd]

    j["lin"] = lin
    j["z"] = ab

    # Evaluation subset: strictly matches evaluate.py (has pred, finite ability, has winner).
    ev_df = j[j["fold"].notna() & j["lin"].notna() & has_winner].copy().reset_index(drop=True)
    if ev_df.empty:
        raise ValueError("No overlapping evaluation rows with winner across features, labels, and pred")
    ev_df["lt_win"] = _logit(ev_df["p_win"].to_numpy(dtype=float))

    rng = np.random.default_rng(seed)
    perm = ev_df["lt_win"].to_numpy(dtype=float).copy()
    for _rid, idx in ev_df.groupby("race_id", sort=True).groups.items():
        arr_idx = np.asarray(list(idx), dtype=int)
        perm[arr_idx] = rng.permutation(perm[arr_idx])
    ev_df["perm"] = perm

    ev_folds = sorted(int(f) for f in ev_df["fold"].unique())
    if len(ev_folds) < 2:
        raise ValueError("Need at least 2 overlapping evaluation folds")
    ev_warmup = ev_folds[0]

    arms = {
        "linear_all_fields": ["lin"],
        "linear_plus_tabicl": ["lin", "lt_win"],
        "mix": ["z", "lt_win"],
        "tabicl": ["lt_win"],
        "null_shuffled_tabicl": ["z", "perm"],
    }
    kpi_keys = ("gold", "good_positional", "top2_any_hit", "champion")

    race_records: list[dict[str, Any]] = []
    for fid in ev_folds:
        if fid == ev_warmup:
            continue
        hist = ev_df[ev_df["fold"] < fid]
        test = ev_df[ev_df["fold"] == fid].copy()
        if str(hist["date"].max()) >= str(test["date"].min()):
            raise RuntimeError(f"Calibration fold leakage detected at fold {fid}")

        h_rid = hist["race_id"].to_numpy()
        h_y, _ = build_dead_heat_target(h_rid, hist["finish_pos"].to_numpy(dtype=float))

        all_arms = {"engine": ["z"], **arms}
        nll_map: dict[str, dict[str, float]] = {}
        for name, acols in all_arms.items():
            w = fit_nonneg_cal_weights(hist[acols].to_numpy(dtype=float), h_rid, h_y)
            t_scores = test[acols].to_numpy(dtype=float) @ w
            test[f"score_{name}"] = t_scores
            u_r, t_codes = np.unique(test["race_id"].to_numpy(), return_inverse=True)
            win_mask = test["finish_pos"].to_numpy(dtype=float) == 1.0
            vals = race_nll_from_arrays(t_scores, t_codes, win_mask, len(u_r))
            nll_map[name] = {str(r): float(v) for r, v in zip(u_r, vals)}

        sp_ok = test.groupby("race_id")["mk"].apply(lambda x: x.notna().all())
        sp_valid_ids = set(sp_ok[sp_ok].index)
        sp_nll_map: dict[str, float] = {}
        if sp_valid_ids:
            sp_sub = test[test["race_id"].isin(sp_valid_ids)]
            u_sr, s_codes = np.unique(sp_sub["race_id"].to_numpy(), return_inverse=True)
            win_sm = sp_sub["finish_pos"].to_numpy(dtype=float) == 1.0
            sv = race_nll_from_arrays(sp_sub["mk"].to_numpy(dtype=float), s_codes, win_sm, len(u_sr))
            sp_nll_map = {str(r): float(v) for r, v in zip(u_sr, sv)}

        for r_id, g in test.groupby("race_id", sort=True):
            pos_map = {
                int(n): int(q)
                for n, q in zip(g["horse_no"], g["finish_pos"])
                if pd.notna(q)
            }
            if 1 not in pos_map.values():
                continue
            actual_top3 = [n for n, q in pos_map.items() if q <= 3]
            rec: dict[str, Any] = {
                "race_id": str(r_id),
                "date": str(g["date"].iloc[0]),
                "fold": fid,
                "nll_sp": sp_nll_map.get(str(r_id), np.nan),
            }
            for name in all_arms:
                rec[f"nll_{name}"] = nll_map[name][str(r_id)]
                ranked = g.sort_values([f"score_{name}", "horse_no"], ascending=[False, True])
                em = race_metrics(
                    list(ranked["horse_no"].astype(int)),
                    actual_top3,
                    actual_pos=pos_map,
                    field_size=int(len(g)),
                )
                for k in kpi_keys:
                    rec[f"{k}_{name}"] = float(em[k])
            race_records.append(rec)

    D = pd.DataFrame(race_records)
    if D.empty:
        raise ValueError("No scored races with matched winners in controls")
    u_days = sorted(D["date"].unique())
    boot_rng = np.random.default_rng(seed)
    boot_idx = boot_rng.integers(0, len(u_days), size=(n_boot, len(u_days))) if len(u_days) > 1 else None

    def ci_all(series: pd.Series) -> dict[str, Any]:
        return paired_day_bootstrap_ci(series, D["date"], n_boot=n_boot, seed=seed, boot_indices=boot_idx)

    comparisons: dict[str, Any] = {}
    for name in arms:
        comparisons[f"{name}_vs_engine"] = {
            "delta_ll": ci_all(D["nll_engine"] - D[f"nll_{name}"]),
            **{f"delta_{k}": ci_all(D[f"{k}_{name}"] - D[f"{k}_engine"]) for k in kpi_keys},
        }
    comparisons["tabicl_on_top_of_linear"] = ci_all(D["nll_linear_all_fields"] - D["nll_linear_plus_tabicl"])
    comparisons["mix_minus_linear"] = ci_all(D["nll_linear_all_fields"] - D["nll_mix"])

    sp_df = D.dropna(subset=["nll_sp"]).copy()
    if not sp_df.empty:
        sp_days = sorted(sp_df["date"].unique())
        sp_idx = boot_rng.integers(0, len(sp_days), size=(n_boot, len(sp_days))) if len(sp_days) > 1 else None
        sp_summary: dict[str, Any] = {
            "sp_races": int(len(sp_df)),
            "sp_days": int(len(sp_days)),
            "sp_coverage_rate": round(len(sp_df) / len(D), 4),
            "mean_nll_sp": round(float(sp_df["nll_sp"].mean()), 6),
            "gap_vs_sp": {
                a: paired_day_bootstrap_ci(
                    sp_df[f"nll_{a}"] - sp_df["nll_sp"],
                    sp_df["date"],
                    n_boot=n_boot,
                    seed=seed,
                    boot_indices=sp_idx,
                )
                for a in ("engine", "linear_all_fields", "linear_plus_tabicl", "mix", "tabicl")
            },
        }
    else:
        sp_summary = {"sp_races": 0, "sp_days": 0, "sp_coverage_rate": 0.0, "mean_nll_sp": None, "gap_vs_sp": {}}

    # Full-dev fit STRICTLY for interpretation (never scored).
    Z_full_std, full_sd = standardize_by_train(Z_centered, has_winner)
    w_full = fit_conditional_logit(Z_full_std[has_winner], rid[has_winner], y[has_winner], ridge=ridge)
    eng_meta = _engine_direction_map(cols)
    weights_table = []
    for c, wt, sd_val in zip(cols, w_full, full_sd):
        info = eng_meta[c]
        weights_table.append({
            "column": c,
            "weight_std": round(float(wt), 6),
            "abs_weight_std": round(abs(float(wt)), 6),
            "full_dev_sd": round(float(sd_val), 6),
            "engine_role": info["engine_role"],
            "engine_effective_weight": info["engine_effective_weight"],
            "engine_direction": info["engine_direction"],
            "direction_match": _direction_comparison(float(wt), info["engine_direction"]),
        })
    weights_table.sort(key=lambda r: -r["abs_weight_std"])

    return {
        "schema": "au-tabicl-controls/v2",
        "ridge": ridge,
        "bootstrap": n_boot,
        "seed": seed,
        "warmup_days": warmup,
        "step_days": step,
        "scored_races": int(len(D)),
        "scored_days": int(len(u_days)),
        "scored_date_range": [u_days[0], u_days[-1]] if u_days else None,
        "dropped_missing_ability_races": dropped_missing_ability_races,
        "dropped_missing_winner_races_total": dropped_mw_total,
        "dropped_missing_winner_races_warmup": dropped_mw_warmup,
        "dropped_missing_winner_races_scored": dropped_mw_scored,
        "missing_label_runners_in_eval": int(ev_df["finish_pos"].isna().sum()),
        "comparisons": comparisons,
        "market_sp": sp_summary,
        "full_dev_interpretation_only": True,
        "full_dev_races": int(j.loc[has_winner, "race_id"].nunique()),
        "feature_weights_full_dev": weights_table,
    }


def _fmt_ci(ci: dict[str, Any]) -> str:
    if ci["mean"] is None:
        return "n/a"
    return f"{ci['mean']:+.5f} [{ci['ci_low']:+.5f}, {ci['ci_high']:+.5f}]"


def _print_summary(res: dict[str, Any]) -> None:
    comps = res["comparisons"]
    for key in ("linear_all_fields", "linear_plus_tabicl", "mix", "tabicl", "null_shuffled_tabicl"):
        c = comps[f"{key}_vs_engine"]
        print(
            f"{key:24s} Δll {_fmt_ci(c['delta_ll'])} | "
            f"top2 {_fmt_ci(c['delta_top2_any_hit'])} | "
            f"gold {_fmt_ci(c['delta_gold'])} | "
            f"good {_fmt_ci(c['delta_good_positional'])}"
        )
    print(f"TabICL 加喺線性之上        {_fmt_ci(comps['tabicl_on_top_of_linear'])}")
    print(f"Mix − Linear             {_fmt_ci(comps['mix_minus_linear'])}")
    print(
        f"races={res['scored_races']} days={res['scored_days']} "
        f"dropped_missing_winner(scored/warmup/total)="
        f"{res['dropped_missing_winner_races_scored']}/"
        f"{res['dropped_missing_winner_races_warmup']}/"
        f"{res['dropped_missing_winner_races_total']} "
        f"missing_label_runners={res['missing_label_runners_in_eval']}"
    )
    sp = res["market_sp"]
    if sp["sp_races"]:
        print(f"SP gap ({sp['sp_races']} races / {sp['sp_days']} days, mean_nll_sp={sp['mean_nll_sp']:.5f}):")
        for arm, ci in sp["gap_vs_sp"].items():
            print(f"  {arm:20s} {_fmt_ci(ci)}")
    print("\nFull-dev ridge weights (INTERPRETATION ONLY — NOT USED FOR SCORING):")
    print(f"{'column':28s} {'w_std':>9s} {'eng_dir':>7s} {'match':>12s}  engine_role")
    for row in res["feature_weights_full_dev"]:
        print(
            f"{row['column']:28s} {row['weight_std']:+9.4f} "
            f"{row['engine_direction']:>7s} {row['direction_match']:>12s}  {row['engine_role']}"
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("base", nargs="?", default=None, help="Base dir (defaults: <base>/full/{features,labels}.csv.gz, <base>/pred.csv)")
    ap.add_argument("--features", default=None, help="Override path to features.csv.gz")
    ap.add_argument("--labels", default=None, help="Override path to labels.csv.gz")
    ap.add_argument("--pred", default=None, help="Override path to pred.csv")
    ap.add_argument("--out", default=None, help="Optional JSON output path")
    ap.add_argument("--ridge", type=float, default=DEFAULT_RIDGE)
    ap.add_argument("--bootstrap", type=int, default=DEFAULT_BOOTSTRAP)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    ap.add_argument("--step", type=int, default=DEFAULT_STEP)
    args = ap.parse_args(argv)

    if args.base is None and not (args.features and args.labels and args.pred):
        ap.error("Provide positional <base> or all three of --features, --labels, --pred")

    base = Path(args.base) if args.base is not None else None
    feat_path = Path(args.features) if args.features else (base / "full/features.csv.gz")
    lbl_path = Path(args.labels) if args.labels else (base / "full/labels.csv.gz")
    pred_path = Path(args.pred) if args.pred else (base / "pred.csv")

    features_df = pd.read_csv(feat_path)
    labels_df = pd.read_csv(lbl_path, usecols=["race_id", "horse_no", "finish_pos", "sp"])
    pred_df = pd.read_csv(pred_path)

    res = run_controls(
        features_df,
        labels_df,
        pred_df,
        ridge=args.ridge,
        n_boot=args.bootstrap,
        seed=args.seed,
        warmup=args.warmup,
        step=args.step,
    )
    _print_summary(res)
    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
