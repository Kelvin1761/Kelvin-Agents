"""Build immutable, standalone runner and validate every CSV with the real NBA upload guard; never enqueue."""

import argparse
import ast
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_tipoff_20270101 import build as B, power
from nba_tipoff_20270101.judge import record_digest
from nba_absence_share_20261231 import judge_sealed_ref as ref
from nba_opp_adv_20261231 import pack as old

sys.path.insert(0, str(B.REPO / ".agents/scripts"))
import colab_queue

YEARS = tuple(range(2017, 2027))
TESTS = tuple(ref.EXPECT)
STATS = ("MIN", *ref.STATS)


def core():
    path = HERE.parent / "nba_opp_adv_20261231/train.py"
    source = path.read_text()
    wanted = {"fit", "nb_pmf", "calibrate", "apply", "mixture", "one_arm"}
    defs = [node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name in wanted]
    constants = [
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in ("BASE", "EDGES", "YMAX")
    ]
    if len(defs) != len(wanted) or len(constants) != 3:
        raise ValueError("upstream model layout changed")
    return f"STATS = {ref.STATS!r}\n" + "\n\n".join(ast.get_source_segment(source, n) for n in constants + defs)


def check_power(path):
    if path is None:
        raise ValueError("formal pack requires the design power precheck")
    result = json.loads(path.read_text())
    if (
        result["exp"] != "EXP-20270101-01"
        or result["previous"] != power.PREVIOUS
        or result["family"] != 3
        or result["effect"] != power.EFFECT
        or result["dev_rows"] != 4 * sum(ref.EXPECT.values())
        or result["power"] != power.sensitivity(result["se_proxy"])
        or result["power"] < 0.5
    ):
        raise ValueError("power precheck incomplete or below 50%")


def pack(table_dir, out, smoke=False, power_file=None):
    if out.exists():
        raise FileExistsError(f"output already exists: {out}")
    if not smoke:
        check_power(power_file)
    years = (2025, 2026) if smoke else YEARS
    tests = [2026] if smoke else list(TESTS)
    header, body, per, digests = None, [], {}, {}
    for y in years:
        audit = json.loads((table_dir / f"audit.{y}.json").read_text())
        with (table_dir / f"tip.{y}.csv.gz").open("rb") as stream:
            if audit.get("availability_rule") != B.AVAILABILITY_RULE:
                raise ValueError("stale availability audit: rebuild this season")
            if audit["year"] != y or hashlib.sha256(stream.read()).hexdigest() != audit["table_sha256"]:
                raise ValueError("season build and audit disagree")
            stream.seek(0)
            f = pd.read_csv(stream, compression="gzip")
        base = list(f.columns[:106])
        B.validate_base(f[base], y)
        if list(f) != [*base, *B.L, *B.A, *B.S, B.REPORT, "stat", "y"]:
            raise ValueError("unexpected feature columns")
        if f.isna().any().any() or not np.isfinite(f.iloc[:, 4:-2].to_numpy(float)).all():
            raise ValueError("invalid feature value")
        if not f.stat.eq("|".join(STATS)).all() or not f.y.str.fullmatch(r"[1-9]\d*(?:\|\d+){4}").all():
            raise ValueError("invalid label")
        if not f[B.REPORT].isin([0, 1]).all() or not f[B.S[0]].isin([-1, 0, 1]).all():
            raise ValueError("invalid availability")
        per[y] = len(f)
        if y in ref.EXPECT and len(f) != ref.EXPECT[y]:
            raise ValueError(f"{y}: missing frozen EXP-47 rows")
        if y in tests:
            digests[y] = record_digest(
                (
                    int(r.game_id),
                    int(r.player_id),
                    r.date,
                    r.y,
                    int(r.z_minutes_sbknown == 1 and r.z_minutes_start1 == 0),
                    int(r.z_minutes_sbknown == 0 and r.z_minutes_start1 == 1),
                    int(getattr(r, B.A[0]) > 0),
                )
                for r in f.itertuples()
            )
        string = old.fmt(f.drop(columns=B.REPORT)).to_csv(index=False)
        head, rows = string.split("\n", 1)
        if header is not None and header != head:
            raise ValueError("shard schemas differ")
        header = head
        body.extend(rows.splitlines())
    parts = old.chunk(header, body, old.CAP)
    if len(parts) > old.MAX_FILES:
        raise ValueError("pack exceeds 20 shards; do not drop registered seasons")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "pack"
        paths = old.write_gz(stage / "inputs", "nba", header, parts)
        basec = base[4:]
        columns = dict(L=basec + B.L, A=basec + B.A, S=basec + B.L + B.S, AS=basec + B.A + B.S)
        spec = dict(
            columns=columns,
            availability_rule=B.AVAILABILITY_RULE,
            rows=sum(per.values()),
            years=list(years),
            tests=tests,
            header=header.split(","),
            smoke=smoke,
            starter=B.S[0],
            inactive_count=B.A[0],
            keys=digests,
            files={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths},
        )
        runner = (HERE / "run_colab.py").read_text().replace("SPEC = None", "SPEC = " + repr(spec), 1)
        runner = runner.replace("MODEL_SOURCE = None", "MODEL_SOURCE = " + repr(core()), 1)
        file = stage / "run_colab.py"
        file.write_text(runner)
        job = dict(
            domain="nba",
            gpu="T4",
            script=str(file.resolve()),
            input=list(map(str, paths)),
            output=["/content/pred.csv.gz", "/content/summary.json"],
            pip=["xgboost==3.4.1"],
            timeout=5400,
            title="EXP-20270101-01 NBA 臨開場模型",
            workdir="/content/repo",
        )
        checked, reserve = colab_queue.validate_job(job, job["title"], 50, 1.0, 1)
        spec["queue_est_cu"] = reserve
        (stage / "manifest.json").write_text(json.dumps(spec, indent=1))
        if not smoke:
            checked.update(
                script=str((out / file.name).resolve()),
                input=[str((out / "inputs" / p.name).resolve()) for p in paths],
            )
            (stage / "job.json").write_text(json.dumps(checked, ensure_ascii=False, indent=1))
        stage.rename(out)
    print(f"{sum(per.values())} rows, {len(paths)} NBA-validated shards; smoke={smoke}", flush=True)
    return spec


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("table", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--power", type=Path)
    a = ap.parse_args()
    pack(a.table, a.out, a.smoke, a.power)
