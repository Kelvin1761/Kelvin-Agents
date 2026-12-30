"""Local CPU, single-threaded, restartable walk-forward predictions and offline judgement."""

import hashlib
import io
import json


import pandas as pd

from history import HERE, BASE_SHA
from pack import opened_dimensions, panel_digest, upload_rows
from remote import CONTRASTS, KEY, START, predict_day, validate
from ledger_io import atomic_write_text, locked


def dump(path, obj):
    atomic_write_text(path, json.dumps(obj, indent=2, allow_nan=False, default=str) + "\n")


def predict_days(table, dimension, out, limit=None):
    day_files = []
    done = 0
    for day, target in table[table.date >= START].groupby("date", sort=True):
        path = out / dimension / (day + ".json")
        if path.exists():
            entry = json.loads(path.read_text())
            csv = entry["csv"]
            if hashlib.sha256(csv.encode()).hexdigest() != entry["sha256"]:
                raise ValueError("damaged prediction checkpoint " + str(path))
            chunk = pd.read_csv(io.StringIO(csv), float_precision="round_trip")
            if not chunk[KEY].equals(target[KEY].reset_index(drop=True)) or not chunk.dimension.eq(dimension).all():
                raise ValueError("wrong checkpoint roster")
        else:
            if limit is not None and done >= limit:
                return False
            chunk = predict_day(table, dimension, day, target)
            csv = chunk.to_csv(index=False)
            dump(path, dict(csv=csv, sha256=hashlib.sha256(csv.encode()).hexdigest()))
            done += 1
        day_files.append(chunk)
    if not day_files:
        raise ValueError("no dev target dates")
    atomic_write_text(out / (dimension + ".csv"), pd.concat(day_files, ignore_index=True).to_csv(index=False))
    return True


def run_location(folder, receipt):
    panel = folder / "panel.csv.gz"
    digest = panel_digest(panel)
    if receipt.get("panel_sha256") != digest:
        raise ValueError("power receipt belongs to a different panel")
    bsp = folder / "dev-bsp.csv"
    study_files = ["remote.py", "judge.py", "pack.py", "local.py"]
    fingerprint = dict(
        panel=digest,
        bsp=panel_digest(bsp),
        frozen=BASE_SHA,
        common_power={k: v for k, v in receipt.items() if k != "by_dimension"},
        code={name: hashlib.sha256((HERE / name).read_bytes()).hexdigest() for name in study_files},
    )
    signature = hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()
    return folder / "checkpoints" / signature, fingerprint


def progress_report(out, dims):
    contrasts = [(d, c) for d in dims for c in CONTRASTS[d]]
    judgements = out / "judgements"
    return dict(
        checkpoint=out.name,
        family_size=sum(map(len, CONTRASTS.values())),
        daily_checkpoints={d: sum(1 for _ in (out / d).glob("????-??-??.json")) for d in dims},
        completed_forecasts=[d for d in dims if (out / (d + ".csv")).is_file()],
        required_contrasts=len(contrasts),
        completed_contrasts=[f"{d}/{c}" for d, c in contrasts if (judgements / f"{d}-{c}.json").is_file()],
        completed_rulers=sorted(
            str(p.relative_to(judgements).with_suffix(""))
            for d, c in contrasts
            for p in (judgements / f"{d}-{c}").glob("*/*.json")
        ),
    )


def screen_and_run(folder, features, labels, tabicl):
    """One CPU. Start earned work by arm, keeping the full family blinded until complete."""
    from pack import precheck
    from judge import match, align_labels, versions, _to_ruler_races, measured, ruler
    from history import require_frozen

    first_open = None

    def after_dimension(receipt, dim, table):
        nonlocal first_open
        dump(folder / "power-progress.json", receipt)
        if dim not in opened_dimensions(receipt, progress=True):
            return
        location, fingerprint = run_location(folder, receipt)
        with locked(location / "run"):
            dump(location / "inputs.json", fingerprint)
            dump(location / "gates" / (dim + ".json"), receipt["by_dimension"][dim])
            print("walk-forward " + dim, flush=True)
            predict_days(table, dim, location)
            if first_open is None:
                first_open = dim
                phase = location / "judgements" / (dim + "-current") / "engine"
                if not (phase / "rank.json").exists():
                    print("primary ruler " + dim + "/current", flush=True)
                    for name, path in (("features", features), ("labels", labels)):
                        require_frozen(path, name)
                    rows = align_labels(pd.read_csv(features), pd.read_csv(labels))
                    scored = versions(match(rows, pd.read_csv(location / (dim + ".csv"))), dim, "current")
                    a, b = (_to_ruler_races(scored, c) for c in ("left", "right"))
                    measured(phase, "rank", ruler.evaluate, a, b, nnull=200, seed=0, version="v2")

    receipt = precheck(
        folder / "pure.json", folder / "panel.csv.gz", cache=folder / "power-cache", on_dimension=after_dimension
    )
    dump(folder / "power.json", receipt)
    return run_local(folder, receipt, features, labels, tabicl)


def run_local(folder, receipt, features, labels, tabicl):
    from judge import judge

    dims = opened_dimensions(receipt)
    if not dims:
        return judge(receipt)
    out, fingerprint = run_location(folder, receipt)
    bsp = folder / "dev-bsp.csv"
    table = upload_rows(pd.read_csv(folder / "panel.csv.gz"))
    validate(table)
    with locked(out / "run"):
        dump(out / "inputs.json", fingerprint)
        dump(out / "complete-power.json", receipt)
        for dim in dims:
            print(f"walk-forward {dim}", flush=True)
            predict_days(table, dim, out)
        return judge(receipt, features, labels, tabicl, out, checkpoint=out / "judgements", bsp=bsp)
