"""Create and validate the offline job, prediction roster seal and stand-alone judge."""

import argparse
import ast
import csv
import hashlib
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd
from design import META, roster, validate_meta
from power import HERE, ROOT, MANIFEST, assess, tier_mapping, verified_inputs
from vs_production import scoring_rows, day_parts
from freeze import module

sys.path.append(str(ROOT / ".agents/scripts"))
from colab_followup import digest
from colab_job import scan_sensitive_file
from colab_queue import validate_job, domain_dev_end

SCRATCH = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch")
DEFAULT_SOURCE = SCRATCH / "dim-confirm-20261226/tennis2"
DEFAULT_OUT = SCRATCH / "tennis-tier-20270102"
ORIGINAL = SCRATCH / "tennis-alone-20261227/jobs/a.py"
REFERENCE = (
    Path.home()
    / "WongChoiData/WongChoiControl/colab_queue/results/tennis-alone-20261227-a/attempt-1/alone.json"
)
TITLE = "網球 A 分巡迴賽／級別訓練"
SHARED = ROOT / ".agents/skills/shared_wong_choi"


def definitions(source, wanted):
    """Extract named top-level definitions verbatim, using the final binding as Python does."""
    found = {}
    lines = source.splitlines()
    for node in ast.parse(source).body:
        names = []
        if isinstance(node, ast.FunctionDef):
            names = [node.name]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        for name in names:
            if name in wanted:
                found[name] = "\n".join(lines[node.lineno - 1 : node.end_lineno])
    return "\n\n".join(found[n] for n in wanted)


def canonical_engine():
    prep = module(HERE.parent / "tennis_mlalone_20261227/prep.py", "original_alone_prep")
    return prep.script(prep.JOBS["a"])


def programs(spec, original):
    common = [
        "import numpy as np\nimport pandas as pd\nfrom scipy.special import expit, ndtr\nfrom scipy.optimize import minimize",
        (HERE / "design.py").read_text(),
        definitions(original, ["losses", "summary"]),
        definitions((HERE / "judge.py").read_text(), ["slope", "analyse"]),
    ]
    engine = definitions(
        original,
        [
            "DIMS",
            "LGB",
            "PARTS",
            "SERVE",
            "CONTEXT",
            "prepare",
            "daily_folds",
            "setup",
            "alone_inputs",
            "mirror",
            "booster",
            "odd",
        ],
    )
    remote = "\n\n".join([*common, engine, "SPEC = " + repr(spec), (HERE / "remote.py").read_text()])
    judge = "\n\n".join(
        [
            "import argparse, json\nfrom pathlib import Path",
            *common,
            definitions((SHARED / "holm.py").read_text(), ["holm"]),
            definitions((HERE / "judge.py").read_text(), ["verify", "decide", "main"]),
            "if __name__ == '__main__':\n    main()\n",
        ]
    )
    return remote, judge


def project(source, dest, fields):
    """Select original text cells. Never round or recompute any input value."""
    with source.open(newline="") as f, dest.open("w", newline="") as out:
        reader = csv.DictReader(f)
        if not set(fields) <= set(reader.fieldnames) or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("missing or duplicate source column")
        writer = csv.DictWriter(out, fields)
        writer.writeheader()
        writer.writerows({c: r[c] for c in fields} for r in reader)
    if dest.stat().st_size > 10_000_000:
        raise ValueError("shard exceeds 10 MB")


def write_doc(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n")


def pack(out, source=DEFAULT_SOURCE, original=ORIGINAL, reference=REFERENCE):
    if not SCRATCH.parents[1].is_mount():
        raise ValueError("external volume offline")
    out = Path(out).resolve()
    man = json.loads(MANIFEST.read_bytes())
    inputs, hashes = verified_inputs(source)
    engine = canonical_engine()
    engine_sha = hashlib.sha256(engine.encode()).hexdigest()
    if (
        hashes != man["inputs_sha256"]
        or engine_sha != man["engine_script_sha256"]
        or digest(reference) != man["colab_result_sha256"]
        or man["rounds"] != 600
    ):
        raise ValueError("original A seal differs")
    power = assess(source)
    if power["ideal"] < 0.5:
        raise ValueError("ideal-signal power below 50%")
    history = json.loads(reference.read_bytes())
    cutoff = min("2026-11-30", domain_dev_end("tennis").isoformat())
    fields = [*META, "surface", *(c for c in man["columns"] if c.startswith("z_"))]
    mapping = tier_mapping()
    out.mkdir(parents=True, exist_ok=True)
    dest = out / "package"
    with TemporaryDirectory(dir=out) as td:
        stage = Path(td) / "package"
        stage.mkdir()
        csvs = []
        for f in inputs:
            path = stage / f.name
            project(f, path, fields)
            csvs.append(path)
        # Bind outcomes and source identity locally without sending any reference prediction.
        frame = pd.concat([pd.read_csv(p, usecols=META) for p in csvs], ignore_index=True)
        validate_meta(frame, mapping, cutoff)
        scored = scoring_rows(frame.set_index("match_id")[["date", "y"]].to_dict("index"))
        parts = day_parts(scored, history)
        take = frame.match_id.isin(scored)
        dates = sorted(frame.loc[take, "date"].unique())
        if (
            len(frame) != man["train_rows"]
            or len(dates) != len(parts)
            or history["rounds"]["A"] != man["rounds"]
        ):
            raise ValueError("A cohort differs")
        spec = dict(
            fields=fields,
            columns=man["columns"],
            rounds=man["rounds"],
            mapping=mapping,
            roster=roster(frame.loc[take]),
            cutoff=cutoff,
            inputs={p.name: digest(p) for p in csvs},
        )
        remote, judge = programs(spec, engine)
        if programs(spec, original.read_text()) != (remote, judge):
            raise ValueError("archived and canonical A training functions disagree")
        (stage / "train.py").write_text(remote)
        (stage / "judge.py").write_text(judge)
        scan_sensitive_file(stage / "train.py")
        job = dict(
            domain="tennis",
            title=TITLE,
            gpu="none",
            pip=["lightgbm==4.6.0"],
            timeout=14000,
            script=str(stage / "train.py"),
            input=list(map(str, csvs)),
            output=["/content/predictions.csv", "/content/metrics.json"],
            holdout_after=cutoff,
            holdout_dates=[],
        )
        _, reserved = validate_job(job, TITLE, 0, 0.33, 1)
        job.update(script=str(dest / "train.py"), input=[str(dest / p.name) for p in csvs])
        write_doc(stage / "job.json", job)
        write_doc(
            stage / "judge-seal.json",
            dict(
                roster=spec["roster"],
                cutoff=cutoff,
                mapping=mapping,
                daily_A=dict(zip(dates, history["sums"]["A"])),
            ),
        )
        write_doc(
            stage / "manifest.json",
            dict(
                experiment="EXP-20270102-04",
                source_sha256=hashes,
                baseline_engine_sha256=engine_sha,
                baseline_reference_sha256=digest(reference),
                power=power,
                estimated_hours=[2, 3.5],
                reserve_cu=reserved,
                files={
                    p.name: dict(path=str(dest / p.name), sha256=digest(p), bytes=p.stat().st_size)
                    for p in stage.iterdir()
                },
            ),
        )
        if dest.exists():
            if {p.name: digest(p) for p in stage.iterdir()} != {p.name: digest(p) for p in dest.iterdir()}:
                raise ValueError("different package already exists")
        else:
            stage.rename(dest)
    return dest


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--out", type=Path, default=DEFAULT_OUT)
    opts = cli.parse_args()
    print(pack(opts.out))
