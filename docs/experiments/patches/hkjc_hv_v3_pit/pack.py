"""Make an offline job from the already materialised, uploadable HKJC dev corpus."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

import pandas as pd
import replay

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
replay.paths(REPO)
import colab_queue
import colab_replay


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stage_job(source, pit, trial_table, out):
    if digest(pit) != replay.PIT_SHA:
        raise ValueError("corrected dev PIT digest mismatch")
    out.mkdir(parents=True, exist_ok=True)
    priors = out / "priors.csv"
    pd.read_csv(pit, usecols=replay.PIT_COLUMNS)[replay.PIT_COLUMNS].to_csv(priors, index=False)
    if digest(priors) != replay.PRIORS_SHA:
        raise ValueError("transported PIT differs from smoke-tested rows")
    trials = out / "trials.json"
    shutil.copyfile(trial_table, trials)
    if digest(trials) != replay.TRIALS_SHA:
        raise ValueError("trial table digest mismatch")
    # Reuse precisely the horse-profile parts from the verified dev transport.
    config = json.loads((source / "hkclean-formal-2021/wc_replay_job.json").read_text())
    parts = config["files"]["horses"]["parts"]
    if parts != sorted(replay.HORSE_PARTS):
        raise ValueError("unexpected horse parts in source manifest")
    horse_paths = [source / "inputs/horses" / part for part in parts]
    for path in horse_paths:
        if digest(path) != replay.HORSE_PARTS[path.name]:
            raise ValueError(f"horse archive mismatch: {path}")
    script = out / "replay.py"
    shutil.copyfile(HERE / script.name, script)
    colab_replay.colab_job.scan_sensitive_file(script, name=script.name)
    job = dict(
        script=str(script),
        input=[str(priors), str(trials), *map(str, horse_paths)],
        input_dir=[str(source / "upload/corpus")],
        repo_bundle=list(colab_replay.HKJC_REPO_BUNDLE),
        repo_commit=replay.ENGINE_COMMIT,
        holdout_after=replay.END,
        hkjc_static_metadata=True,
        output=["/content/hv-paired.jsonl"],
        gpu="none",
        timeout=14400,
    )
    colab_queue.validate_job(job, "HKJC I499 paired PIT dev replay", 1, 0.4, 1)
    return job


def make(source, pit, trial_table, out):
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "job"
        job = stage_job(source, pit, trial_table, stage)
        job["script"] = str(out / "replay.py")
        job["input"][:2] = [str(out / "priors.csv"), str(out / "trials.json")]
        (stage / "job.json").write_text(json.dumps(job, indent=2) + "\n")
        if out.exists():
            if any(not (out / f.name).is_file() or digest(f) != digest(out / f.name) for f in stage.iterdir()):
                raise FileExistsError(f"different job already at {out}")
        else:
            stage.rename(out)
    print(out / "job.json")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "pit", "trials", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    make(args.source.resolve(), args.pit.resolve(), args.trials.resolve(), args.out.resolve())
