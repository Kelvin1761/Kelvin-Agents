"""Local judge. Supply the sealed local table, package seal, and downloaded result folder."""

import argparse
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(os.environ.get("WC_REPO_ROOT") or Path(__file__).resolve().parents[4])
HERE = ROOT / "docs/experiments/patches/tennis_refreeze_20261229"
sys.path.insert(0, str(HERE))
import numpy as np
import pandas as pd
import build
from build import DAY, DEV, MAN, judge_dependencies, ml_alone
from vs_production import num, paired_stat, print_result, read_rows
import freeze
from colab_followup import digest as sha


def judge(table, seal_path, folder):
    build.require_historical_availability()
    seal = json.loads(seal_path.read_bytes())
    receipt = json.loads((folder / "receipt.json").read_bytes())
    spec = seal["spec"]
    if (
        seal.get("judge_dependencies") != judge_dependencies()
        or sha(table) != seal["table_sha256"]
        or receipt["spec"] != spec
        or receipt["script_sha256"] != seal["script_sha256"]
        or sha(folder / "candidate.json") != receipt["model_sha256"]
        or sha(folder / "predictions.csv") != receipt["pred_sha256"]
        or spec["as_of"] != DAY.isoformat()
        or spec["dev_end"] != DEV.isoformat()
        or spec["old_model"] != MAN["sha256"]
        or spec["rounds"] != MAN["rounds"]
    ):
        raise ValueError("package, model, or result fingerprint mismatch")
    incumbent, why = ml_alone.load()
    if incumbent is None:
        raise ValueError(why)
    candidate = json.loads((folder / "candidate.json").read_bytes())
    ml_alone._check(candidate, MAN)
    rows = read_rows([table])
    preds = read_rows([folder / "predictions.csv"])
    if len(rows) != spec["rows"] or rows.keys() != preds.keys() or not rows:
        raise ValueError("missing or extra paired rows")
    raw = pd.read_csv(table, float_precision="round_trip").assign(z_rating_model=1.0, z_pressure_edge=np.nan, z_pressure_big=np.nan)
    days = np.array(raw.date, dtype="datetime64[D]")
    ns, engine_sha = freeze.engine()
    if engine_sha != MAN["engine_script_sha256"]:
        raise ValueError("freeze engine changed")
    y, Z, diff, cols = ns["alone_inputs"](raw, ns["setup"](ns["prepare"](raw)))
    if (
        cols != candidate["columns"]
        or cols != spec["columns"]
        or candidate["diff"] != dict(zip(cols, map(bool, diff)))
        or candidate["filled"] != spec["filled"]
        or candidate["filled"] != MAN["filled"]
        or candidate["params"] != ns["LGB"]
        or candidate["lightgbm"] != "4.6.0"
        or candidate["train_rows"] != len(rows)
        or candidate["train_date_from"] != raw.date.min()
        or candidate["train_date_to"] != raw.date.max()
        or raw.date.max() > spec["dev_end"]
        or (days > np.datetime64(spec["as_of"]) - np.timedelta64(14, "D")).any()
        or not np.isin(y, [0, 1]).all()
        or set(candidate["tours"]) != set(raw.tour)
        or set(candidate["tiers"]) != set(raw.tier.fillna(""))
    ):
        raise ValueError("unexpected candidate freeze contract")
    annual, daily, old, cohort = {}, {}, {}, {}
    max_gap = 0.0
    for i, mid in enumerate(raw.match_id):
        r, p = rows[mid], preds[mid]
        x = ml_alone.features(r, candidate)
        if (
            not np.array_equal(x, Z[i], equal_nan=True)
            or p["date"] != r["date"]
            or num(p["y"]) != y[i]
            or not math.isfinite(num(p["z_frozen"]))
        ):
            raise ValueError(f"invalid row or feature parity: {mid}")
        gap = abs(ml_alone.score(x, candidate) - num(p["z_frozen"]))
        if not math.isfinite(gap) or gap > freeze.TOL_PY:
            raise ValueError(f"frozen scorer discrepancy: {mid}")
        max_gap = max(max_gap, gap)
        if r["date"] < "2026-01-01":
            if p["z_daily"] or p["z_annual"]:
                raise ValueError("unexpected pre-2026 prediction")
            continue
        z1, z2 = num(p["z_daily"]), num(p["z_annual"])
        if not all(map(math.isfinite, (z1, z2))):
            raise ValueError("incomplete OOS predictions")
        if (
            r["has_v2"] == "1"
            and r["surface"]
            and r["tour"] in incumbent["tours"]
            and r["tier"] in incumbent["tiers"]
        ):
            cohort[mid] = r["date"]
            annual[mid], daily[mid], old[mid] = z2, z1, ml_alone.score(x, incumbent)
    yearly = receipt["years"]
    score = days >= np.datetime64("2026-01-01")
    cutoff = np.datetime64("2026-01-01") - np.timedelta64(14, "D")
    train = days <= cutoff
    if set(yearly) != {"2026"} or not score.any() or not train.any():
        raise ValueError("annual freeze sample missing")
    year = dict(
        jan1="2026-01-01",
        cutoff_inclusive=str(cutoff),
        train_rows=int(train.sum()),
        last_training_day=str(days[train].max()),
        first_score_day=str(days[score].min()),
        last_score_day=str(days[score].max()),
        scoring_rows=int(score.sum()),
        max_days_after_last_training=int((days[score].max() - days[train].max()) / np.timedelta64(1, "D")),
    )
    if year != yearly["2026"]:
        raise ValueError("annual training or scoring window differs")
    dates = sorted(set(cohort.values()))
    if len(dates) < 4:
        raise ValueError("insufficient paired dates")
    edges = np.quantile(np.arange(len(dates)), [0.25, 0.5, 0.75])
    parts = {d: int(np.searchsorted(edges, i, side="right")) for i, d in enumerate(dates)}
    stats = {}
    for label, z in [("daily", daily), ("annual", annual)]:
        for shrink in (False, True):
            k = label + ("_shrink" if shrink else "")
            stats[k] = paired_stat(rows, cohort, z, old, parts, sensitivity=shrink)
            print_result(k, stats[k])
    return dict(
        stats=stats,
        annual=year,
        eligible=len(cohort),
        excluded=int(score.sum()) - len(cohort),
        frozen_max_logit_gap=max_gap,
        verdict=(
            "值得再驗"
            if all(r["hi"] < 0 for r in stats.values())
            else "REJECT"
            if stats["daily"]["lo"] > 0
            else "樣本分唔到"
        ),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("table", "seal", "result"):
        ap.add_argument(key, type=Path)
    a = ap.parse_args()
    result = judge(a.table, a.seal, a.result)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    print("判決：" + result["verdict"])
