"""Pure shared feature, column, and scoring helpers for AU TabICL (EXP-20261222-43).

Matches docs/experiments/patches/au_tabicl_20261222/{replay_features,run_tabicl,evaluate}.py
without importing engine I/O modules at load time or touching market/odds/SP/result fields.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

EXPERIMENT_ID = "EXP-20261222-43"
START = "2026-08-05"
MAX_DEV_END = "2026-11-23"
HOLDOUT_START = "2026-11-24"
MIN_LOADED_RUNNERS = 4
DEFAULT_SEED = 20261222
DEFAULT_N_ESTIMATORS = 2

ID_COLS = frozenset({"race_id", "date", "horse_no", "horse"})
RACE_CTX_COLS = frozenset({"distance_m", "field_size"})
LABEL_COLUMNS = ("race_id", "horse_no", "finish_pos", "sp")
TRAIN_LABEL_COLUMNS = ("race_id", "horse_no", "finish_pos")

FORBIDDEN_COL_RE = re.compile(
    r"(^|_)(odds|market|price|sp|bsp|result|results|finish|pos|actual|"
    r"dividend|dividends|margin|profit|roi|pnl|verdict|flucs|opening|closing|"
    r"starting)(_|$)"
)


def check_forbidden_feature_columns(columns: Sequence[str]) -> None:
    """Raise ValueError if any feature column looks like market/odds/SP/result data."""
    bad = [c for c in columns if FORBIDDEN_COL_RE.search(str(c).lower())]
    if bad:
        raise ValueError(f"Forbidden market/result columns in features: {bad}")


def feature_columns(matrix_keys: Sequence[str], feature_keys: Sequence[str]) -> list[str]:
    """Canonical AU TabICL input column order matching replay_features.py."""
    cols = [
        "race_id",
        "date",
        "horse_no",
        "horse",
        "ability",
        *[f"m_{k}" for k in matrix_keys],
        *[f"f_{k}" for k in feature_keys],
        "barrier",
        "weight_kg",
        "distance_m",
        "field_size",
    ]
    check_forbidden_feature_columns(cols)
    return cols


def parse_int(value: Any, default: int | None = None) -> int | None:
    match = re.search(r"-?\d+", str(value or ""))
    return int(match.group(0)) if match else default


def parse_float(value: Any, default: float | None = None) -> float | None:
    match = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    return float(match.group(0)) if match else default


def parse_distance_m(value: Any) -> int | None:
    if value is None:
        return None
    m = re.search(r"\d{3,4}", str(value))
    return int(m.group(0)) if m else None


def num_or_blank(value: Any, ndigits: int = 6) -> float | str:
    if value is None or isinstance(value, bool):
        return ""
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(fv):
        return ""
    return round(fv, ndigits)


def get_true_horse_name(horse: Mapping[str, Any]) -> str:
    data = horse.get("_data") or {}
    facts = data.get("facts_section") or "" if isinstance(data, Mapping) else ""
    match = re.search(r"^\[\d+\]\s+([^(]+?)(?:\s+\(\d+\))?\n", str(facts))
    if match:
        return match.group(1).strip()
    name = horse.get("horse_name") or horse.get("name") or ""
    return str(name).strip()


def build_feature_row(
    *,
    race_id: str,
    date_str: str,
    horse_no: int,
    horse_name: str,
    horse: Mapping[str, Any],
    ability_score: Any,
    matrix_scores: Mapping[str, Any],
    feature_scores: Mapping[str, Any],
    matrix_keys: Sequence[str],
    feature_keys: Sequence[str],
    distance_m: int | None,
    field_size: int,
) -> dict[str, Any]:
    """Build one feature row matching replay_features.py field names and rounding."""
    row: dict[str, Any] = {
        "race_id": race_id,
        "date": date_str,
        "horse_no": int(horse_no),
        "horse": horse_name,
        "ability": num_or_blank(ability_score, 6),
        "barrier": num_or_blank(parse_float(horse.get("barrier")), 2),
        "weight_kg": num_or_blank(parse_float(horse.get("weight")), 2),
        "distance_m": "" if distance_m is None else int(distance_m),
        "field_size": int(field_size),
    }
    for k in matrix_keys:
        row[f"m_{k}"] = num_or_blank(matrix_scores.get(k), 6)
    for k in feature_keys:
        # Preserve legitimate 0.0 scores; keep missing values blank (never `or`).
        row[f"f_{k}"] = num_or_blank(feature_scores.get(k), 6)
    return row


def check_model_feature_columns(columns: Sequence[str]) -> list[str]:
    check_forbidden_feature_columns(columns)
    feat_cols = [c for c in columns if c not in ID_COLS]
    if not feat_cols:
        raise ValueError("No numeric feature columns found after dropping ID columns")
    return feat_cols


def build_feature_matrix(df: Any, feat_cols: Sequence[str]):
    """Raw float32 features plus within-race demeaned differences (matches run_tabicl.py)."""
    import numpy as np
    import pandas as pd

    X = df[list(feat_cols)].apply(pd.to_numeric, errors="raise").astype(np.float32)
    rel_cols = [c for c in feat_cols if c not in RACE_CTX_COLS]
    if rel_cols:
        g = X[rel_cols].groupby(df["race_id"])
        Z = (X[rel_cols] - g.transform("mean")).add_suffix("_d").astype(np.float32)
        out = pd.concat([X, Z], axis=1)
    else:
        out = X
    return out.to_numpy(dtype=np.float32)


def logit_scalar(p: float) -> float:
    pc = min(1.0 - 1e-4, max(1e-4, float(p)))
    return math.log(pc / (1.0 - pc))


def logit_array(p):
    import numpy as np

    pc = np.clip(np.asarray(p, dtype=float), 1e-4, 1.0 - 1e-4)
    return np.log(pc / (1.0 - pc))


def softmax(values: Sequence[float]) -> list[float]:
    if not values:
        raise ValueError("empty softmax input")
    mx = max(values)
    exps = [math.exp(max(-60.0, float(v) - mx)) for v in values]
    total = sum(exps)
    if not math.isfinite(total) or total <= 0.0:
        raise ValueError("invalid softmax denominator")
    return [e / total for e in exps]


def race_nll_from_arrays(scores, race_codes, win_mask, n_races: int):
    """Dead-heat-safe per-race within-field softmax win log-loss (matches evaluate.py)."""
    import numpy as np

    mx = np.full(n_races, -np.inf, dtype=float)
    np.maximum.at(mx, race_codes, scores)
    e = np.exp(np.clip(scores - mx[race_codes], -60.0, 0.0))
    den = np.bincount(race_codes, weights=e, minlength=n_races)
    nll_i = -(np.log(e + 1e-300) - np.log(den[race_codes] + 1e-300))
    k = np.bincount(race_codes, weights=win_mask.astype(float), minlength=n_races)
    v = np.bincount(race_codes, weights=win_mask.astype(float) * nll_i, minlength=n_races)
    return np.where(k > 0, v / np.maximum(k, 1.0), np.nan)


def fit_weights_arrays(X, race_codes, win_mask, n_races: int):
    """Non-negative MLE softmax weights (matches evaluate.py L-BFGS-B objective and bounds)."""
    import numpy as np
    from scipy.optimize import minimize

    def obj(w) -> float:
        vals = race_nll_from_arrays(X @ w, race_codes, win_mask, n_races)
        return float(np.nanmean(vals))

    x0 = np.full(X.shape[1], 0.5, dtype=float)
    res = minimize(obj, x0, method="L-BFGS-B", bounds=[(0.0, 20.0)] * X.shape[1])
    if not res.success or not np.isfinite(res.x).all():
        raise ValueError(f"weight fit failed: {res.message}")
    return np.asarray(res.x, dtype=float)
