#!/usr/bin/env python3
"""AU TabICL strictly walk-forward evaluator & prediction-blind power simulator.

Evaluation mode:
- Reads `features.csv.gz`, `labels.csv.gz`, and `pred.csv`.
- Fits engine softmax temperature (`z = ability / 10`), TabICL logit scale (`lt_win`),
  and blend weights (`['z', 'lt_win']`) strictly on PRIOR folds (`fold < k`).
  The first fold (`fold_0`) serves as calibration warmup and is excluded from scoring.
- Primary metric: per-race within-field win log-loss delta `engine - mix` (positive = mix better).
- Secondary metrics: TabICL vs engine Δll, Gold (capture-at-4), Good (positional),
  top2_any_hit, champion (via `shared_racing/eval_metrics.py`), and gap vs SP market
  on races with full SP coverage.
- Uncertainty: paired race-day cluster bootstrap (10,000 draws, seed 20261222).

Power mode (`--power`):
- MUST NOT read `pred.csv` (passing `--pred` with `--power` raises ValueError).
- Uses the exact real race structure (scored fold dates, field sizes, engine `ability`)
  from `features.csv.gz` + `labels.csv.gz` to estimate PASS probability for simulated
  true win log-loss improvements of 0.005 / 0.010 / 0.015 nats/race.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit

START = "2026-08-05"
HOLDOUT_START = "2026-11-24"
DEFAULT_BOOTSTRAP = 10000
DEFAULT_NULL_DRAWS = 200
DEFAULT_SEED = 20261222
DEFAULT_WARMUP = 60
DEFAULT_STEP = 14
DEFAULT_EFFECTS = (0.005, 0.010, 0.015)

REPO_ROOT = Path(__file__).resolve().parents[4]
SHARED_RACING = REPO_ROOT / ".agents/skills/shared_racing"
SHARED_RACING_SCRIPTS = SHARED_RACING / "scripts"
for _p in (SHARED_RACING, SHARED_RACING_SCRIPTS):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import market_ruler  # noqa: E402
from eval_metrics import race_metrics, top3_pairwise_counts  # noqa: E402
from model_evaluation_decision import RANKING_KEYS, evaluate_full_record  # noqa: E402

AU_RANKING_METRICS = (
    "top3_capture_at5",
    "ndcg_at5",
    "top5_pairwise_auc",
    "top2_any_hit",
    "top2_place_rate",
    "top3_place_rate",
)
AU_V2_AUC_GUARD = -0.0015
AU_V2_GUARDRAIL_PP = -1.0
if not all(k in RANKING_KEYS for k in AU_RANKING_METRICS):
    raise RuntimeError("AU_RANKING_METRICS out of sync with shared_racing.model_evaluation_decision.RANKING_KEYS")


def _folds(days, warmup: int = DEFAULT_WARMUP, step: int = DEFAULT_STEP):
    days = sorted(set(days))
    if len(days) <= warmup:
        return
    start = date.fromisoformat(days[warmup])
    last = date.fromisoformat(days[-1])
    while start <= last:
        stop = start + timedelta(days=step)
        train = [d for d in days if d < start.isoformat()]
        test = [d for d in days if start.isoformat() <= d < stop.isoformat()]
        if test:
            yield train, test
        start = stop


def _logit(p: np.ndarray) -> np.ndarray:
    pc = np.clip(np.asarray(p, dtype=float), 1e-4, 1.0 - 1e-4)
    return np.log(pc / (1.0 - pc))


def _check_dev_dates(dates: pd.Series, source_name: str) -> None:
    ds = dates.astype(str)
    if ds.empty:
        raise ValueError(f"{source_name} has no rows")
    if ds.min() < START:
        raise ValueError(f"{source_name} contains date before {START}: {ds.min()}")
    if ds.max() >= HOLDOUT_START:
        raise RuntimeError(f"Holdout date detected in {source_name}: {ds.max()}")


def race_nll_from_arrays(
    scores: np.ndarray,
    race_codes: np.ndarray,
    win_mask: np.ndarray,
    n_races: int,
) -> np.ndarray:
    """Dead-heat-safe per-race within-field softmax win log-loss."""
    mx = np.full(n_races, -np.inf, dtype=float)
    np.maximum.at(mx, race_codes, scores)
    e = np.exp(np.clip(scores - mx[race_codes], -60.0, 0.0))
    den = np.bincount(race_codes, weights=e, minlength=n_races)
    nll_i = -(np.log(e + 1e-300) - np.log(den[race_codes] + 1e-300))
    k = np.bincount(race_codes, weights=win_mask.astype(float), minlength=n_races)
    v = np.bincount(race_codes, weights=win_mask.astype(float) * nll_i, minlength=n_races)
    return np.where(k > 0, v / np.maximum(k, 1.0), np.nan)


def race_nll(df: pd.DataFrame, cols: list[str], weights: np.ndarray) -> pd.Series:
    """Compute per-race softmax win log-loss indexed by `race_id`."""
    s = df[cols].to_numpy(dtype=float) @ np.atleast_1d(np.asarray(weights, dtype=float))
    u, ix = np.unique(df["race_id"].to_numpy(), return_inverse=True)
    win = df["finish_pos"].to_numpy(dtype=float) == 1
    vals = race_nll_from_arrays(s, ix, win, len(u))
    return pd.Series(vals, index=u, dtype=float)


def _fit_weights_arrays(
    X: np.ndarray,
    race_codes: np.ndarray,
    win_mask: np.ndarray,
    n_races: int,
) -> np.ndarray:
    """MLE softmax weights on precomputed arrays with non-negative bounds."""
    def obj(w: np.ndarray) -> float:
        vals = race_nll_from_arrays(X @ w, race_codes, win_mask, n_races)
        return float(np.nanmean(vals))

    x0 = np.full(X.shape[1], 0.5, dtype=float)
    res = minimize(obj, x0, method="L-BFGS-B", bounds=[(0.0, 20.0)] * X.shape[1])
    return np.asarray(res.x, dtype=float)


def fit_weights(df: pd.DataFrame, cols: list[str]) -> np.ndarray:
    """MLE softmax weights on `df` with non-negative bounds (prevents sign-flip overfit)."""
    X = df[cols].to_numpy(dtype=float)
    u, ix = np.unique(df["race_id"].to_numpy(), return_inverse=True)
    win = df["finish_pos"].to_numpy(dtype=float) == 1
    return _fit_weights_arrays(X, ix, win, len(u))


def _fit_top3_logistic(X: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Fit binary logistic regression with intercept via convex L-BFGS-B.

    Matches `au_logloss_ruler.py`'s linear predictor form `a + X @ beta`, while
    remaining stable when `logit(3/N)` is constant (collinear with intercept).
    """
    A = np.column_stack([np.ones(len(X), dtype=float), X])
    yv = np.asarray(y, dtype=float)
    n = float(max(len(yv), 1))

    def obj(beta: np.ndarray) -> tuple[float, np.ndarray]:
        z = A @ beta
        loss = float(np.sum(yv * np.logaddexp(0.0, -z) + (1.0 - yv) * np.logaddexp(0.0, z)) / n)
        p = expit(z)
        grad = (A.T @ (p - yv)) / n
        return loss, grad

    res = minimize(obj, np.zeros(A.shape[1], dtype=float), jac=True, method="L-BFGS-B")
    return np.asarray(res.x, dtype=float)


def _paired_runner_day_bootstrap_ci(
    runner_values: np.ndarray,
    runner_dates: np.ndarray,
    *,
    n_boot: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
    boot_indices: np.ndarray | None = None,
) -> dict[str, Any]:
    """Per-runner ratio-of-sums day-cluster bootstrap (matches `au_logloss_ruler.py`)."""
    v = np.asarray(runner_values, dtype=float)
    d = np.asarray(runner_dates)
    ok = np.isfinite(v)
    v = v[ok]
    d = d[ok]
    if len(v) == 0:
        return {
            "mean": None,
            "ci_low": None,
            "ci_high": None,
            "p_dlogloss_ge0_boot": None,
            "runners": 0,
            "days": 0,
        }
    tmp = pd.DataFrame({"v": v, "d": d}).groupby("d", sort=True)["v"].agg(["sum", "count"]).to_numpy()
    n_days = len(tmp)
    mean = float(tmp[:, 0].sum() / tmp[:, 1].sum())
    if n_days == 1:
        return {
            "mean": round(mean, 6),
            "ci_low": round(mean, 6),
            "ci_high": round(mean, 6),
            "p_dlogloss_ge0_boot": 1.0 if mean >= 0.0 else 0.0,
            "runners": int(len(v)),
            "days": 1,
        }
    if boot_indices is None:
        rng = np.random.default_rng(seed)
        boot_indices = rng.integers(0, n_days, size=(n_boot, n_days))
    sums = tmp[boot_indices, 0].sum(axis=1)
    cnts = tmp[boot_indices, 1].sum(axis=1)
    bs = sums / np.maximum(cnts, 1.0)
    lo, hi = np.percentile(bs, [2.5, 97.5])
    p_ge0 = float((1 + int((bs >= 0.0).sum())) / (len(bs) + 1)) if np.isfinite(bs).all() else None
    return {
        "mean": round(mean, 6),
        "ci_low": round(float(lo), 6),
        "ci_high": round(float(hi), 6),
        "p_dlogloss_ge0_boot": round(p_ge0, 6) if p_ge0 is not None else None,
        "runners": int(len(v)),
        "days": int(n_days),
    }


def _compute_top3_logloss_summary(
    df: pd.DataFrame,
    *,
    n_boot: int,
    seed: int,
) -> dict[str, Any]:
    """Per-runner top-3 binary log-loss using AU contract v2 calibration form (diagnostic).

    Uses `p = clip(sigmoid(a + alpha*(s - mean_s) + gamma*logit(3/N)), 1e-6, 1-1e-6)`
    with `N` = locked roster field size and within-race mean over the full locked roster.
    Difference from standalone `au_logloss_ruler.py`: fits strictly on `evaluate.py`'s
    prior folds (`fold < k`, warmup = `fold_0`) rather than 20-day warmup / 7-day refit,
    and additionally reports raw clipped `p_top3` and combined `[ability, logit(p_top3)]`.
    Contract sign convention: `delta = candidate - engine` (negative = candidate better).
    """
    work = df.copy()
    work["field_n"] = work.groupby("race_id")["horse_no"].transform("count").astype(float)
    work["logit_3_over_n"] = np.log(3.0 / np.maximum(work["field_n"] - 3.0, 1e-9))
    work["eng_c"] = work["ability"] - work.groupby("race_id")["ability"].transform("mean")
    work["tab_c"] = work["lt_top3"] - work.groupby("race_id")["lt_top3"].transform("mean")

    top3_counts = work.groupby("race_id")["finish_pos"].apply(lambda s: int((s <= 3).sum()))
    eligible_ids = set(top3_counts[top3_counts >= 3].index)
    excluded_lt3_top3_races = int(work["race_id"].nunique() - len(eligible_ids))
    elig = work[work["race_id"].isin(eligible_ids)].copy()

    fold_ids = sorted(int(f) for f in elig["fold"].unique()) if not elig.empty else []
    if len(fold_ids) < 2:
        return {
            "skipped": True,
            "reason": "insufficient_eligible_top3_races_or_folds",
            "diagnostic_only": True,
            "excluded_lt3_top3_races": excluded_lt3_top3_races,
        }

    warmup_fold = fold_ids[0]
    scored_chunks: list[pd.DataFrame] = []
    fold_cals: list[dict[str, Any]] = []
    missing_label_runners_excluded = 0

    for fold_id in fold_ids:
        if fold_id == warmup_fold:
            continue
        hist = elig[(elig["fold"] < fold_id) & elig["finish_pos"].notna()]
        test_all = elig[elig["fold"] == fold_id]
        if hist.empty or test_all.empty:
            continue
        if str(hist["date"].max()) >= str(test_all["date"].min()):
            raise RuntimeError(f"Top-3 log-loss calibration fold leakage at fold {fold_id}")
        missing_label_runners_excluded += int(test_all["finish_pos"].isna().sum())
        test = test_all[test_all["finish_pos"].notna()].copy()
        if test.empty:
            continue

        y_hist = (hist["finish_pos"].to_numpy(dtype=float) <= 3.0).astype(float)
        y_test = (test["finish_pos"].to_numpy(dtype=float) <= 3.0).astype(float)
        if y_hist.sum() == 0 or y_hist.sum() == len(y_hist):
            continue

        specs = {
            "engine_cal": ["eng_c", "logit_3_over_n"],
            "tabicl_cal": ["tab_c", "logit_3_over_n"],
            "mix_top3_cal": ["eng_c", "tab_c", "logit_3_over_n"],
        }
        cal_params: dict[str, list[float]] = {}
        for name, cols in specs.items():
            beta = _fit_top3_logistic(hist[cols].to_numpy(dtype=float), y_hist)
            cal_params[name] = [round(float(v), 5) for v in beta]
            A_test = np.column_stack([np.ones(len(test), dtype=float), test[cols].to_numpy(dtype=float)])
            p = np.clip(expit(A_test @ beta), 1e-6, 1.0 - 1e-6)
            test[f"nll_{name}"] = -(y_test * np.log(p) + (1.0 - y_test) * np.log(1.0 - p))

        p_raw = np.clip(test["p_top3"].to_numpy(dtype=float), 1e-6, 1.0 - 1e-6)
        test["nll_tabicl_raw"] = -(y_test * np.log(p_raw) + (1.0 - y_test) * np.log(1.0 - p_raw))

        scored_chunks.append(
            test[["race_id", "date", "fold", "nll_engine_cal", "nll_tabicl_cal", "nll_mix_top3_cal", "nll_tabicl_raw"]]
        )
        fold_cals.append({
            "fold": fold_id,
            "hist_runners": int(len(hist)),
            "test_runners": int(len(test)),
            "params": cal_params,
        })

    if not scored_chunks:
        return {
            "skipped": True,
            "reason": "no_scored_top3_runners",
            "diagnostic_only": True,
            "excluded_lt3_top3_races": excluded_lt3_top3_races,
            "missing_label_runners_excluded": missing_label_runners_excluded,
        }

    S = pd.concat(scored_chunks, ignore_index=True)
    days = sorted(S["date"].unique())
    rng = np.random.default_rng(seed)
    boot_idx = rng.integers(0, len(days), size=(n_boot, len(days))) if len(days) > 1 else None
    dates_arr = S["date"].to_numpy()

    def _cmp(cand_col: str) -> dict[str, Any]:
        ci = _paired_runner_day_bootstrap_ci(
            S[cand_col].to_numpy(dtype=float) - S["nll_engine_cal"].to_numpy(dtype=float),
            dates_arr,
            n_boot=n_boot,
            seed=seed,
            boot_indices=boot_idx,
        )
        ci["races"] = int(S["race_id"].nunique())
        return ci

    return {
        "skipped": False,
        "diagnostic_only": True,
        "sign_convention": "delta_ll_cand_minus_engine (negative = candidate better, matches au_logloss_ruler v2)",
        "calibration_formula": "p = clip(sigmoid(a + alpha*(s - race_mean_s) + gamma*logit(3/N)), 1e-6, 1-1e-6)",
        "contract_alignment_note": (
            "Uses docs/model-evaluation-contract.md AU log-loss v2 per-runner calibration form, "
            "probability clipping [1e-6, 1-1e-6], eligible>=3 top3 filter, and ratio-of-sums "
            "day-cluster bootstrap. Diagnostic difference vs standalone au_logloss_ruler.py: "
            "refits strictly on evaluate.py prior folds (fold < k, warmup=fold_0) instead of "
            "20-day warmup / 7-day refit; tabicl_raw (uncalibrated p_top3) and mix_top3_cal "
            "are diagnostic extensions beyond the contract's single-score ruler."
        ),
        "scored_races": int(S["race_id"].nunique()),
        "scored_runners": int(len(S)),
        "scored_days": int(len(days)),
        "excluded_lt3_top3_races": excluded_lt3_top3_races,
        "missing_label_runners_excluded": missing_label_runners_excluded,
        "mean_runner_nll": {
            "engine_cal": round(float(S["nll_engine_cal"].mean()), 6),
            "tabicl_raw": round(float(S["nll_tabicl_raw"].mean()), 6),
            "tabicl_cal": round(float(S["nll_tabicl_cal"].mean()), 6),
            "mix_top3_cal": round(float(S["nll_mix_top3_cal"].mean()), 6),
        },
        "comparisons_cand_minus_engine": {
            "tabicl_cal_vs_engine_cal": _cmp("nll_tabicl_cal"),
            "mix_top3_cal_vs_engine_cal": _cmp("nll_mix_top3_cal"),
            "tabicl_raw_vs_engine_cal": _cmp("nll_tabicl_raw"),
        },
        "fold_calibrations": fold_cals,
    }


def _run_permutation_null(
    df: pd.DataFrame,
    obs_delta_ll: float,
    *,
    null_draws: int,
    seed: int,
) -> dict[str, Any]:
    """Formal within-race permutation null refitting prior-fold temperatures/weights.

    Permutes TabICL `lt_win` within every locked race roster across ALL evaluation
    folds (including warmup `fold_0`) and refits `mix = [z, lt_win_perm]` strictly
    on `fold < k` for every scored fold `k` using the exact same `_fit_weights_arrays`
    objective and bounds as `evaluate.py`.
    """
    if null_draws < 0:
        raise ValueError(f"null_draws must be >= 0, got {null_draws}")
    if null_draws == 0:
        return {"skipped": True, "reason": "null_draws_0", "draws": 0, "seed": seed}

    work = df.sort_values(["fold", "race_id", "horse_no"]).reset_index(drop=True)
    fold_ids = sorted(int(f) for f in work["fold"].unique())
    if len(fold_ids) < 2:
        return {"skipped": True, "reason": "insufficient_folds", "draws": 0, "seed": seed}
    warmup_fold = fold_ids[0]

    fold_arr = work["fold"].to_numpy(dtype=int)
    z_all = work["z"].to_numpy(dtype=float)
    lt_all = work["lt_win"].to_numpy(dtype=float)
    win_all = work["finish_pos"].to_numpy(dtype=float) == 1.0

    # Contiguous race index slices across all folds (including warmup fold_0).
    race_indices = [
        np.asarray(idx, dtype=int)
        for _rid, idx in work.groupby("race_id", sort=True).groups.items()
    ]

    fold_specs: list[dict[str, Any]] = []
    for fid in fold_ids:
        if fid == warmup_fold:
            continue
        hist_mask = fold_arr < fid
        test_mask = fold_arr == fid
        if str(work.loc[hist_mask, "date"].max()) >= str(work.loc[test_mask, "date"].min()):
            raise RuntimeError(f"Permutation null fold leakage detected at fold {fid}")
        u_h, h_codes = np.unique(work.loc[hist_mask, "race_id"].to_numpy(), return_inverse=True)
        u_t, t_codes = np.unique(work.loc[test_mask, "race_id"].to_numpy(), return_inverse=True)
        h_win = win_all[hist_mask]
        t_win = win_all[test_mask]
        z_h = z_all[hist_mask]
        z_t = z_all[test_mask]
        # Engine temperature and NLL do not change across TabICL permutations.
        w_eng = _fit_weights_arrays(z_h[:, None], h_codes, h_win, len(u_h))
        nll_eng = race_nll_from_arrays(z_t * float(w_eng[0]), t_codes, t_win, len(u_t))
        fold_specs.append({
            "fold": fid,
            "hist_mask": hist_mask,
            "test_mask": test_mask,
            "h_codes": h_codes,
            "h_win": h_win,
            "n_hist_races": len(u_h),
            "t_codes": t_codes,
            "t_win": t_win,
            "n_test_races": len(u_t),
            "z_h": z_h,
            "z_t": z_t,
            "nll_eng": nll_eng,
        })

    rng = np.random.default_rng(seed)
    null_vals = np.empty(null_draws, dtype=float)
    for b in range(null_draws):
        lt_perm = lt_all.copy()
        for idx_arr in race_indices:
            lt_perm[idx_arr] = rng.permutation(lt_perm[idx_arr])
        deltas_parts: list[np.ndarray] = []
        for fs in fold_specs:
            X_h = np.column_stack([fs["z_h"], lt_perm[fs["hist_mask"]]])
            w_mix = _fit_weights_arrays(X_h, fs["h_codes"], fs["h_win"], fs["n_hist_races"])
            X_t = np.column_stack([fs["z_t"], lt_perm[fs["test_mask"]]])
            nll_mix = race_nll_from_arrays(X_t @ w_mix, fs["t_codes"], fs["t_win"], fs["n_test_races"])
            deltas_parts.append(fs["nll_eng"] - nll_mix)
        null_vals[b] = float(np.nanmean(np.concatenate(deltas_parts)))

    ge_count = int((null_vals >= obs_delta_ll).sum())
    p_value = float((1 + ge_count) / (null_draws + 1))
    beats_share = float((null_vals < obs_delta_ll).mean())
    q05, q25, q50, q75, q95 = np.percentile(null_vals, [5.0, 25.0, 50.0, 75.0, 95.0])
    return {
        "skipped": False,
        "metric": "mix_vs_engine_delta_ll (nll_engine - nll_mix, higher = better)",
        "method": (
            "Within-race permutation of TabICL lt_win across ALL eval folds "
            "(including warmup fold_0); each draw refits prior-fold mix weights "
            "with identical L-BFGS-B objective and non-negative bounds."
        ),
        "draws": int(null_draws),
        "seed": int(seed),
        "observed_delta_ll": round(float(obs_delta_ll), 6),
        "null_ge_obs_count": ge_count,
        "p_value": round(p_value, 6),
        "beats_null_share": round(beats_share, 6),
        "null_distribution": {
            "mean": round(float(null_vals.mean()), 6),
            "std": round(float(null_vals.std(ddof=1)) if null_draws > 1 else 0.0, 6),
            "min": round(float(null_vals.min()), 6),
            "q05": round(float(q05), 6),
            "q25": round(float(q25), 6),
            "median": round(float(q50), 6),
            "q75": round(float(q75), 6),
            "q95": round(float(q95), 6),
            "max": round(float(null_vals.max()), 6),
        },
        "null_values": [round(float(v), 6) for v in null_vals],
    }


def _compute_m3_market_check(scored_panel: pd.DataFrame) -> dict[str, Any]:
    """Run exact `shared_racing/scripts/market_ruler.py` (m3) on scored folds."""
    if scored_panel.empty:
        return {"skipped": True, "reason": "no_scored_rows", "market_ruler_version": market_ruler.VERSION}

    base_races: list[dict[str, Any]] = []
    cand_races: list[dict[str, Any]] = []
    excluded = {
        "missing_finish_pos": 0,
        "dead_heat": 0,
        "missing_sp": 0,
        "field_lt3": 0,
    }

    for rid, g in scored_panel.groupby("race_id", sort=True):
        if len(g) < 3:
            excluded["field_lt3"] += 1
            continue
        if g["finish_pos"].isna().any():
            excluded["missing_finish_pos"] += 1
            continue
        sp_vals = pd.to_numeric(g["sp"], errors="coerce")
        if not (sp_vals.notna().all() and np.isfinite(sp_vals).all() and (sp_vals > 1.0).all()):
            excluded["missing_sp"] += 1
            continue
        pos_arr = g["finish_pos"].astype(int).to_numpy()
        if int((pos_arr == 1).sum()) != 1:
            excluded["dead_heat"] += 1
            continue
        d_str = str(g["date"].iloc[0])
        parts = str(rid).split("|")
        if len(parts) == 3:
            meeting, race_no = parts[1], parts[2]
        else:
            meeting, race_no = str(rid), "1"
        base_rows = []
        cand_rows = []
        for h_no, pos_i, sp_i, ab_i, mx_i in zip(
            g["horse_no"].astype(int),
            pos_arr,
            sp_vals.astype(float),
            g["ability"].astype(float),
            g["score_mix"].astype(float),
        ):
            name = str(int(h_no))
            base_rows.append({"name": name, "pos": int(pos_i), "sp": float(sp_i), "ability": float(ab_i)})
            cand_rows.append({"name": name, "pos": int(pos_i), "sp": float(sp_i), "ability": float(mx_i)})
        base_races.append({"date": d_str, "meeting": meeting, "race": race_no, "rows": base_rows})
        cand_races.append({"date": d_str, "meeting": meeting, "race": race_no, "rows": cand_rows})

    if not base_races:
        return {
            "skipped": True,
            "reason": "no_m3_eligible_sp_races",
            "market_ruler_version": market_ruler.VERSION,
            "input_races_excluded": excluded,
        }

    mr = market_ruler.evaluate(base_races, cand_races, price_key="sp", since=START)
    paired = mr.get("paired") or {}
    gap_change = paired.get("gap_change")
    gap_pt = gap_change.get("dll_per_race") if isinstance(gap_change, dict) else None
    return {
        "skipped": False,
        "market_ruler_version": mr.get("version"),
        "internal_warmup_days": market_ruler.WARMUP_DAYS,
        "refit_every_days": market_ruler.REFIT_EVERY,
        "bootstrap": market_ruler.BOOTSTRAP,
        "common_races": mr.get("common_races", 0),
        "mismatched_races": mr.get("mismatched_races", 0),
        "input_races_excluded": excluded,
        "skipped_by_market_ruler": mr.get("skipped", {}),
        "baseline_gap_to_market": mr["arms"]["baseline"]["gap_to_market"],
        "candidate_gap_to_market": mr["arms"]["candidate"]["gap_to_market"],
        "paired_gap_change": gap_change,
        "paired_gap_change_point_le_0": (bool(gap_pt <= 0.0) if gap_pt is not None else None),
        "paired_win": paired.get("win"),
        "paired_top3": paired.get("top3"),
        "paired_verdict": paired.get("verdict"),
        "paired_checks": paired.get("checks"),
        "fit_failures": mr.get("fit_failures", []),
        "note": (
            "Exact call to shared_racing/scripts/market_ruler.py (VERSION=m3) using "
            "out-of-sample scored folds (fold >= 1) only, because mix scores do not exist "
            "during warmup/fold_0. Consequently market_ruler's internal 20-day warmup leaves "
            "20 fewer scored race days than evaluate.py (e.g. 36 -> 16 days on AU dev v2/v3, "
            "below MIN_DAYS=30 for market_ruler verdict B)."
        ),
    }


def paired_day_bootstrap_ci(
    values: pd.Series | np.ndarray,
    dates: pd.Series | np.ndarray,
    *,
    n_boot: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
    boot_indices: np.ndarray | None = None,
) -> dict[str, Any]:
    """Paired race-day cluster bootstrap mean and 95% percentile CI."""
    v = np.asarray(values, dtype=float)
    d = np.asarray(dates)
    ok = np.isfinite(v)
    v = v[ok]
    d = d[ok]
    if len(v) == 0:
        return {"mean": None, "ci_low": None, "ci_high": None, "races": 0, "days": 0}
    tmp = pd.DataFrame({"v": v, "d": d}).groupby("d", sort=True)["v"].agg(["sum", "count"]).to_numpy()
    n_days = len(tmp)
    mean = float(tmp[:, 0].sum() / tmp[:, 1].sum())
    if n_days == 1:
        return {"mean": round(mean, 6), "ci_low": round(mean, 6), "ci_high": round(mean, 6),
                "races": int(len(v)), "days": 1}
    if boot_indices is None:
        rng = np.random.default_rng(seed)
        boot_indices = rng.integers(0, n_days, size=(n_boot, n_days))
    sums = tmp[boot_indices, 0].sum(axis=1)
    cnts = tmp[boot_indices, 1].sum(axis=1)
    bs = sums / np.maximum(cnts, 1.0)
    lo, hi = np.percentile(bs, [2.5, 97.5])
    return {
        "mean": round(mean, 6),
        "ci_low": round(float(lo), 6),
        "ci_high": round(float(hi), 6),
        "races": int(len(v)),
        "days": int(n_days),
    }


def _parse_finish_pos(series: pd.Series) -> pd.Series:
    """Parse finish_pos allowing missing values (NaN/blank); reject non-numeric strings."""
    parsed = pd.to_numeric(series, errors="coerce")
    bad = series.notna() & (series.astype(str).str.strip() != "") & parsed.isna()
    if bad.any():
        samples = series[bad].astype(str).unique()[:5].tolist()
        raise ValueError(f"Non-numeric finish_pos values in labels: {samples}")
    return parsed


def _contract_rows_from_records(df: pd.DataFrame, arm_name: str) -> list[dict[str, Any]]:
    def _val(v: Any) -> float | None:
        return None if pd.isna(v) else float(v)

    return [
        {
            "gold": bool(row[f"gold_{arm_name}"]),
            "good_positional": bool(row[f"good_positional_{arm_name}"]),
            "top3_capture_at5": _val(row[f"top3_capture_at5_{arm_name}"]),
            "ndcg_at5": _val(row[f"ndcg_at5_{arm_name}"]),
            "top5_pairwise_auc": _val(row[f"top5_pairwise_auc_{arm_name}"]),
            "top2_any_hit": bool(row[f"top2_any_hit_{arm_name}"]),
            "top2_place_rate": _val(row[f"top2_place_rate_{arm_name}"]),
            "top3_place_rate": _val(row[f"top3_place_rate_{arm_name}"]),
        }
        for _, row in df.iterrows()
    ]


def _evaluate_subset(
    df: pd.DataFrame,
    arms: dict[str, list[str]],
    kpi_keys: tuple[str, ...],
    *,
    n_boot: int,
    seed: int,
    leakage_audit_passed: bool = False,
    null_draws: int = 0,
    include_diagnostics: bool = True,
) -> dict[str, Any]:
    """Run prior-fold-calibrated evaluation on a winner-complete dataframe."""
    fold_ids = sorted(int(f) for f in df["fold"].unique())
    if len(fold_ids) < 2:
        raise ValueError("Need at least 2 folds (first fold calibrates, remaining folds are scored)")

    race_records: list[dict[str, Any]] = []
    fold_reports: list[dict[str, Any]] = []
    scored_panel_chunks: list[pd.DataFrame] = []
    warmup_fold = fold_ids[0]

    for fold_id in fold_ids:
        if fold_id == warmup_fold:
            wf = df[df["fold"] == fold_id]
            fold_reports.append({
                "fold": fold_id,
                "role": "calibration_warmup",
                "dates": [str(wf["date"].min()), str(wf["date"].max())],
                "races": int(wf["race_id"].nunique()),
                "days": int(wf["date"].nunique()),
            })
            continue
        hist = df[df["fold"] < fold_id]
        test = df[df["fold"] == fold_id].copy()
        if str(hist["date"].max()) >= str(test["date"].min()):
            raise RuntimeError(f"Calibration fold leakage detected at fold {fold_id}")

        weights_map: dict[str, list[float]] = {}
        nll_map: dict[str, pd.Series] = {}
        for arm_name, cols in arms.items():
            w = fit_weights(hist, cols)
            weights_map[arm_name] = [round(float(x), 4) for x in w]
            nll_map[arm_name] = race_nll(test, cols, w)
            test[f"score_{arm_name}"] = test[cols].to_numpy(dtype=float) @ w

        if include_diagnostics and "score_mix" in test.columns:
            scored_panel_chunks.append(
                test[["race_id", "date", "horse_no", "finish_pos", "sp", "ability", "score_mix"]].copy()
            )

        sp_ok = test.groupby("race_id")["mk"].apply(lambda x: x.notna().all())
        sp_valid_ids = sp_ok[sp_ok].index
        if len(sp_valid_ids) > 0:
            sp_nll = race_nll(test[test["race_id"].isin(sp_valid_ids)], ["mk"], np.array([1.0]))
        else:
            sp_nll = pd.Series(dtype=float)

        for rid, g in test.groupby("race_id", sort=True):
            # Missing-label runners stay in softmax denominator and ranked picks,
            # but are omitted from pos_map / actual_top3 / pairwise pos counts.
            pos_map = {
                int(n): int(q)
                for n, q in zip(g["horse_no"], g["finish_pos"])
                if pd.notna(q)
            }
            if 1 not in pos_map.values():
                continue
            actual_top3 = [n for n, q in pos_map.items() if q <= 3]
            rec: dict[str, Any] = {
                "race_id": rid,
                "date": str(g["date"].iloc[0]),
                "fold": fold_id,
                "field_size": int(len(g)),
                "complete_race": bool(g["finish_pos"].notna().all()),
                "nll_sp": float(sp_nll[rid]) if np.isfinite(sp_nll.get(rid, np.nan)) else np.nan,
            }
            for arm_name in arms:
                rec[f"nll_{arm_name}"] = float(nll_map[arm_name][rid])
                ranked = g.sort_values([f"score_{arm_name}", "horse_no"], ascending=[False, True])
                em = race_metrics(
                    list(ranked["horse_no"].astype(int)),
                    actual_top3,
                    actual_pos=pos_map,
                    field_size=int(len(g)),
                )
                for k in kpi_keys:
                    rec[f"{k}_{arm_name}"] = float(em[k])
                picks_len = len(em["picks"])
                rec[f"top3_capture_at5_{arm_name}"] = (
                    float(em["top3_capture_at5"]) if em["top3_capture_at5"] is not None else np.nan
                )
                rec[f"ndcg_at5_{arm_name}"] = (
                    float(em["ndcg_at5"]) if em["ndcg_at5"] is not None else np.nan
                )
                rec[f"top2_place_rate_{arm_name}"] = (em["top2_hits"] / 2.0) if picks_len >= 2 else np.nan
                rec[f"top3_place_rate_{arm_name}"] = (em["hits"] / 3.0) if picks_len >= 3 else np.nan
                scored_pos = [
                    (float(s), int(q))
                    for s, q in zip(ranked[f"score_{arm_name}"], ranked["finish_pos"])
                    if pd.notna(q)
                ]
                c5, n5 = top3_pairwise_counts(scored_pos, top_k=5)
                ca, na = top3_pairwise_counts(scored_pos, top_k=None)
                rec[f"top5_pairwise_auc_{arm_name}"] = (c5 / n5) if n5 else np.nan
                rec[f"all_pairwise_auc_{arm_name}"] = (ca / na) if na else np.nan
            race_records.append(rec)

        fold_df = pd.DataFrame([r for r in race_records if r["fold"] == fold_id])
        fold_reports.append({
            "fold": fold_id,
            "role": "scored",
            "dates": [str(test["date"].min()), str(test["date"].max())],
            "races": int(len(fold_df)),
            "days": int(fold_df["date"].nunique()) if not fold_df.empty else 0,
            "weights": weights_map,
            "mean_nll": {a: round(float(fold_df[f"nll_{a}"].mean()), 5) for a in arms} if not fold_df.empty else {},
            "mean_nll_sp": round(float(fold_df["nll_sp"].mean()), 5) if (not fold_df.empty and fold_df["nll_sp"].notna().any()) else None,
            "sp_races": int(fold_df["nll_sp"].notna().sum()) if not fold_df.empty else 0,
        })

    D = pd.DataFrame(race_records)
    if D.empty:
        raise ValueError("No scored races with a matched winner")
    days = sorted(D["date"].unique())
    rng = np.random.default_rng(seed)
    boot_idx = rng.integers(0, len(days), size=(n_boot, len(days))) if len(days) > 1 else None

    def ci_all(series: pd.Series) -> dict[str, Any]:
        return paired_day_bootstrap_ci(series, D["date"], n_boot=n_boot, seed=seed, boot_indices=boot_idx)

    arm_summary: dict[str, Any] = {}
    for a in arms:
        arm_summary[a] = {
            "mean_nll": round(float(D[f"nll_{a}"].mean()), 6),
            **{k: round(float(D[f"{k}_{a}"].mean()), 6) for k in kpi_keys},
            "top5_pairwise_auc": round(float(D[f"top5_pairwise_auc_{a}"].mean()), 6) if D[f"top5_pairwise_auc_{a}"].notna().any() else None,
            "all_pairwise_auc": round(float(D[f"all_pairwise_auc_{a}"].mean()), 6) if D[f"all_pairwise_auc_{a}"].notna().any() else None,
        }

    # Primary & secondary comparisons (positive delta_ll = candidate beats engine)
    comparisons = {
        "mix_vs_engine": {
            "delta_ll": ci_all(D["nll_engine"] - D["nll_mix"]),
            **{f"delta_{k}": ci_all(D[f"{k}_mix"] - D[f"{k}_engine"]) for k in kpi_keys},
        },
        "tabicl_vs_engine": {
            "delta_ll": ci_all(D["nll_engine"] - D["nll_tabicl"]),
            **{f"delta_{k}": ci_all(D[f"{k}_tabicl"] - D[f"{k}_engine"]) for k in kpi_keys},
        },
        "mix_win_top3_vs_engine": {
            "delta_ll": ci_all(D["nll_engine"] - D["nll_mix_win_top3"]),
            **{f"delta_{k}": ci_all(D[f"{k}_mix_win_top3"] - D[f"{k}_engine"]) for k in kpi_keys},
        },
        "tabicl_top3_vs_engine": {
            "delta_ll": ci_all(D["nll_engine"] - D["nll_tabicl_top3"]),
            **{f"delta_{k}": ci_all(D[f"{k}_tabicl_top3"] - D[f"{k}_engine"]) for k in kpi_keys},
        },
    }

    sp_df = D.dropna(subset=["nll_sp"]).copy()
    if not sp_df.empty:
        sp_days = sorted(sp_df["date"].unique())
        sp_idx = rng.integers(0, len(sp_days), size=(n_boot, len(sp_days))) if len(sp_days) > 1 else None
        sp_summary: dict[str, Any] = {
            "sp_races": int(len(sp_df)),
            "sp_days": int(len(sp_days)),
            "sp_coverage_rate": round(len(sp_df) / len(D), 4),
            "mean_nll_sp": round(float(sp_df["nll_sp"].mean()), 6),
            "gap_change_mix_vs_engine": paired_day_bootstrap_ci(
                sp_df["nll_mix"] - sp_df["nll_engine"], sp_df["date"],
                n_boot=n_boot, seed=seed, boot_indices=sp_idx,
            ),
            "gap_vs_sp": {
                a: paired_day_bootstrap_ci(
                    sp_df[f"nll_{a}"] - sp_df["nll_sp"],
                    sp_df["date"],
                    n_boot=n_boot,
                    seed=seed,
                    boot_indices=sp_idx,
                )
                for a in ("engine", "tabicl", "mix", "mix_win_top3")
            },
        }
    else:
        sp_summary = {
            "sp_races": 0,
            "sp_days": 0,
            "sp_coverage_rate": 0.0,
            "mean_nll_sp": None,
            "gap_change_mix_vs_engine": None,
            "gap_vs_sp": {},
        }

    # Formal AU contract ranking guardrails reusing shared_racing.model_evaluation_decision.
    base_contract_rows = _contract_rows_from_records(D, "engine")
    mix_contract_rows = _contract_rows_from_records(D, "mix")
    tabicl_contract_rows = _contract_rows_from_records(D, "tabicl")
    date_list = list(D["date"])
    contract_verdict_gated = evaluate_full_record(
        domain="au",
        mode="walk_forward_oos",
        dates=date_list,
        baseline_rows=base_contract_rows,
        candidate_rows=mix_contract_rows,
        leakage_audit_passed=leakage_audit_passed,
        ranking_metrics=AU_RANKING_METRICS,
        blocks=6,
        min_blocks_fraction=2 / 3,
        bootstrap=2000,
        seed=7,
    )
    contract_guardrail_diag = {
        "mix_vs_engine": evaluate_full_record(
            domain="au",
            mode="walk_forward_oos",
            dates=date_list,
            baseline_rows=base_contract_rows,
            candidate_rows=mix_contract_rows,
            leakage_audit_passed=True,
            ranking_metrics=AU_RANKING_METRICS,
            blocks=6,
            min_blocks_fraction=2 / 3,
            bootstrap=2000,
            seed=7,
        ),
        "tabicl_vs_engine": evaluate_full_record(
            domain="au",
            mode="walk_forward_oos",
            dates=date_list,
            baseline_rows=base_contract_rows,
            candidate_rows=tabicl_contract_rows,
            leakage_audit_passed=True,
            ranking_metrics=AU_RANKING_METRICS,
            blocks=6,
            min_blocks_fraction=2 / 3,
            bootstrap=2000,
            seed=7,
        ),
        "diagnostic_only_assuming_leakage_audit_passed": True,
        "note": (
            "Computed via shared_racing.model_evaluation_decision.evaluate_full_record "
            "(mode=walk_forward_oos, 6 blocks, 2000 day-cluster bootstrap, seed=7). "
            "Does NOT certify leakage_audit_passed; see contract_verdict_leakage_gated."
        ),
    }

    # AU log-loss ruler v2 AUC guardrail check (within-race all_pairwise_auc delta CI low > -0.0015
    # and Gold/Good point estimates > -1.0pp; mirrors au_logloss_ruler.py:42-43,194).
    all_auc_ci = paired_day_bootstrap_ci(
        D["all_pairwise_auc_mix"] - D["all_pairwise_auc_engine"],
        D["date"],
        n_boot=2000,
        seed=7,
    )
    gold_pp = float((D["gold_mix"] - D["gold_engine"]).mean() * 100.0)
    good_pp = float((D["good_positional_mix"] - D["good_positional_engine"]).mean() * 100.0)
    au_v2_guardrail = {
        "all_pairwise_auc_delta": all_auc_ci,
        "gold_pp": round(gold_pp, 4),
        "good_positional_pp": round(good_pp, 4),
        "auc_ci_low_gt_threshold": bool(all_auc_ci["ci_low"] is not None and all_auc_ci["ci_low"] > AU_V2_AUC_GUARD),
        "gold_pp_gt_threshold": bool(gold_pp > AU_V2_GUARDRAIL_PP),
        "good_pp_gt_threshold": bool(good_pp > AU_V2_GUARDRAIL_PP),
        "auc_guardrail_passed": bool(
            all_auc_ci["ci_low"] is not None
            and all_auc_ci["ci_low"] > AU_V2_AUC_GUARD
            and gold_pp > AU_V2_GUARDRAIL_PP
            and good_pp > AU_V2_GUARDRAIL_PP
        ),
        "thresholds": {"auc_ci_low": AU_V2_AUC_GUARD, "gold_good_pp": AU_V2_GUARDRAIL_PP},
    }

    primary_ci = comparisons["mix_vs_engine"]["delta_ll"]
    top2_ci = comparisons["mix_vs_engine"]["delta_top2_any_hit"]
    primary_pass = bool(primary_ci["ci_low"] is not None and primary_ci["ci_low"] > 0.0)
    top2_not_sig_neg = bool(top2_ci["ci_high"] is not None and top2_ci["ci_high"] >= 0.0)

    if include_diagnostics:
        raw_gap = sp_summary.get("gap_change_mix_vs_engine")
        if isinstance(raw_gap, dict) and raw_gap.get("mean") is not None:
            sp_summary["gap_change_mix_vs_engine_m3_flags"] = {
                "point_le_0": bool(raw_gap["mean"] <= 0.0),
                "closer_to_market_ci_upper_lt_0": bool(
                    raw_gap.get("ci_high") is not None and raw_gap["ci_high"] < 0.0
                ),
                "note": (
                    "Derived from Terra's raw-SP gap_change_mix_vs_engine "
                    "(alpha=1, fixed z=ability/10, 14d fold refit, dead-heat/missing-label inclusive); "
                    "NOT identical to market_ruler.py m3."
                ),
            }
        sp_summary["m3_comparison_note"] = (
            "Differences between Terra's market_sp.gap_change_mix_vs_engine and contract m3 "
            "(shared_racing/scripts/market_ruler.py): "
            "(1) SP calibration: evaluate.py fixes alpha=1.0 on mk=-log(sp), while market_ruler fits "
            "walk-forward alpha on log(p_m) (cancels out in paired gap_change, shifts gap_to_market level); "
            "(2) Model scaling & refit: evaluate.py uses z=ability/10 and 2-param mix refit every 14d fold "
            "(warmup=fold_0), while market_ruler standardizes each race score to within-race z-score and "
            "fits 1-param BFGS beta every 7 race days (WARMUP_DAYS=20); "
            "(3) Sample filter: market_ruler drops dead heats ((pos==1).sum()!=1) and incomplete finish_pos "
            "races, whereas evaluate.py retains both; "
            "(4) Bootstrap & flag: market_ruler uses 2000 draws seed=0 and reports closer_to_market=(ci_hi<0), "
            "contract m3 requires paired.gap_change point estimate <= 0. "
            "See gap_change_m3_exact for direct market_ruler.evaluate output on scored folds."
        )
        scored_panel = (
            pd.concat(scored_panel_chunks, ignore_index=True)
            if scored_panel_chunks
            else pd.DataFrame()
        )
        sp_summary["gap_change_m3_exact"] = _compute_m3_market_check(scored_panel)
        top3_logloss = _compute_top3_logloss_summary(df, n_boot=n_boot, seed=seed)
        obs_delta_ll = float((D["nll_engine"] - D["nll_mix"]).mean())
        null_test = _run_permutation_null(df, obs_delta_ll, null_draws=null_draws, seed=seed)
    else:
        top3_logloss = None
        null_test = None

    out: dict[str, Any] = {
        "scored_races": int(len(D)),
        "scored_days": int(len(days)),
        "scored_date_range": [days[0], days[-1]] if days else None,
        "complete_races_scored": int(D["complete_race"].sum()),
        "partial_races_scored": int((~D["complete_race"]).sum()),
        "calibration_warmup_fold": warmup_fold,
        "folds": fold_reports,
        "arms": arm_summary,
        "comparisons": comparisons,
        "market_sp": sp_summary,
        "contract_verdict_leakage_gated": contract_verdict_gated,
        "contract_ranking_guardrails": contract_guardrail_diag,
        "au_v2_guardrail_check": au_v2_guardrail,
        "proposal_check": {
            "primary_delta_ll_ci_low_gt_0": primary_pass,
            "top2_any_hit_not_sig_negative": top2_not_sig_neg,
            "proposal_pass": primary_pass and top2_not_sig_neg,
            "note": (
                "Research draft gate only (EXP-20261222-40). Does not replace AU contract "
                "m3/ranking guardrails/null/leakage audit or Kelvin's approval."
            ),
        },
    }
    if include_diagnostics:
        out["top3_logloss"] = top3_logloss
        out["null_test"] = null_test
    return out


def evaluate_predictions(
    features_df: pd.DataFrame,
    labels_df: pd.DataFrame,
    pred_df: pd.DataFrame,
    *,
    n_boot: int = DEFAULT_BOOTSTRAP,
    seed: int = DEFAULT_SEED,
    leakage_audit_passed: bool = False,
    null_draws: int = DEFAULT_NULL_DRAWS,
) -> dict[str, Any]:
    """Run leak-free prior-fold-calibrated evaluation comparing Engine, TabICL, Mix, and SP."""
    _check_dev_dates(features_df["date"], "features")
    _check_dev_dates(pred_df["date"], "pred")

    feat_sub = features_df[["race_id", "horse_no", "date", "ability"]].copy()
    feat_sub["ability"] = pd.to_numeric(feat_sub["ability"], errors="coerce")
    lbl_sub = labels_df[["race_id", "horse_no", "finish_pos", "sp"]].copy()
    lbl_sub["finish_pos"] = _parse_finish_pos(lbl_sub["finish_pos"])
    lbl_sub["sp"] = pd.to_numeric(lbl_sub["sp"], errors="coerce")

    pred_sub = pred_df[["race_id", "horse_no", "date", "fold", "p_win", "p_top3"]].copy()
    pred_sub["p_win"] = pd.to_numeric(pred_sub["p_win"], errors="raise")
    pred_sub["p_top3"] = pd.to_numeric(pred_sub["p_top3"], errors="raise")

    merged = (
        pred_sub.merge(feat_sub, on=["race_id", "horse_no", "date"], how="inner", validate="one_to_one")
        .merge(lbl_sub, on=["race_id", "horse_no"], how="left", validate="one_to_one")
    )
    if merged.empty:
        raise ValueError("No overlapping rows across features, labels, and pred")
    if merged["ability"].isna().any():
        bad_race_ids = set(merged.loc[merged["ability"].isna(), "race_id"])
        dropped_missing_ability_races = len(bad_race_ids)
        merged = merged[~merged["race_id"].isin(bad_race_ids)].copy()
    else:
        dropped_missing_ability_races = 0

    fold_ids = sorted(int(f) for f in merged["fold"].unique())
    if len(fold_ids) < 2:
        raise ValueError("Need at least 2 folds (first fold calibrates, remaining folds are scored)")
    warmup_fold = fold_ids[0]

    # Exclude races whose winner is missing from the locked roster; keep non-winner
    # missing-label runners inside the softmax denominator and ranked picks.
    has_winner_by_race = merged.groupby("race_id")["finish_pos"].apply(lambda s: bool((s == 1).any()))
    missing_winner_ids = set(has_winner_by_race[~has_winner_by_race].index)
    race_fold_map = merged.groupby("race_id")["fold"].first().astype(int)
    dropped_mw_warmup = sum(1 for rid in missing_winner_ids if race_fold_map[rid] == warmup_fold)
    dropped_mw_scored = sum(1 for rid in missing_winner_ids if race_fold_map[rid] != warmup_fold)
    missing_winner_races = merged.loc[merged["race_id"].isin(missing_winner_ids),
                                     ["race_id", "date", "fold"]].drop_duplicates("race_id").copy()
    missing_winner_races["venue"] = missing_winner_races["race_id"].map(
        lambda rid: str(rid).split("|")[1] if len(str(rid).split("|")) >= 3 else "unknown")
    scored_missing = missing_winner_races[missing_winner_races["fold"] != warmup_fold]
    missing_winner_distribution = {
        "scored_by_date": {str(k): int(v) for k, v in scored_missing.groupby("date").size().items()},
        "scored_by_venue": {str(k): int(v) for k, v in scored_missing.groupby("venue").size().items()},
        "scored_by_date_venue": [
            {"date": str(d), "venue": str(v), "races": int(n)}
            for (d, v), n in scored_missing.groupby(["date", "venue"]).size().items()
        ],
    }
    if missing_winner_ids:
        merged = merged[~merged["race_id"].isin(missing_winner_ids)].copy()
    if merged.empty:
        raise ValueError("No races with a matched winner remain after filtering")

    missing_label_runners_kept = int(merged["finish_pos"].isna().sum())

    merged["z"] = merged["ability"] / 10.0
    merged["lt_win"] = _logit(merged["p_win"])
    merged["lt_top3"] = _logit(merged["p_top3"])
    merged["mk"] = np.where((merged["sp"] > 1.0) & np.isfinite(merged["sp"]), -np.log(merged["sp"]), np.nan)

    arms = {
        "engine": ["z"],
        "tabicl": ["lt_win"],
        "mix": ["z", "lt_win"],
        "tabicl_top3": ["lt_top3"],
        "mix_win_top3": ["z", "lt_win", "lt_top3"],
    }
    kpi_keys = ("gold", "good_positional", "top2_any_hit", "champion")

    main_res = _evaluate_subset(
        merged, arms, kpi_keys, n_boot=n_boot, seed=seed,
        leakage_audit_passed=leakage_audit_passed,
        null_draws=null_draws,
        include_diagnostics=True,
    )

    # Sensitivity: strictly complete-match races (every locked-roster runner has finish_pos),
    # recalibrated on prior complete-match folds only.
    complete_by_race = merged.groupby("race_id")["finish_pos"].apply(lambda s: bool(s.notna().all()))
    complete_ids = set(complete_by_race[complete_by_race].index)
    complete_df = merged[merged["race_id"].isin(complete_ids)].copy()
    if not complete_df.empty and complete_df["fold"].nunique() >= 2:
        try:
            comp_res = _evaluate_subset(
                complete_df, arms, kpi_keys, n_boot=n_boot, seed=seed,
                leakage_audit_passed=leakage_audit_passed,
                null_draws=0,
                include_diagnostics=False,
            )
            complete_sensitivity: dict[str, Any] = {
                "skipped": False,
                "scored_races": comp_res["scored_races"],
                "scored_days": comp_res["scored_days"],
                "scored_date_range": comp_res["scored_date_range"],
                "arms": comp_res["arms"],
                "comparisons": {
                    k: comp_res["comparisons"][k]
                    for k in ("mix_vs_engine", "tabicl_vs_engine")
                },
                "market_sp": comp_res["market_sp"],
                "contract_ranking_guardrails": comp_res["contract_ranking_guardrails"],
                "au_v2_guardrail_check": comp_res["au_v2_guardrail_check"],
                "proposal_check": comp_res["proposal_check"],
            }
        except ValueError as exc:
            complete_sensitivity = {"skipped": True, "reason": str(exc), "scored_races": 0}
    else:
        complete_sensitivity = {
            "skipped": True,
            "reason": "insufficient_complete_races_or_folds",
            "scored_races": 0,
        }

    return {
        "schema": "au-tabicl-eval/v2",
        "bootstrap": n_boot,
        "seed": seed,
        "dropped_missing_ability_races": dropped_missing_ability_races,
        "dropped_missing_winner_races_total": len(missing_winner_ids),
        "dropped_missing_winner_races_warmup": dropped_mw_warmup,
        "dropped_missing_winner_races_scored": dropped_mw_scored,
        "missing_winner_distribution": missing_winner_distribution,
        "missing_label_runners_in_kept_races": missing_label_runners_kept,
        **main_res,
        "complete_races_sensitivity": complete_sensitivity,
    }


def _calibrate_tau_for_effect(
    race_slices: list[tuple[int, int]],
    base_scores: np.ndarray,
    target_effect: float,
    rng: np.random.Generator,
    n_mc: int = 8,
) -> float:
    """Bisect per-runner Gaussian signal SD `tau` so mean KL(p_true || p_eng) == target_effect."""
    n_total = len(base_scores)
    # Fixed standard normals make the KL curve smooth and monotone for bisection.
    z_mats = [rng.standard_normal(n_total) for _ in range(n_mc)]

    def mean_kl(tau: float) -> float:
        total = 0.0
        n_races = len(race_slices)
        for z in z_mats:
            perturbed = base_scores + tau * z
            kl_sum = 0.0
            for lo, hi in race_slices:
                sb = base_scores[lo:hi]
                sb = sb - sb.max()
                pb = np.exp(sb)
                pb /= pb.sum()

                sp = perturbed[lo:hi]
                sp = sp - sp.max()
                pp = np.exp(sp)
                pp /= pp.sum()

                kl_sum += float(np.sum(pp * (np.log(pp + 1e-300) - np.log(pb + 1e-300))))
            total += kl_sum / n_races
        return total / n_mc

    lo, hi = 0.0, 2.0
    while mean_kl(hi) < target_effect and hi < 10.0:
        hi *= 2.0
    for _ in range(28):
        mid = 0.5 * (lo + hi)
        if mean_kl(mid) < target_effect:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def run_power(
    features_df: pd.DataFrame,
    labels_df: pd.DataFrame,
    *,
    effects: tuple[float, ...] = DEFAULT_EFFECTS,
    sims: int = 400,
    n_boot: int = 2000,
    seed: int = DEFAULT_SEED,
    warmup: int = DEFAULT_WARMUP,
    step: int = DEFAULT_STEP,
) -> dict[str, Any]:
    """Prediction-blind power simulation using exact real race structure.

    Never reads `pred.csv`. Uses the same warmup/fold split as `run_tabicl.py`
    (dropping fold_0 as calibration warmup), fits baseline engine softmax temperature
    strictly on prior dates (`warmup + fold_0`), and estimates PASS probability
    (`95% day-cluster bootstrap CI lower bound of Δll > 0`) for each simulated effect.
    """
    _check_dev_dates(features_df["date"], "features")
    df = features_df[["race_id", "horse_no", "date", "ability"]].merge(
        labels_df[["race_id", "horse_no", "finish_pos"]],
        on=["race_id", "horse_no"],
        how="inner",
        validate="one_to_one",
    )
    df["ability"] = pd.to_numeric(df["ability"], errors="coerce")
    df["finish_pos"] = _parse_finish_pos(df["finish_pos"])
    bad_ids = set(df.loc[df["ability"].isna(), "race_id"])
    if bad_ids:
        df = df[~df["race_id"].isin(bad_ids)].copy()
    has_winner = df.groupby("race_id")["finish_pos"].apply(lambda s: bool((s == 1).any()))
    missing_winner_ids = set(has_winner[~has_winner].index)
    if missing_winner_ids:
        df = df[~df["race_id"].isin(missing_winner_ids)].copy()
    df["z"] = df["ability"] / 10.0
    df = df.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)

    fold_list = list(_folds(df["date"], warmup=warmup, step=step))
    if len(fold_list) < 2:
        raise ValueError(f"Insufficient race days for power simulation (warmup={warmup}, step={step})")

    # Prior calibration set = everything strictly before fold_1's first test day.
    scored_start = min(fold_list[1][1])
    cal_df = df[df["date"] < scored_start]
    scored_df = df[df["date"] >= scored_start].copy().reset_index(drop=True)
    if cal_df.empty or scored_df.empty:
        raise ValueError("Empty calibration or scored split in power simulation")

    w_eng = float(fit_weights(cal_df, ["z"])[0])
    base_scores = scored_df["z"].to_numpy(dtype=float) * w_eng

    # Build contiguous race slices and day mapping for fast vectorized simulation.
    race_slices: list[tuple[int, int]] = []
    race_day_idx_list: list[int] = []
    unique_days = sorted(scored_df["date"].unique())
    day_to_idx = {d: i for i, d in enumerate(unique_days)}
    n_days = len(unique_days)

    for _rid, g in scored_df.groupby("race_id", sort=False):
        idx = g.index.to_numpy()
        lo, hi = int(idx[0]), int(idx[-1]) + 1
        assert hi - lo == len(idx), "Scored races must be contiguous after sort"
        race_slices.append((lo, hi))
        race_day_idx_list.append(day_to_idx[str(g["date"].iloc[0])])

    race_day_idx = np.asarray(race_day_idx_list, dtype=int)
    n_races = len(race_slices)
    day_counts = np.bincount(race_day_idx, minlength=n_days).astype(float)

    rng = np.random.default_rng(seed)
    results = []
    for eff in effects:
        tau = _calibrate_tau_for_effect(race_slices, base_scores, float(eff), rng)
        passes = 0
        delta_means = np.empty(sims, dtype=float)
        se_vals = np.empty(sims, dtype=float)

        for t in range(sims):
            noise = rng.standard_normal(len(base_scores))
            perturbed = base_scores + tau * noise
            race_deltas = np.empty(n_races, dtype=float)
            for r_i, (lo, hi) in enumerate(race_slices):
                sb = base_scores[lo:hi]
                sb = sb - sb.max()
                log_pb = sb - np.log(np.exp(sb).sum())

                sp = perturbed[lo:hi]
                sp = sp - sp.max()
                log_pp = sp - np.log(np.exp(sp).sum())
                pp = np.exp(log_pp)

                u = rng.random()
                winner = int(np.searchsorted(np.cumsum(pp), u))
                if winner >= len(pp):
                    winner = len(pp) - 1
                race_deltas[r_i] = float(log_pp[winner] - log_pb[winner])

            day_sums = np.bincount(race_day_idx, weights=race_deltas, minlength=n_days)
            mean_d = float(day_sums.sum() / n_races)
            delta_means[t] = mean_d
            # Day-cluster bootstrap CI lower bound > 0
            b_idx = rng.integers(0, n_days, size=(n_boot, n_days))
            bs = day_sums[b_idx].sum(axis=1) / np.maximum(day_counts[b_idx].sum(axis=1), 1.0)
            ci_low = float(np.percentile(bs, 2.5))
            se_vals[t] = float(bs.std(ddof=1))
            if ci_low > 0.0:
                passes += 1

        mean_se = float(se_vals.mean())
        results.append({
            "target_effect_nats_per_race": float(eff),
            "calibrated_tau": round(tau, 5),
            "pass_probability": round(passes / sims, 4),
            "passes": int(passes),
            "sims": int(sims),
            "mean_simulated_delta_ll": round(float(delta_means.mean()), 6),
            "mean_day_cluster_se": round(mean_se, 6),
        })

    # Rough normal-approx MDE@80% power (two-sided 5% => z_0.975=1.96, 80% => z_0.80=0.8416)
    avg_se = float(np.mean([r["mean_day_cluster_se"] for r in results])) if results else None
    mde_80 = round(2.8016 * avg_se, 5) if avg_se is not None else None

    return {
        "schema": "au-tabicl-power/v1",
        "prediction_blind": True,
        "seed": seed,
        "sims": sims,
        "bootstrap": n_boot,
        "warmup_days": warmup,
        "step_days": step,
        "scored_start_date": scored_start,
        "scored_days": n_days,
        "scored_races": n_races,
        "baseline_engine_temp": round(w_eng, 5),
        "approx_mde_80_power": mde_80,
        "effects": results,
        "caveat": (
            "Idealized simulation assumes the challenger knows the simulated perturbation "
            "without extra estimation variance. Real finite-sample blend noise lowers power "
            "relative to these upper-bound estimates."
        ),
    }


def _write_output(out_arg: str | None, payload: dict[str, Any], default_name: str) -> Path | None:
    if not out_arg:
        return None
    p = Path(out_arg)
    if p.suffix.lower() == ".json":
        p.parent.mkdir(parents=True, exist_ok=True)
        dest = p
    else:
        p.mkdir(parents=True, exist_ok=True)
        dest = p / default_name
    dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--features", required=True, help="Path to features.csv.gz")
    ap.add_argument("--labels", required=True, help="Path to labels.csv.gz")
    ap.add_argument("--pred", default=None, help="Path to pred.csv (FORBIDDEN in --power mode)")
    ap.add_argument("--out", default=None, help="Output directory or .json file")
    ap.add_argument("--bootstrap", type=int, default=None, help="Bootstrap draws (default 10000 eval / 2000 power)")
    ap.add_argument("--null-draws", type=int, default=DEFAULT_NULL_DRAWS, help="Within-race permutation null draws (default 200; 0 skips)")
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--warmup", type=int, default=DEFAULT_WARMUP)
    ap.add_argument("--step", type=int, default=DEFAULT_STEP)
    ap.add_argument("--power", action="store_true", help="Run prediction-blind power simulation")
    ap.add_argument("--effects", default="0.005,0.010,0.015", help="Comma-separated simulated effects for --power")
    ap.add_argument("--sims", type=int, default=400, help="Monte Carlo trials per effect for --power")
    ap.add_argument("--leakage-audit-passed", action="store_true", help="Mark Stage 4 leakage audit passed")
    args = ap.parse_args(argv)

    if args.null_draws < 0:
        ap.error("--null-draws must be >= 0")

    if args.power:
        if args.pred is not None:
            raise ValueError("Refusing --pred in --power mode: power simulation must not read pred.csv")
        features_df = pd.read_csv(args.features)
        labels_df = pd.read_csv(args.labels, usecols=["race_id", "horse_no", "finish_pos"])
        effects = tuple(float(x.strip()) for x in args.effects.split(",") if x.strip())
        n_boot = args.bootstrap if args.bootstrap is not None else 2000
        payload = run_power(
            features_df,
            labels_df,
            effects=effects,
            sims=args.sims,
            n_boot=n_boot,
            seed=args.seed,
            warmup=args.warmup,
            step=args.step,
        )
        _write_output(args.out, payload, "power.json")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if not args.pred:
        ap.error("--pred is required unless --power is set")
    features_df = pd.read_csv(args.features)
    labels_df = pd.read_csv(args.labels)
    pred_df = pd.read_csv(args.pred)
    n_boot = args.bootstrap if args.bootstrap is not None else DEFAULT_BOOTSTRAP
    payload = evaluate_predictions(
        features_df, labels_df, pred_df,
        n_boot=n_boot, seed=args.seed, leakage_audit_passed=args.leakage_audit_passed,
        null_draws=args.null_draws,
    )
    _write_output(args.out, payload, "eval_summary.json")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
