"""Reproduce the activated A vs P gate from the sealed dev inputs and walk-forward predictions."""
import csv
import json
import math
import signal
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "tennis_mlalone_20261227"))
import vs_production as gate

SCRATCH = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch")
RESULTS = Path.home() / "WongChoiData/WongChoiControl/colab_queue/results"
REFREEZE = SCRATCH / "tennis-refreeze-20261229"
MODEL = SCRATCH / "tennis-live-20261228/out"


def sha(p):
    import hashlib
    return hashlib.sha256(p.read_bytes()).hexdigest()


def audited_mask(rows, cohort, archive):
    """Before-repair dev table retains the original historical v2 availability flag."""
    mask = {}
    with archive.open(newline="") as stream:
        for r in csv.DictReader(stream):
            mid = int(r["match_id"])
            if mid not in cohort:
                continue
            if mid in mask or rows[mid]["date"] != r["date"] or gate.num(rows[mid]["y"]) != gate.num(r["y"]):
                raise ValueError(f"duplicate or conflicting pre-repair mask {mid}")
            if r["has_v2"] not in {"0", "1"}:
                raise ValueError(f"invalid v2 availability {mid}")
            mask[mid] = r["has_v2"] == "1"
    if mask.keys() != cohort.keys():
        raise ValueError(f"missing pre-repair rows: {len(cohort.keys() - mask.keys())}")
    return {mid: gate.num(rows[mid]["z_rating_model"]) for mid in cohort if mask[mid]}


def main(event_stress=None, flagged=(), families=(), first_fit=None):
    man = json.loads(gate.MANIFEST.read_bytes())
    published = man["vs_production"]
    inputs, hashes = gate.verified_inputs(SCRATCH / "dim-confirm-20261226/tennis2")
    walk = MODEL / "walk_forward_pred.csv"
    colab = RESULTS / "tennis-alone-20261227-a/attempt-1/alone.json"
    archive = REFREEZE / "before/table.csv"
    if hashes != published["inputs_sha256"] or sha(walk) != published["walk_forward_sha256"] or sha(colab) != published["colab_result_sha256"]:
        raise ValueError("original activation fingerprints differ")
    if sha(archive) != json.loads(archive.with_name("build.json").read_bytes())["sha256"]:
        raise ValueError("pre-repair mask fingerprint differs")
    rows = gate.read_rows(inputs)
    if any(not "2021-07-01" <= r["date"] <= "2025-12-31" for r in rows.values()):
        raise ValueError("unexpected date in original training table")
    cohort = gate.scoring_rows(rows)
    logits, gap, parts = gate.verified_walk_forward(rows, cohort, walk, json.loads(colab.read_bytes()))
    production = audited_mask(rows, cohort, archive)
    report = {}
    for key, shrink in [("raw", False), ("shrink_12pct", True)]:
        stat = gate.paired_stat(rows, cohort, logits, production, parts, sensitivity=shrink)
        expected = published["shrink_12pct"] if shrink else published
        for k in ("rows", "days", "a_loss", "p_loss", "delta", "lo", "hi"):
            if not math.isclose(stat[k], expected[k], abs_tol=1e-12, rel_tol=0):
                raise ValueError(f"original {key} {k} mismatch: {stat[k]} vs {expected[k]}")
        report[key] = stat
    result = dict(table_sha256=hashes, prediction_sha256=sha(walk), colab_sha256=sha(colab),
                  pre_repair_table_sha256=sha(archive), max_daily_sum_gap=gap,
                  train_rows=len(rows), scoring_rows=len(cohort), from_date=min(r["date"] for r in rows.values()),
                  to_date=max(r["date"] for r in rows.values()), paired=report)
    if event_stress is not None:
        masks = {"exclude_historical_event_families": {i for i in production if i not in event_stress}}
        masks["exclude_direct_refreeze_matches"] = production.keys() - set(flagged)
        masks["exclude_all_refreeze_event_matches"] = production.keys() - set(families)
        if first_fit:
            masks["before_refreeze_training_exposure"] = {i for i in production if rows[i]["date"] < first_fit}
            result["first_refreeze_training_exposure"] = first_fit
        first = min((rows[i]["date"] for i in event_stress), default=None)
        if first:
            from datetime import date, timedelta
            boundary = (date.fromisoformat(first) + timedelta(days=14)).isoformat()
            masks["before_first_hypothetical_training_exposure"] = {i for i in production if rows[i]["date"] < boundary}
            result["hypothetical_first_training_eligibility"] = boundary
        result["historical_event_stress"] = {}
        for label, keep in masks.items():
            p = {i: z for i, z in production.items() if i in keep}
            sample_parts = {parts[cohort[i]] for i in keep}
            summary = dict(rows=len(p), parts_present=sorted(sample_parts))
            if len(sample_parts) == 4:
                for shrink in (False, True):
                    summary["shrink_12pct" if shrink else "raw"] = gate.paired_stat(
                        rows, cohort, logits, p, parts, sensitivity=shrink)
            result["historical_event_stress"][label] = summary
    return result


if __name__ == "__main__":
    signal.alarm(570)
    print(json.dumps(main(), indent=2))
