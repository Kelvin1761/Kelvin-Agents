"""Reuse the canonical 5-seed HKJC power ruler on either the clean engine or verified clean F2."""
import argparse
import json
from pathlib import Path
import tempfile

from hkdim_panel import panel, races, study
from baseline_pack import PACK, MANIFEST
from rebuild import digest
from dimension_judge import score
import power_precheck


def power_result(result, coverage):
    runs = result["runs"]
    if len(runs) != 5 or any(r["verdict"] not in ("REJECT", "PASS") for r in runs):
        raise ValueError(f"incomplete v5.2 power simulation: {runs}")
    passes = sum(r["verdict"] == "PASS" for r in runs)
    return dict(result, coverage=coverage, gap_pp=2, pass_rate=passes/5, qualifies=passes >= 3)


def clean_probabilities(folders):
    from pack_f2 import predictions

    if len(folders) != 3:
        raise ValueError("expected three clean F2 result folders")
    for folder in folders:
        for name in ("summary.json", "pred.csv"):
            if not (folder / name).is_file():
                raise FileNotFoundError(f"missing clean F2 result: {folder / name}")
    if digest(PACK / "manifest.json") != MANIFEST:
        raise ValueError("changed clean fold manifest")
    spec, joined = predictions(PACK, folders, synthetic=False)
    if spec["context_sha256"] != study.context_digest(study.source("clean")):
        raise ValueError("F2 did not use this clean context")
    return joined.loc[joined.part.eq("test"), [*study.KEY, "p"]]


def run(mode, folders, scratch):
    if (mode == "mixed") != bool(folders):
        raise ValueError("mixed power requires the three verified clean F2 results")
    predictions = clean_probabilities(folders) if mode == "mixed" else None
    frame = panel()
    field = "blend_raw"
    if mode == "mixed":
        frame = score(frame, predictions)
        field = "score"
    out = {}
    with tempfile.TemporaryDirectory(dir=scratch) as tmp:
        base = Path(tmp) / "source.jsonl"
        with base.open("w") as stream:
            for race in races(frame, field):
                print(json.dumps(race, allow_nan=False), file=stream)
        for name, cov in [("broad", .5), ("debut", float(frame.debut.mean()))]:
            result = power_precheck.run_hkjc(base, .02, cov, 5, 50, "dev")
            out[name] = power_result(result, cov)
        return dict(baseline=mode, source_sha256=digest(base), rows=len(frame),
                    races=frame.race.nunique(), strata=out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("engine", "mixed"))
    p.add_argument("--results", type=Path, nargs=3)
    p.add_argument("--scratch", type=Path, required=True)
    args = p.parse_args()
    print(json.dumps(run(args.mode, args.results, args.scratch), indent=2, allow_nan=False))
