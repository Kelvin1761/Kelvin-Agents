#!/usr/bin/env python3
"""Freeze EXP-20261222-43 AU TabICL parameters from v3 dev features, labels, and pred.

Uses the exact same non-negative L-BFGS-B softmax objective as evaluate.py, fit once
across ALL out-of-fold predictions. Writes a stripped train_labels.csv.gz (never SP/odds)
to --train-dir and produces au_tabicl_frozen.json, printing the new resource SHA-256
to record in .agents/scripts/colab_job.py (AU_TABICL_RESOURCE_SHA256).
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from au_tabicl_features import (  # noqa: E402
    DEFAULT_N_ESTIMATORS,
    DEFAULT_SEED,
    EXPERIMENT_ID,
    HOLDOUT_START,
    MAX_DEV_END,
    START,
    TRAIN_LABEL_COLUMNS,
    check_forbidden_feature_columns,
    fit_weights_arrays,
    logit_array,
)

DEFAULT_CLOUD = HERE / "resources/au_tabicl_cloud.py"
DEFAULT_OUTPUT = HERE / "resources/au_tabicl_frozen.json"
DEFAULT_TRAIN_DIR = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/au-tabicl-paper")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_stripped_train_labels(labels_path: Path, dest: Path) -> str:
    """Copy only (race_id, horse_no, finish_pos) to gzip CSV; never copy `sp` or odds."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    open_fn = gzip.open if str(labels_path).endswith(".gz") else open
    try:
        with open_fn(labels_path, "rt", encoding="utf-8-sig", newline="") as fin, \
                gzip.open(tmp, "wt", encoding="utf-8", newline="") as fout:
            reader = csv.DictReader(fin)
            fields = set(reader.fieldnames or [])
            if not set(TRAIN_LABEL_COLUMNS) <= fields:
                raise ValueError(f"labels missing required columns {TRAIN_LABEL_COLUMNS}")
            writer = csv.DictWriter(fout, fieldnames=list(TRAIN_LABEL_COLUMNS))
            writer.writeheader()
            for row in reader:
                writer.writerow({k: row[k] for k in TRAIN_LABEL_COLUMNS})
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    return sha256(dest)


def split_training_features(source: Path, dest: Path, limit: int = 8_500_000) -> dict[str, str]:
    """Write independently scannable CSV parts with a header in each."""
    dest.mkdir(parents=True, exist_ok=True)
    hashes = {}
    open_fn = gzip.open if str(source).endswith(".gz") else open
    with open_fn(source, "rt", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader)
        def encode(row):
            buf = io.StringIO(newline="")
            csv.writer(buf, lineterminator="\n").writerow(row)
            return buf.getvalue().encode("utf-8")
        head = encode(header)
        output = None
        path = None
        size = 0
        try:
            for row in reader:
                data = encode(row)
                if len(head) + len(data) >= limit:
                    raise ValueError("training row exceeds part limit")
                if output is None or size + len(data) >= limit:
                    if output is not None:
                        output.close()
                        assert path is not None
                        hashes[path.name] = sha256(path)
                    path = dest / f"features_part_{len(hashes) + 1:03d}.csv.gz"
                    output = gzip.open(path, "wb")
                    output.write(head)
                    size = len(head)
                output.write(data)
                size += len(data)
        finally:
            if output is not None:
                output.close()
        if output is None or path is None:
            raise ValueError("empty training features")
        hashes[path.name] = sha256(path)
    return hashes

def _check_dev_dates(series, name: str) -> None:
    ds = series.astype(str)
    if ds.empty:
        raise ValueError(f"{name} is empty")
    if ds.min() < START:
        raise ValueError(f"{name} contains date before {START}: {ds.min()}")
    if ds.max() >= HOLDOUT_START or ds.max() > MAX_DEV_END:
        raise ValueError(f"{name} contains non-dev date: {ds.max()}")


def freeze(
    features_path: Path,
    labels_path: Path,
    pred_path: Path,
    *,
    train_dir: Path,
    cloud_path: Path = DEFAULT_CLOUD,
) -> dict:
    import numpy as np
    import pandas as pd

    features_df = pd.read_csv(features_path)
    feat_cols = list(features_df.columns)
    check_forbidden_feature_columns(feat_cols)
    _check_dev_dates(features_df["date"], "features")
    if features_df.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("duplicate (race_id, horse_no) in features")

    # Never read `sp` or odds.
    labels_df = pd.read_csv(labels_path, usecols=list(TRAIN_LABEL_COLUMNS))
    if labels_df.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("duplicate (race_id, horse_no) in labels")

    pred_df = pd.read_csv(pred_path)
    _check_dev_dates(pred_df["date"], "pred")
    if pred_df.duplicated(subset=["race_id", "horse_no"]).any():
        raise ValueError("duplicate (race_id, horse_no) in pred")

    feat_sub = features_df[["race_id", "horse_no", "date", "ability"]].copy()
    feat_sub["ability"] = pd.to_numeric(feat_sub["ability"], errors="coerce")
    lbl_sub = labels_df.copy()
    lbl_sub["finish_pos"] = pd.to_numeric(lbl_sub["finish_pos"], errors="coerce")
    pred_sub = pred_df[["race_id", "horse_no", "date", "fold", "p_win"]].copy()
    pred_sub["p_win"] = pd.to_numeric(pred_sub["p_win"], errors="raise")
    if not np.isfinite(pred_sub["p_win"].to_numpy(dtype=float)).all() or not pred_sub["p_win"].between(0.0, 1.0).all():
        raise ValueError("invalid p_win values in pred")

    merged = (
        pred_sub.merge(feat_sub, on=["race_id", "horse_no", "date"], how="inner", validate="one_to_one")
        .merge(lbl_sub, on=["race_id", "horse_no"], how="left", validate="one_to_one")
    )
    if merged.empty:
        raise ValueError("no overlapping rows across features, labels, and pred")

    bad_ability = set(merged.loc[merged["ability"].isna(), "race_id"])
    if bad_ability:
        merged = merged[~merged["race_id"].isin(bad_ability)].copy()
    has_winner = merged.groupby("race_id")["finish_pos"].apply(lambda s: bool((s == 1).any()))
    missing_winner = set(has_winner[~has_winner].index)
    if missing_winner:
        merged = merged[~merged["race_id"].isin(missing_winner)].copy()
    if merged.empty:
        raise ValueError("no races with a matched winner remain after filtering")

    z = (merged["ability"].to_numpy(dtype=float) / 10.0)
    lt_win = logit_array(merged["p_win"].to_numpy(dtype=float))
    win_mask = (merged["finish_pos"].to_numpy(dtype=float) == 1.0)
    u, race_codes = np.unique(merged["race_id"].to_numpy(), return_inverse=True)

    engine_weight = float(fit_weights_arrays(z[:, None], race_codes, win_mask, len(u))[0])
    blend_weights = [float(x) for x in fit_weights_arrays(np.asfortranarray(np.column_stack([z, lt_win])), race_codes, win_mask, len(u))]

    train_dir = Path(train_dir)
    train_dir.mkdir(parents=True, exist_ok=True)
    feature_hashes = split_training_features(features_path, train_dir)
    dest_labels = train_dir / "train_labels.csv.gz"
    labels_sha = write_stripped_train_labels(labels_path, dest_labels)
    cloud_sha = sha256(cloud_path)

    return {
        "experiment": EXPERIMENT_ID,
        "version": 1,
        "frozen": True,
        "dev_period": [START, MAX_DEV_END],
        "engine_weight": engine_weight,
        "blend_weights": blend_weights,
        "fit_races": int(len(u)),
        "fit_days": int(merged["date"].nunique()),
        "fit_folds": sorted(int(f) for f in merged["fold"].unique()),
        "fit_source_sha256": sha256(pred_path),
        "input_columns": feat_cols,
        "training_columns": list(TRAIN_LABEL_COLUMNS),
        "model": {
            "name": "TabICLv2",
            "random_state": DEFAULT_SEED,
            "n_estimators": DEFAULT_N_ESTIMATORS,
        },
        "thresholds": {
            "min_races": 2000,
            "min_days": 40,
            "bootstrap": 10000,
            "seed": DEFAULT_SEED,
            "auc_ci_low": -0.0015,
            "gold_good_pp": -1.0,
        },
        "training_sha256": {
            **feature_hashes,
            "train_labels.csv.gz": labels_sha,
        },
        "cloud_sha256": cloud_sha,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--features", type=Path, required=True, help="v3 features.csv.gz")
    ap.add_argument("--labels", type=Path, required=True, help="v3 labels.csv.gz")
    ap.add_argument("--pred", type=Path, required=True, help="v3 pred.csv")
    ap.add_argument("--train-dir", type=Path, default=DEFAULT_TRAIN_DIR)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args(argv)

    result = freeze(
        args.features,
        args.labels,
        args.pred,
        train_dir=args.train_dir,
    )
    payload = json.dumps(result, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False) + "\n"
    if args.overwrite:
        tmp = args.output.with_name(args.output.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        tmp.replace(args.output)
    else:
        with args.output.open("x", encoding="utf-8") as f:
            f.write(payload)
    new_sha = sha256(args.output)
    print(json.dumps({
        "output": str(args.output),
        "au_tabicl_resource_sha256": new_sha,
        "engine_weight": result["engine_weight"],
        "blend_weights": result["blend_weights"],
        "fit_races": result["fit_races"],
        "fit_days": result["fit_days"],
    }, ensure_ascii=False, indent=2))
    print(f"Update colab_job.py: AU_TABICL_RESOURCE_SHA256 = {new_sha!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
