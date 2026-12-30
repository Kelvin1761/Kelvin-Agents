"""Prepare an offline Colab job. Never enqueue or register a judge."""

import argparse
import csv
import hashlib
import inspect
import json
import math
import tempfile
from pathlib import Path

import build
from build import DAY, DEV, FIELDS, HERE, MAN, judge_dependencies, write_json
from colab_queue import validate_job
import freeze
from colab_followup import digest as sha


def pack(table, out):
    build.require_historical_availability()
    table, out = Path(table).resolve(), Path(out).resolve()
    meta = json.loads((table.parent / "build.json").read_bytes())
    if meta["sha256"] != sha(table) or meta["dev_end"] != DEV.isoformat():
        raise ValueError("unsealed training table or incompatible dev window")
    out.parent.mkdir(parents=True, exist_ok=True)
    original = freeze.module(freeze.HERE / "prep.py", "original_alone_prep")
    engine = original.script(original.JOBS["a"])
    if hashlib.sha256(engine.encode()).hexdigest() != MAN["engine_script_sha256"] or MAN["rounds"] != 600:
        raise ValueError("original freeze engine/rounds changed")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        work = Path(tmp) / "job"
        work.mkdir()
        hashes, seen = {}, set()
        with table.open(newline="") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames != FIELDS + ["subject_id", "other_id", "has_v2"]:
                raise ValueError("unexpected local columns")
            stream = None
            try:
                for i, r in enumerate(reader):
                    if (
                        r["match_id"] in seen
                        or r["y"] not in ("0", "1")
                        or r["has_v2"] not in ("0", "1")
                        or not r["subject_id"].isdigit()
                        or not r["other_id"].isdigit()
                        or r["subject_id"] == r["other_id"]
                    ):
                        raise ValueError("invalid training row")
                    for field in FIELDS[6:]:
                        if r[field] and not math.isfinite(float(r[field])):
                            raise ValueError(f"non-finite feature {field}")
                    if r["tour"] not in MAN["tours"] or not r["tier"]:
                        raise ValueError("unexpected fixture metadata")
                    seen.add(r["match_id"])
                    if i % 12000 == 0:
                        if stream:
                            stream.close()
                        stream = (work / f"tennis.{i // 12000:02}.csv").open("w", newline="")
                        writer = csv.DictWriter(stream, FIELDS)
                        writer.writeheader()
                    writer.writerow({k: r[k] for k in FIELDS})
            finally:
                if stream:
                    stream.close()
        if not seen or len(seen) != meta["rows"]:
            raise ValueError("incomplete training table")
        for path in sorted(work.glob("tennis.*.csv")):
            if path.stat().st_size > 10_000_000:
                raise ValueError("upload chunk exceeds 10 MB")
            hashes[path.name] = sha(path)
        spec = dict(
            inputs=hashes,
            old_model=MAN["sha256"],
            columns=MAN["columns"],
            filled=MAN["filled"],
            rounds=MAN["rounds"],
            dev_end=DEV.isoformat(),
            as_of=DAY.isoformat(),
            rows=len(seen),
        )
        script = "\n\n".join(
            [
                engine.rsplit("\nif __name__ == '__main__'", 1)[0],
                inspect.getsource(freeze.annual_predictions),
                inspect.getsource(freeze.freeze_payload),
                f"SPEC = {spec!r}",
                (HERE / "remote.py").read_text(),
            ]
        )
        runner = work / "refreeze.py"
        runner.write_text(script)
        outputs = ["candidate.json", "predictions.csv", "receipt.json"]
        job = dict(
            domain="tennis",
            gpu="none",
            script=str(runner),
            input=[str(work / n) for n in hashes],
            output=["/content/" + n for n in outputs],
            pip=["lightgbm==4.6.0"],
            timeout=14000,
            title="網球 A 2026-12 重新凍結",
            holdout_after=DEV.isoformat(),
            holdout_dates=[],
        )
        validate_job(job, job["title"], 0, 0.33, 1)
        job.update(script=str(out / runner.name), input=[str(out / n) for n in hashes])
        write_json(work / "job.json", job)
        write_json(
            work / "seal.json",
            dict(
                spec=spec,
                script_sha256=sha(runner),
                table_sha256=sha(table),
                judge_dependencies=judge_dependencies(),
            ),
        )
        if out.exists():
            if {p.name: sha(p) for p in work.iterdir()} != {
                p.name: sha(p) for p in out.iterdir() if p.is_file()
            }:
                raise ValueError("different package already exists")
        else:
            work.rename(out)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("table", type=Path)
    p.add_argument("out", type=Path)
    args = p.parse_args()
    pack(args.table, args.out)
