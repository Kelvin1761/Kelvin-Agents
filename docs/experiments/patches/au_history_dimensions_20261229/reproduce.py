"""Registered local experiment. Run all stages from scratch or resume a named stage."""

import argparse
import os
import ctypes
from pathlib import Path
import resource
import signal
import subprocess
import sys
import time


def low_priority():
    for key in (
        "VECLIB_MAXIMUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OMP_NUM_THREADS",
        "NUMEXPR_NUM_THREADS",
        "BLIS_NUM_THREADS",
    ):
        os.environ[key] = "1"
    if sys.platform == "darwin":
        if ctypes.CDLL(None).pthread_set_qos_class_self_np(0x09, 0):
            raise RuntimeError("could not set background CPU priority")
    else:
        os.nice(10)


if __name__ == "__main__":
    low_priority()

from local import dump, screen_and_run
from history import ROOT, load_sources, report
from pack import panel_digest, policy_report, precheck


STAGES = ("baseline", "bsp", "history", "seals", "cards", "inventory", "audit", "benchmark", "run", "report")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", nargs="?", default="all", choices=("all", "progress", "power", *STAGES))
    p.add_argument("--out", type=Path, default=ROOT / "scratch/20261229/au-history-dimensions/final")
    p.add_argument("--seconds", type=int, default=4800)
    a = p.parse_args()
    out = a.out.resolve()
    if ROOT not in out.parents or not a.seconds > 0:
        p.error("use a workspace output directory and a positive time limit")
    out.mkdir(parents=True, exist_ok=True)

    def expired(*_):
        raise TimeoutError("Time budget reached. Resume the same stage and output directory.")

    signal.signal(signal.SIGALRM, expired)
    signal.alarm(a.seconds)
    import json
    import pandas as pd

    archive = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch")
    root = Path((ROOT / ".wongchoi_au_data_root").read_text().strip())
    features = archive / "au-mix-rejudge-20261224/full/features.csv.gz"
    labels = archive / "au-tabicl-20261222/full_v2/labels.csv.gz"
    tabicl = Path.home() / "WongChoiData/WongChoiControl/colab_queue/results/au-mix-rejudge-20261224/attempt-1/pred.csv"
    panel = out / "panel.csv.gz"
    if a.stage == "all":
        start = time.monotonic()
        for stage in STAGES:
            remaining = int(a.seconds - (time.monotonic() - start))
            print("stage", stage, flush=True)
            subprocess.run(
                [sys.executable, __file__, stage, "--out", str(out), "--seconds", str(remaining)], check=True
            )
    elif a.stage == "baseline":
        from baselines import baselines

        baselines(features, labels, tabicl, archive / "racing-blend-refit-20261228/au-power/base.json", out)
    elif a.stage == "bsp":
        from baselines import bsp_prices
        from history import require_frozen

        require_frozen(features, "features")
        prices = bsp_prices(pd.read_csv(features, usecols=["date", "race_id", "horse_no", "horse"]), out)
        prices.to_csv(out / "dev-bsp.csv", index=False)
    elif a.stage == "history":
        from panel import build

        start = time.monotonic()
        census = load_sources(root)
        report(census, out)
        build(census, features, labels, out)
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        names = (
            "history.csv.gz",
            "panel.csv.gz",
            "quality_inputs.csv.gz",
            "monthly.csv",
            "monthly_features.csv",
            "panel_audit.json",
        )
        dump(
            out / "local_resources.json",
            dict(
                elapsed_seconds=round(time.monotonic() - start, 2),
                peak_rss_bytes=rss if sys.platform == "darwin" else rss * 1024,
                decompressed_sha256={k: panel_digest(out / k) for k in names},
            ),
        )
    elif a.stage == "seals":
        from sealed import collect

        collect(root, features, out)
    elif a.stage == "cards":
        from sealed import collect, predev_cards

        collect(root, None, out)
        predev_cards(root, out)
    elif a.stage == "inventory":
        from history import later_inventory

        later_inventory(root, out)
    elif a.stage == "audit":
        from parity import audit
        from cohorts import census_by_dimension
        from au_racing_engine.dimensions import MATRIX_FORMULAS, MATRIX_WEIGHTS

        audit(features, out)
        dump(out / "cohorts.json", census_by_dimension(out))
        dump(out / "upload-scope.json", policy_report(pd.read_csv(panel)))
        dump(
            out / "registry.json",
            {
                k: dict(components=dict(v), ability_coefficient=MATRIX_WEIGHTS.get(k))
                for k, v in MATRIX_FORMULAS.items()
            },
        )
    elif a.stage == "benchmark":
        from bench import benchmark

        dump(out / "cpu-synthetic.json", benchmark())
    elif a.stage == "power":
        dump(out / "power.json", precheck(out / "pure.json", panel, cache=out / "power-cache"))
    elif a.stage == "report":
        from overview import write_report

        write_report(out)
    elif a.stage == "progress":
        from local import run_location, progress_report
        from pack import opened_dimensions

        done = (out / "power.json").is_file()
        receipt = json.loads((out / ("power.json" if done else "power-progress.json")).read_text())
        dims = opened_dimensions(receipt, progress=not done)
        if dims:
            location, _ = run_location(out, receipt)
            summary = progress_report(location, dims)
        else:
            summary = dict(required_contrasts=0, daily_checkpoints={})
        summary["completed_power_dimensions"] = list(receipt.get("by_dimension", {}))
        summary["power_complete"] = done
        dump(out / "progress.json", summary)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        decision = screen_and_run(out, features, labels, tabicl)
        dump(out / "decision.json", decision)
        print(
            "判決：",
            "值得再驗"
            if any(v["research_screen_met"] for v in decision.get("results", {}).values())
            else "未有通過研究門檻嘅臂",
            flush=True,
        )


if __name__ == "__main__":
    main()
