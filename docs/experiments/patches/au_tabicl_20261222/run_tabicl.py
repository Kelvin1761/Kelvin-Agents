#!/usr/bin/env python3
"""AU TabICL strictly walk-forward runner.

Reads `features.csv.gz` and `labels.csv.gz` produced by `replay_features.py`.
- Only `race_id`, `horse_no`, `finish_pos` are read from `labels` (never `sp` or odds).
- Feature matrix uses engine/card numeric features plus within-race demeaned differences
  for horse-varying columns (matching the HKJC TabICL recipe).
- First `warmup` race days (default 60) seed training; thereafter folds advance every
  `step` calendar days (default 14). Every training row satisfies `date < min(test_dates)`.
- Outputs `pred.csv` with columns: `race_id,horse_no,date,fold,p_win,p_top3`.
- Keeps `--smoke` (synthetic dummy run) and supports `--fake` / `FAKE=1` (HistGBT fallback
  for local integration testing without installing `tabicl`).
"""
from __future__ import annotations

import argparse
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path

START = "2026-08-05"
MAX_DEV_END = "2026-11-23"
HOLDOUT_START = "2026-11-24"

ID_COLS = frozenset({"race_id", "date", "horse_no", "horse"})
RACE_CTX_COLS = frozenset({"distance_m", "field_size"})
FORBIDDEN_COL_RE = re.compile(
    r"(^|_)(odds|market|price|sp|bsp|result|results|finish|pos|actual|"
    r"dividend|dividends|margin|profit|roi|pnl|verdict|flucs|opening|closing|"
    r"starting)(_|$)"
)


def folds(days, warmup: int = 60, step: int = 14):
    """Yield `(train_days, test_days)` strictly forward in non-overlapping calendar steps."""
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


def check_feature_columns(columns) -> list[str]:
    bad = [c for c in columns if FORBIDDEN_COL_RE.search(str(c).lower())]
    if bad:
        raise ValueError(f"Forbidden market/result columns in features: {bad}")
    feat_cols = [c for c in columns if c not in ID_COLS]
    if not feat_cols:
        raise ValueError("No numeric feature columns found after dropping ID columns")
    return feat_cols


def build_feature_matrix(df, feat_cols: list[str]):
    """Build float32 matrix of raw numeric features + within-race demeaned differences."""
    import numpy as np
    import pandas as pd

    X = df[feat_cols].apply(pd.to_numeric, errors="raise").astype(np.float32)
    rel_cols = [c for c in feat_cols if c not in RACE_CTX_COLS]
    if rel_cols:
        g = X[rel_cols].groupby(df["race_id"])
        Z = (X[rel_cols] - g.transform("mean")).add_suffix("_d").astype(np.float32)
        out = pd.concat([X, Z], axis=1)
    else:
        out = X
    return out.to_numpy(dtype=np.float32)


def _make_model(kind: str, seed: int, n_estimators: int):
    if kind == "dummy":
        from sklearn.dummy import DummyClassifier
        return DummyClassifier(strategy="prior")
    if kind == "fake":
        from sklearn.ensemble import HistGradientBoostingClassifier
        return HistGradientBoostingClassifier(max_iter=30, random_state=seed)
    from tabicl import TabICLClassifier
    return TabICLClassifier(random_state=seed, n_estimators=n_estimators)


def _predict_proba_chunked(model, X, chunk: int = 20000):
    import numpy as np

    parts = [model.predict_proba(X[i:i + chunk])[:, 1] for i in range(0, len(X), chunk)]
    return np.concatenate(parts) if parts else np.empty(0, dtype=float)


def load_real_data(features_path: str | Path, labels_path: str | Path, dev_end: str):
    """Load and join features + finish_pos only (never `sp`), enforcing dev date bounds."""
    import pandas as pd

    if dev_end < START:
        raise ValueError(f"Invalid --dev-end {dev_end} (< {START})")
    if dev_end >= HOLDOUT_START:
        raise RuntimeError(f"Refusing holdout --dev-end {dev_end} (>= {HOLDOUT_START})")

    feat_df = pd.read_csv(features_path)
    feat_cols = check_feature_columns(feat_df.columns)
    for req in ("race_id", "date", "horse_no"):
        if req not in feat_df.columns:
            raise ValueError(f"Missing required column in features: {req}")

    feat_df["date"] = feat_df["date"].astype(str)
    if feat_df.empty:
        raise ValueError("features file is empty")
    if feat_df["date"].min() < START:
        raise ValueError(f"features contain date before START ({START}): {feat_df['date'].min()}")
    if feat_df["date"].max() >= HOLDOUT_START:
        raise RuntimeError(f"Holdout date detected in features: {feat_df['date'].max()}")
    if feat_df["date"].max() > dev_end:
        raise ValueError(f"features contain date after --dev-end ({dev_end}): {feat_df['date'].max()}")
    if feat_df.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("Duplicate (race_id, horse_no) keys in features")

    # Never read `sp` or odds into training!
    lbl_df = pd.read_csv(labels_path, usecols=["race_id", "horse_no", "finish_pos"])
    if lbl_df.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("Duplicate (race_id, horse_no) keys in labels")

    df = feat_df.merge(lbl_df, on=["race_id", "horse_no"], how="left", validate="one_to_one")
    if df.empty:
        raise ValueError("No overlapping rows between features and labels")
    df["finish_pos"] = pd.to_numeric(df["finish_pos"], errors="raise")
    df = df.sort_values(["date", "race_id", "horse_no"]).reset_index(drop=True)
    return df, feat_cols


def run_walk_forward(
    df,
    feat_cols: list[str],
    *,
    kind: str,
    warmup: int = 60,
    step: int = 14,
    seed: int = 20261222,
    n_estimators: int = 2,
    out_path: Path | None = None,
    max_train_rows: int | None = None,
):
    """Run strictly forward predictions for `p_win` and `p_top3` across folds."""
    import numpy as np
    import pandas as pd

    X = build_feature_matrix(df, feat_cols)
    pos = df["finish_pos"].to_numpy(dtype=float)
    y_win = (pos == 1).astype(int)
    y_top3 = (pos <= 3).astype(int)
    dates_arr = df["date"].to_numpy()
    results = []
    rng = np.random.default_rng(seed)

    for fold_idx, (tr_days, te_days) in enumerate(folds(df["date"], warmup=warmup, step=step)):
        if max(tr_days) >= min(te_days):
            raise RuntimeError(f"Fold leakage detected at fold {fold_idx}")
        tr_mask = np.isin(dates_arr, tr_days) & np.isfinite(pos)
        te_mask = np.isin(dates_arr, te_days)
        tr_idx = np.flatnonzero(tr_mask)
        if max_train_rows is not None and len(tr_idx) > max_train_rows:
            tr_idx = np.sort(rng.choice(tr_idx, size=max_train_rows, replace=False))
        if len(set(y_win[tr_idx])) != 2:
            raise ValueError(f"Fold {fold_idx} win target lacks both classes")
        if len(set(y_top3[tr_idx])) != 2:
            raise ValueError(f"Fold {fold_idx} top3 target lacks both classes")

        t0 = time.time()
        m_win = _make_model(kind, seed + fold_idx * 2, n_estimators)
        m_win.fit(X[tr_idx], y_win[tr_idx])
        p_win = _predict_proba_chunked(m_win, X[te_mask])

        m_top3 = _make_model(kind, seed + fold_idx * 2 + 1, n_estimators)
        m_top3.fit(X[tr_idx], y_top3[tr_idx])
        p_top3 = _predict_proba_chunked(m_top3, X[te_mask])

        part = df.loc[te_mask, ["race_id", "horse_no", "date"]].copy()
        part["fold"] = fold_idx
        part["p_win"] = p_win
        part["p_top3"] = p_top3
        results.append(part)

        if out_path is not None:
            merged = pd.concat(results, ignore_index=True)
            tmp = out_path.with_suffix(out_path.suffix + ".tmp")
            merged.to_csv(tmp, index=False)
            tmp.replace(out_path)

        print(
            f"fold={fold_idx} train={len(tr_idx)} test={int(te_mask.sum())} "
            f"test_dates={min(te_days)}..{max(te_days)} elapsed={time.time() - t0:.1f}s",
            flush=True,
        )

    if not results:
        raise ValueError(f"Insufficient race days for warmup={warmup}, step={step}")
    return pd.concat(results, ignore_index=True)


def make_smoke_data():
    import pandas as pd

    dates = [(date(2026, 8, 5) + timedelta(days=i)).isoformat() for i in range(75)]
    rows = []
    for d in dates:
        for j in range(1, 5):
            rows.append({
                "race_id": f"{d}|smoke|1",
                "date": d,
                "horse_no": j,
                "horse": f"H{j}",
                "ability": float(70 - j * 3),
                "distance_m": 1200,
                "field_size": 4,
                "finish_pos": j,
            })
    return pd.DataFrame(rows), ["ability", "distance_m", "field_size"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--features", help="Path to features.csv.gz from replay_features.py")
    ap.add_argument("--labels", help="Path to labels.csv.gz from replay_features.py")
    ap.add_argument("--out", help="Output path for pred.csv")
    ap.add_argument("--dev-end", default=MAX_DEV_END, help=f"Frozen dev end date (<= {MAX_DEV_END})")
    ap.add_argument("--warmup", type=int, default=60)
    ap.add_argument("--step", type=int, default=14)
    ap.add_argument("--seed", type=int, default=20261222)
    ap.add_argument("--n-estimators", type=int, default=2)
    ap.add_argument("--max-train-rows", type=int, default=None)
    ap.add_argument("--fake", action="store_true", help="Use HistGradientBoosting instead of TabICL")
    ap.add_argument("--smoke", action="store_true", help="Synthetic dummy smoke check")
    args = ap.parse_args(argv)

    if args.smoke:
        df, feat_cols = make_smoke_data()
        kind = "dummy"
        out_path = Path(args.out) if args.out else None
    else:
        if not args.features or not args.labels or not args.out:
            ap.error("--features, --labels, and --out are required unless --smoke is set")
        df, feat_cols = load_real_data(args.features, args.labels, args.dev_end)
        kind = "fake" if (args.fake or os.environ.get("FAKE")) else "tabicl"
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)

    out = run_walk_forward(
        df,
        feat_cols,
        kind=kind,
        warmup=args.warmup,
        step=args.step,
        seed=args.seed,
        n_estimators=args.n_estimators,
        out_path=out_path,
        max_train_rows=args.max_train_rows,
    )
    print(f"folds={out['fold'].nunique()} rows={len(out)} kind={kind} smoke={args.smoke}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
