"""Standalone CPU runner. One row per target runner, with separately dated training labels."""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.tree import DecisionTreeRegressor

INVENTORY = {
    "stability": (
        "prior_finish_fraction",
        "prior_top3_rate",
        "prior_finish_sd",
        "prior_margin",
        "prior_quality_raw",
    ),
    "preparation": ("prior_trial_days", "prior_trial_fraction", "prior_trial_margin"),
    "jockey_trainer": ("prior_same_rider_rate", "prior_same_trainer_rate"),
    "class_weight": ("prior_class", "prior_purse", "prior_weight", "prior_hc"),
    "track": ("prior_last_venue_rate", "prior_wet_rate"),
    "form_line": ("prior_opponent_next_rate",),
    "race_shape": ("prior_draw", "prior_settled", "prior_at400"),
    "distance": ("prior_trip_m", "prior_longest_placed_m"),
    "pace_perf": ("prior_race_l600", "prior_winner_mps"),
    "sectional": ("prior_runner_l600",),
}
FEATURES = tuple(c for group in INVENTORY.values() for c in group)
JOINT_DIMS = tuple(d for d in INVENTORY if d not in ("sectional", "pace_perf"))
GROUPS = {d: cols for d, cols in INVENTORY.items() if d != "sectional"}
GROUPS["joint"] = tuple(c for d in JOINT_DIMS for c in INVENTORY[d])
CONTRASTS = {d: ("current",) if d == "joint" else ("current", "more_data") for d in GROUPS}
KEY = ["race_id", "horse_no"]
COLUMNS = ("date", *KEY, "finish_pos", "label_from", "label_until", *FEATURES)
MODEL_COLUMNS = tuple(c for c in COLUMNS if c not in INVENTORY["sectional"])
START, END = "2026-08-05", "2026-11-23"


def validate(frame):
    if set(frame.columns) not in (set(COLUMNS), set(MODEL_COLUMNS)) or frame.empty or frame.duplicated(KEY).any():
        raise ValueError("incomplete, duplicate or unapproved input columns/keys")
    for key in ("date", "label_from", "label_until"):
        days = frame[key].dropna().astype(str)
        if not days.str.fullmatch(r"\d{4}-\d{2}-\d{2}").all() or (days > END).any():
            raise ValueError("date outside development inventory")
        pd.to_datetime(days, format="%Y-%m-%d", errors="raise")
    ids = frame.race_id.str.split("|", regex=False)
    if (
        frame.date.isna().any()
        or not ids.str.len().eq(3).all()
        or not ids.str[0].eq(frame.date).all()
        or not ids.str[2].str.fullmatch(r"[1-9]\d*").all()
        or not ids.str[1].str.contains(r"[A-Za-z]{3}").all()
    ):
        raise ValueError("invalid identity")
    for col in (*(c for c in FEATURES if c in frame), "finish_pos", "horse_no"):
        vals = pd.to_numeric(frame[col], errors="raise")
        if not np.isfinite(vals.dropna()).all():
            raise ValueError("nonfinite " + col)
        if col in ("horse_no", "finish_pos") and ((vals.dropna() % 1 != 0) | (vals.dropna() <= 0)).any():
            raise ValueError("invalid " + col)
    if (
        frame.horse_no.isna().any()
        or (frame.label_from.fillna(frame.date) < frame.date).any()
        or (frame.label_until.fillna("9999") < frame.date).any()
        or (frame.label_until.fillna("9999") <= frame.label_from.fillna("0000")).any()
        or frame.finish_pos.notna().ne(frame.label_from.notna()).any()
    ):
        raise ValueError("invalid label provenance")


def fit_day(train, target, columns):
    x = train[list(columns)]
    usable = x.notna().any(axis=1)
    x = x.loc[usable]
    x = x.dropna(axis=1, how="all")
    pred = np.full(len(target), np.nan)
    if len(x) < 80 or x.empty:
        return pred
    cols = list(x.columns)
    valid = target[cols].notna().any(axis=1)
    if valid.any():
        median = x.median()
        tree = DecisionTreeRegressor(max_depth=3, min_samples_leaf=40, random_state=20261229)
        tree.fit(x.fillna(median), (train.loc[x.index, "finish_pos"] <= 3).astype(float))
        pred[valid] = tree.predict(target.loc[valid, cols].fillna(median))
    return pred


def predict_day(frame, dimension, day, target):
    eligible = (
        (frame.date < day)
        & (frame.label_from.fillna("9999") < day)
        & (frame.label_until.fillna("9999") >= day)
        & frame.finish_pos.notna()
    )
    train = frame.loc[eligible]
    result = target[KEY].assign(dimension=dimension)
    result["history"] = fit_day(train, target, GROUPS[dimension])
    result["recent"] = (
        np.nan if dimension == "joint" else fit_day(train[train.date >= START], target, GROUPS[dimension])
    )
    return result


def predict(frame, dimension):
    validate(frame)
    chunks = [
        predict_day(frame, dimension, day, target)
        for day, target in frame.loc[frame.date >= START].groupby("date", sort=True)
    ]
    if not chunks:
        raise ValueError("no development targets")
    return pd.concat(chunks, ignore_index=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", type=Path, required=True, nargs="+")
    ap.add_argument("--dimension", choices=GROUPS, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("-f", help=argparse.SUPPRESS)  # IPython kernel connection file
    a = ap.parse_args()
    table = pd.concat([pd.read_csv(p) for p in a.input], ignore_index=True)
    result = predict(table, a.dimension)
    result.to_csv(a.out, index=False)


# STANDALONE_ENTRYPOINT
if __name__ == "__main__":
    main()
