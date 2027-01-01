# ruff: noqa: F821
"""Single-file runner tail. build.py prepends the original A engine functions and sealed input spec."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import lightgbm as lgb
import numpy as np
import pandas as pd


def atomic_write(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    tmp.replace(path)


def joint_inputs(z, names):
    scaled = z.copy()
    factor = 1 + z[:, names.index("x_hv")]
    for feature in DIMS["serve"][1]:
        scaled[:, names.index(feature)] *= factor
    return scaled


def training_weights(pool):
    weight = np.ones(len(pool))
    known = pool != "UNKNOWN"
    for label in np.unique(pool[known]):
        take = pool == label
        weight[take] = np.sqrt(known.sum() / take.sum())
    if known.any():
        weight[known] /= weight[known].mean()
    return weight


def predict_fold(y, z, scaled, diff, tours, pool, train, test, rounds):
    def predict(x, tr, te):
        return odd(booster(y, x, diff, tr, rounds), x[te], diff)

    pred = {"A": predict(z, train, test)}
    fallback = {}
    for arm, labels in [("tour_split", tours), ("tier_split", pool)]:
        values = pred["A"].copy()
        used_base = np.ones(len(values), dtype=bool)
        for group in np.unique(labels[test]):
            tr, te = train & (labels == group), test & (labels == group)
            if group != "UNKNOWN" and tr.any():
                take = labels[test] == group
                values[take] = predict(z, tr, te)
                used_base[take] = False
        pred[arm] = values
        fallback[arm] = int(used_base.sum())

    weight = training_weights(pool[train])
    x = scaled[train]
    dataset = lgb.Dataset(
        np.vstack([x, mirror(x, diff)]), np.r_[y[train], 1 - y[train]], weight=np.tile(weight, 2)
    )
    pred["joint"] = odd(lgb.train(LGB, dataset, rounds), scaled[test], diff)
    return pred, fallback


def encode(obj):
    return json.dumps(obj, allow_nan=False, separators=(",", ":")).encode()


def fold_cache(path, expected, frame, compute):
    if path.exists():
        saved = json.loads(path.read_bytes())
        body = saved["body"]
        if (
            saved["sha256"] != hashlib.sha256(encode(body)).hexdigest()
            or body["fold"] != expected
            or body["ids"] != frame.match_id.tolist()
        ):
            raise ValueError("checkpoint does not match this fold")
    else:
        pred, fallback = compute()
        body = dict(
            fold=expected,
            ids=frame.match_id.tolist(),
            fallback=fallback,
            predictions={a: pred[a].tolist() for a in ARMS},
        )
        atomic_write(path, encode(dict(body=body, sha256=hashlib.sha256(encode(body)).hexdigest())))
    values = pd.DataFrame(body["predictions"])
    if list(values) != list(ARMS) or len(values) != len(frame) or not np.isfinite(values.to_numpy()).all():
        raise ValueError("invalid fold prediction")
    return pd.concat([frame.reset_index(drop=True), values], axis=1), body["fallback"]


def run(folder, out, spec, runner_sha):
    if lgb.__version__ != "4.6.0":
        raise ValueError("LightGBM version changed")
    frames = []
    for name, expected in spec["inputs"].items():
        path = folder / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError("changed input shard: " + name)
        shard = pd.read_csv(path)
        if list(shard) != spec["fields"]:
            raise ValueError("input columns changed")
        frames.append(shard)
    raw = pd.concat(frames, ignore_index=True)
    validate_meta(raw, spec["mapping"], spec["cutoff"])
    # setup needs the unused components; none enters alone_inputs.
    raw = raw.assign(z_rating_model=1.0, z_pressure_edge=np.nan, z_pressure_big=np.nan)
    base = setup(prepare(raw))
    y, z, diff, names = alone_inputs(raw, base)
    if names != spec["columns"] or np.isinf(z).any():
        raise ValueError("A feature contract differs")
    scaled = joint_inputs(z, names)
    tours = raw.tour.to_numpy()
    pool = raw.tier.map(spec["mapping"]).to_numpy()
    out.mkdir(parents=True, exist_ok=True)
    folder_id = hashlib.sha256(encode([runner_sha, spec])).hexdigest()
    cache = out / "checkpoints" / folder_id
    cache.mkdir(exist_ok=True, parents=True)
    scored, fallbacks = [], {}
    for train, test in base["folds"]:
        frame = raw.loc[test, META]
        day = frame.date.iloc[0]
        if (
            not train.any()
            or frame.date.nunique() != 1
            or (pd.Timestamp(day) - pd.Timestamp(raw.loc[train, "date"].max())).days < 14
        ):
            raise ValueError("invalid training window")
        identity = [folder_id, day, int(train.sum()), raw.loc[train, "date"].max()]
        pred, counts = fold_cache(
            cache / (day + ".json"),
            identity,
            frame,
            lambda: predict_fold(y, z, scaled, diff, tours, pool, train, test, spec["rounds"]),
        )
        scored.append(pred)
        fallbacks[day] = counts
        print(day, len(frame), counts, flush=True)
    pred = pd.concat(scored, ignore_index=True)
    if roster(pred) != spec["roster"]:
        raise ValueError("incomplete scoring population")
    metrics = dict(groups=analyse(pred, spec["mapping"]), fallback=fallbacks)
    atomic_write(out / "predictions.csv", pred.to_csv(index=False, float_format="%.17g").encode())
    atomic_write(out / "metrics.json", encode(metrics))


if __name__ == "__main__":
    runner = Path(__file__).resolve()
    run(runner.parent, runner.parent, SPEC, hashlib.sha256(runner.read_bytes()).hexdigest())
