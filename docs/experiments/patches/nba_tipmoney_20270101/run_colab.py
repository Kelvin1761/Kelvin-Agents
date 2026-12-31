"""Price-free inference. pack.py embeds the EXP-01 functions and attaches verified shard hashes."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import types

import numpy as np
import pandas as pd

SPEC = None
MODEL_SOURCE = None


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inference_matrix(test, apply_columns, training_columns):
    xp = test[apply_columns].astype("float32").copy()
    xp.columns = training_columns
    return xp


def run(root, out):
    if SPEC is None or MODEL_SOURCE is None:
        raise ValueError("run the sealed script from pack.py")
    import xgboost as xgb
    from scipy.optimize import minimize
    from scipy.stats import nbinom

    smoke = SPEC["smoke"]
    if not smoke:
        gpu = subprocess.check_output(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"], text=True)
        if xgb.__version__ != "3.4.1" or "T4" not in gpu:
            raise ValueError("formal job requires T4 and XGBoost 3.4.1")
    if {p.name for p in root.glob("nba*.csv*")} != set(SPEC["files"]):
        raise ValueError("missing or unexpected shards")
    hist, panel = [], []
    for name, h in sorted(SPEC["files"].items()):
        path = root / name
        if digest(path) != h:
            raise ValueError(f"input hash mismatch: {name}")
        inference = name.startswith("nba27.")
        f = pd.read_csv(path)
        if list(f) != SPEC["eval_header" if inference else "hist_header"]:
            raise ValueError(f"schema mismatch: {name}")
        (panel if inference else hist).append(f)
    order = ["date", "game_id", "player_id"]
    train = pd.concat(hist, ignore_index=True).sort_values(order).reset_index(drop=True)
    test = pd.concat(panel, ignore_index=True).sort_values(order).reset_index(drop=True)
    del hist, panel
    if (
        len(train) != SPEC["n_train"]
        or len(test) != SPEC["n_test"]
        or any(f.duplicated(["game_id", "player_id"]).any() or f.isna().any().any() for f in (train, test))
    ):
        raise ValueError("incomplete or duplicate player-game panel")
    day = pd.to_datetime(train.date)
    season = (day.dt.year + (day.dt.month >= 9)).mask(train.date.between("2020-07-01", "2020-10-31"), 2020)
    if sorted(season.unique()) != SPEC["years"] or train.date.max() >= test.date.min():
        raise ValueError("training or evaluation season mismatch")
    tr, va = np.flatnonzero(season <= 2025), np.flatnonzero(season == 2026)
    model = types.ModuleType("frozen_model")
    model.__dict__.update(
        np=np, xgb=xgb, nbinom=nbinom, minimize=minimize, SMOKE=smoke, DEV="cpu" if smoke else "cuda"
    )
    exec(MODEL_SOURCE, model.__dict__)
    model.t = train
    model.y = train.y.str.split("|", expand=True).astype(int)
    model.y.columns = ["MIN", *model.STATS]
    if smoke:
        model.BASE["nthread"] = 1
    output = dict(
        date=test.date.to_numpy(str), game_id=test.game_id.to_numpy(), player_id=test.player_id.to_numpy()
    )
    checks = {}
    for arm in ("A5", "AS", "L10"):
        cols = SPEC["columns"][arm]
        pred_cols = SPEC["apply_columns"][arm]
        # A5 trains on binary box absences. At inference, feed official, weighted
        # absences in exactly the same order and under the fitted column names.
        xp = inference_matrix(test, pred_cols, cols)
        tp = test
        if smoke:
            probe = xp.copy()
            if arm == "AS":
                probe.loc[:, cols[-5:]] = [-1, -2, -2, -1, -1]
            else:
                probe.loc[:, cols[-25:]] = 0
            xp = pd.concat([xp, probe], ignore_index=True)
            tp = pd.concat([test, test], ignore_index=True)
        distributions, _ = model.one_arm(train[cols].astype("float32").copy(), xp, tr, va, None, tp)
        for stat in model.STATS:
            p = distributions[stat][0]
            if not np.isfinite(p).all() or p.min() < 0 or not np.allclose(p.sum(1), 1, atol=1e-6):
                raise ValueError("invalid PMF")
            if smoke:
                changes = int((np.abs(p[: len(test)] - p[len(test) :]).max(axis=1) > 1e-7).sum())
                checks[f"{arm}/{stat}"] = changes
                p = p[: len(test)]
            output[f"{arm}_{stat}"] = p.astype("float32")
        if smoke and not any(checks[f"{arm}/{stat}"] for stat in model.STATS):
            raise ValueError(f"{arm}: smoke signal perturbation had no effect")
        print(arm, len(test), "player-games", flush=True)
    out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out) as temp:
        pred = Path(temp) / "pred.npz"
        np.savez_compressed(pred, **output)
        summary = dict(
            exp="EXP-20270101-02",
            smoke=smoke,
            files=SPEC["files"],
            rows=len(test),
            runner_sha=digest(Path(__file__)),
            model=hashlib.sha256(MODEL_SOURCE.encode()).hexdigest(),
            xgboost=xgb.__version__,
            sha256=digest(pred),
            smoke_signal_changes=checks,
        )
        log = Path(temp) / "summary.json"
        log.write_text(json.dumps(summary, sort_keys=True))
        pred.replace(out / pred.name)
        log.replace(out / log.name)


if __name__ == "__main__":
    run(Path(os.environ.get("NBA_ROOT", "/content")), Path(os.environ.get("NBA_OUT", "/content")))
