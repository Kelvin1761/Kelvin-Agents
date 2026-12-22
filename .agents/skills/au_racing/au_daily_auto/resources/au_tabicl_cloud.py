"""Frozen AU TabICL cloud prediction script (EXP-20261222-43); runs under /content."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

START = "2026-08-05"
MAX_DEV_END = "2026-11-23"
TRAIN_FEATURES_GLOB = "features_part_*.csv.gz"
TRAIN_LABELS_NAME = "train_labels.csv.gz"
CURRENT_NAME = "prerace.csv"
TRAIN_LABEL_COLUMNS = ["race_id", "horse_no", "finish_pos"]

MODEL_NAME = "TabICLv2"
SEED = 20261222
N_ESTIMATORS = 2

ID_COLS = frozenset({"race_id", "date", "horse_no", "horse"})
RACE_CTX_COLS = frozenset({"distance_m", "field_size"})
FORBIDDEN_COL_RE = re.compile(
    r"(^|_)(odds|market|price|sp|bsp|result|results|finish|pos|actual|"
    r"dividend|dividends|margin|profit|roi|pnl|verdict|flucs|opening|closing|"
    r"starting)(_|$)"
)


def sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def check_feature_columns(columns) -> list[str]:
    bad = [c for c in columns if FORBIDDEN_COL_RE.search(str(c).lower())]
    if bad:
        raise ValueError(f"Forbidden market/result columns in features: {bad}")
    feat_cols = [c for c in columns if c not in ID_COLS]
    if not feat_cols:
        raise ValueError("No numeric feature columns found after dropping ID columns")
    return feat_cols


def build_feature_matrix(df: pd.DataFrame, feat_cols: list[str]) -> np.ndarray:
    """Raw float32 features + within-race demeaned differences (matches run_tabicl.py)."""
    X = df[feat_cols].apply(pd.to_numeric, errors="raise").astype(np.float32)
    rel_cols = [c for c in feat_cols if c not in RACE_CTX_COLS]
    if rel_cols:
        g = X[rel_cols].groupby(df["race_id"])
        Z = (X[rel_cols] - g.transform("mean")).add_suffix("_d").astype(np.float32)
        out = pd.concat([X, Z], axis=1)
    else:
        out = X
    return out.to_numpy(dtype=np.float32)


def _predict_proba_chunked(model, X: np.ndarray, chunk: int = 20000) -> np.ndarray:
    parts = [model.predict_proba(X[i:i + chunk])[:, 1] for i in range(0, len(X), chunk)]
    return np.concatenate(parts) if parts else np.empty(0, dtype=float)


def main(root: Path = Path("/content")) -> None:
    from tabicl import TabICLClassifier

    feat_paths = sorted(root.glob(TRAIN_FEATURES_GLOB))
    if not feat_paths:
        raise ValueError("missing training feature parts")
    lbl_path = root / TRAIN_LABELS_NAME
    cur_path = root / CURRENT_NAME

    parts = [pd.read_csv(p) for p in feat_paths]
    if any(list(p.columns) != list(parts[0].columns) for p in parts):
        raise ValueError("training part columns mismatch")
    train_feat = pd.concat(parts, ignore_index=True)
    feat_cols = check_feature_columns(train_feat.columns)
    train_lbl = pd.read_csv(lbl_path)
    if list(train_lbl.columns) != TRAIN_LABEL_COLUMNS:
        raise ValueError("training labels must contain only race_id,horse_no,finish_pos")
    current = pd.read_csv(cur_path)
    if list(current.columns) != list(train_feat.columns):
        raise ValueError("prerace columns do not match training")
    if train_feat.empty or current.empty:
        raise ValueError("empty training or prerace input")
    if not train_feat["date"].astype(str).between(START, MAX_DEV_END).all():
        raise ValueError("training outside dev period")
    if current["date"].astype(str).min() <= MAX_DEV_END:
        raise ValueError("prerace date overlaps dev period")
    if train_feat.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("duplicate training keys")
    if train_lbl.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("duplicate label keys")
    if current.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("duplicate prerace keys")

    df = train_feat.merge(train_lbl, on=["race_id", "horse_no"], how="left", validate="one_to_one")
    df["finish_pos"] = pd.to_numeric(df["finish_pos"], errors="raise")
    df = df.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)
    current = current.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)

    X_train_all = build_feature_matrix(df, feat_cols)
    pos = df["finish_pos"].to_numpy(dtype=float)
    tr_mask = np.isfinite(pos)
    X_tr = X_train_all[tr_mask]
    y_win = (pos[tr_mask] == 1).astype(int)
    y_top3 = (pos[tr_mask] <= 3).astype(int)
    if len(set(y_win)) != 2 or len(set(y_top3)) != 2:
        raise ValueError("training targets lack both classes")

    X_cur = build_feature_matrix(current, feat_cols)

    m_win = TabICLClassifier(random_state=SEED, n_estimators=N_ESTIMATORS)
    m_win.fit(X_tr, y_win)
    p_win = _predict_proba_chunked(m_win, X_cur)

    m_top3 = TabICLClassifier(random_state=SEED + 1, n_estimators=N_ESTIMATORS)
    m_top3.fit(X_tr, y_top3)
    p_top3 = _predict_proba_chunked(m_top3, X_cur)

    for arr in (p_win, p_top3):
        if not np.isfinite(arr).all() or (arr < 0).any() or (arr > 1).any():
            raise ValueError("invalid predictions")

    out = current[["race_id", "horse_no"]].copy()
    out["p_win"] = p_win
    out["p_top3"] = p_top3
    out_path = root / "pred.csv"
    out.to_csv(out_path, index=False)

    model_spec = {"name": MODEL_NAME, "random_state": SEED, "n_estimators": N_ESTIMATORS}
    training_sha = {
        **{p.name: sha256(p) for p in feat_paths},
        TRAIN_LABELS_NAME: sha256(lbl_path),
    }
    script_sha = sha256(__file__)
    model_manifest = {
        "model": model_spec,
        "script_sha256": script_sha,
        "training_sha256": training_sha,
    }
    meta = {
        **model_manifest,
        "input_sha256": sha256(cur_path),
        "output_sha256": sha256(out_path),
        "model_sha256": hashlib.sha256(
            json.dumps(model_manifest, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest(),
    }
    (root / "pred_meta.json").write_text(json.dumps(meta, sort_keys=True), encoding="utf-8")


if __name__ == "__main__":
    main()
