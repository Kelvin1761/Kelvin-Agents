"""Full F2 refit folds for EXP-20261229-08 on the clean context. Local only: never enqueues or uploads.

`pack_f2.py pack --out DIR` takes study.source("clean") and study.fold() for 2021/22, 2022/23, 2023/24,
keeps all 100 frozen training_columns in frozen order, blinds only the test season (valid non-finishers
stay pos=99 negatives, as in the original F2), writes ≤10MB shards with split_csv_under_limit and one
self-contained run.py per fold. Before writing, it proves the CSV precision keeps every within-race order
and tie of every numeric column (starting at %.7g, adding digits only if needed; the reason is recorded).
Labels and raw for OOF/test stay in DIR/reference.csv.gz, outside the fold folders.

`pack_f2.py join --pack DIR --results R2021 R2022 R2023 --out PRED_DIR` checks the three Colab outputs
against the pack and writes PRED_DIR/pred.csv + manifest.json in the exact form study.inputs("clean") reads.
"""

import argparse
import inspect
import json
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import study  # noqa: E402  (puts the HKJC folders and run_tabicl on sys.path)
from rebuild import REPO, digest, publish_dir  # noqa: E402

sys.path[:0] = [str(HERE.parent / "hkjc_tabicl_views_20261229"), str(HERE.parent / "racing_blend_refit_20261228")]
from hkjc_tabicl_cloud import feats, sha256  # noqa: E402
from judge import check_summary  # noqa: E402
from pack_au import split_csv_under_limit  # noqa: E402

sys.path.insert(0, str(REPO / ".agents/scripts"))
import colab_queue  # noqa: E402

KEY = study.KEY
FOLDS = (2021, 2022, 2023)
LIMIT = 10 * 1024 * 1024
FIRST_DIGITS, LAST_DIGITS = 7, 17
MODEL = dict(tabicl="2.2.1", random_state=0, n_estimators=2)
PRED_COLUMNS = ["date", "race", "n", "part", "p"]


def columns():
    return json.loads(study.FROZEN.read_text())["training_columns"]


def text(v, digits):
    return "%.*g" % (digits, v) if pd.notna(v) else ""


def precision(df, numeric):
    """Fewest significant digits, from 7, that keep each race's dense ranking of every numeric column."""
    numeric = [c for c in numeric if c != "race"]  # the grouping column itself is constant per race
    before = df.groupby("race")[numeric].rank(method="dense")
    broken = {}
    for digits in range(FIRST_DIGITS, LAST_DIGITS + 1):
        rounded = df[numeric].apply(lambda col: col.map(lambda v: float(text(v, digits)) if pd.notna(v) else np.nan))
        rounded["race"] = df["race"]
        after = rounded.groupby("race")[numeric].rank(method="dense")
        bad = [c for c in numeric if not before[c].equals(after[c])]
        if not bad:
            return digits, broken
        broken[digits] = bad
    raise ValueError("no CSV precision keeps the within-race order")


def template():
    body = (HERE / "run_f2.py").read_text()
    for line, fn in (
        ("from hkjc_tabicl_cloud import feats, sha256", inspect.getsource(feats) + "\n" + inspect.getsource(sha256)),
        ("from run_tabicl import prob", inspect.getsource(study.prob)),
        ("from judge import check_summary", inspect.getsource(check_summary)),
    ):
        if body.count(line) != 1:
            raise ValueError("run_f2.py template changed")
        body = body.replace(line, fn)
    return body


def stage(df, dest, *, synthetic, arm="clean"):
    """Write the three folds into an empty `dest`. Returns the local manifest (also written to dest)."""
    order = columns()
    if list(df.columns) != order:
        raise ValueError("source is not the frozen F2 schema")
    numeric = [c for c in order if c != "date"]
    digits, broken = precision(df, numeric)
    body = template()
    folds, refs = {}, []
    for lo, hi in study.SEASONS:
        fold = int(lo[:4])
        frame, label, cut = study.fold(df, lo, hi)
        frame = frame[order].sort_values(KEY)
        test = frame.date >= lo
        if frame.loc[test, "pos"].notna().any() or frame.loc[~test, "pos"].isna().any():
            raise ValueError("only the test season may be blind")
        counts = {part: int(label.part.eq(part).sum()) for part in ("oof", "test")}
        if counts["test"] != int(test.sum()) or label.date.min() != cut:
            raise ValueError("fold labels disagree with the blind frame")
        refs.append(label)
        for col in numeric:
            frame[col] = frame[col].map(lambda v: text(v, digits))
        folder = dest / str(fold)
        folder.mkdir()
        shards = split_csv_under_limit(frame, folder, "dev")
        if len(shards) + 1 > 20 or max(p.stat().st_size for p in shards) > LIMIT:
            raise ValueError("too many or too large fold members")
        for path in shards:
            colab_queue.colab_job.validate_queue_member(path, date.fromisoformat(hi), scan_all_values=True)
            # Local schema check only; this does not approve the file for the queue.
            with patch.object(colab_queue, "HKJC_CLEAN_PACKS", colab_queue.HKJC_CLEAN_PACKS | {sha256(path)}):
                colab_queue.validate_domain_csv(path, "hkjc", date.fromisoformat(hi), set())
        plan = dict(fold=fold, lo=lo, hi=hi, cut=cut, counts=counts, synthetic=synthetic, digits=digits,
                    columns=order, files={p.name: sha256(p) for p in shards})
        run = folder / "run.py"
        run.write_text(body.replace("PLAN = None  # replaced by pack_f2.py", "PLAN = " + repr(plan)))
        colab_queue.colab_job.scan_sensitive_file(run)
        folds[str(fold)] = dict(
            script=sha256(run), counts=counts, cut=cut, lo=lo, hi=hi,
            files=plan["files"],
            members=sorted(p.name for p in [run, *shards]),
            gpu="L4", gpu_fallbacks=["T4"], pip=["tabicl==2.2.1"], timeout=3600,
        )
    ref_path = dest / "reference.csv.gz"
    reference = pd.concat(refs, ignore_index=True)[[*KEY, "season", "part", "pos", "raw"]]
    reference.to_csv(ref_path, index=False, compression={"method": "gzip", "mtime": 0})
    manifest = dict(
        experiment="EXP-20261229-08", arm=arm, model=MODEL, synthetic=synthetic, columns=order,
        csv_digits=digits,
        csv_digits_reason=(f"%.{FIRST_DIGITS}g keeps every within-race order" if not broken else
                           f"columns whose within-race order changes at fewer digits: {broken}"),
        context_sha256=study.context_digest(df), reference=digest(ref_path), folds=folds,
        upload_authorized=False, gate="colab_queue.HKJC_CLEAN_PACKS (coordinator approval required for each input file SHA-256)",
    )
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True))
    return manifest


def pack(out, arm="clean"):
    df = study.source(arm)
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        staged = Path(temp) / "pack"
        staged.mkdir()
        manifest = stage(df, staged, synthetic=False, arm=arm)
        publish_dir(staged, out)
    return manifest


def predictions(pack_dir, results, synthetic):
    """Three verified fold outputs, joined with the local reference (one row per OOF/test runner)."""
    manifest = json.loads((pack_dir / "manifest.json").read_text())
    if manifest["synthetic"] is not synthetic or digest(pack_dir / "reference.csv.gz") != manifest["reference"]:
        raise ValueError("pack mode or local reference changed")
    reference = pd.read_csv(pack_dir / "reference.csv.gz")
    frames, seen = [], set()
    for folder in results:
        summary = json.loads((folder / "summary.json").read_text())
        fold = summary.get("fold")
        plan = manifest["folds"].get(str(fold))
        if plan is None or fold in seen or sha256(pack_dir / str(fold) / "run.py") != plan["script"]:
            raise ValueError("duplicate, foreign or changed fold")
        check_summary(summary, fold=fold, cut=plan["cut"], counts=plan["counts"], fake=synthetic,
                      script=plan["script"], pred=sha256(folder / "pred.csv"))
        seen.add(fold)
        pred = pd.read_csv(folder / "pred.csv")
        if list(pred.columns) != PRED_COLUMNS or not pred.p.between(0, 1).all():
            raise ValueError("unexpected prediction columns or probabilities")
        frames.append(pred.assign(season=fold))
    if seen != set(FOLDS):
        raise ValueError("missing season")
    pred = pd.concat(frames, ignore_index=True)
    joined = reference.merge(pred, on=[*KEY, "season", "part"], how="outer", validate="one_to_one", indicator=True)
    if not joined._merge.eq("both").all():
        raise ValueError("predictions and local reference cover different runners")
    return manifest, joined.drop(columns="_merge")


def join(pack_dir, results, out, synthetic=False):
    manifest, joined = predictions(pack_dir, results, synthetic)
    if not synthetic and study.context_digest(study.source(manifest["arm"])) != manifest["context_sha256"]:
        raise ValueError("context changed since packing")
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        stage_dir = Path(temp) / "predictions"
        stage_dir.mkdir()
        path = stage_dir / "pred.csv"
        # Same columns as study.predict(); study.inputs() takes date, race, n, season, part, p.
        joined[[*KEY, "p", "part", "season"]].assign(arm=manifest["arm"]).to_csv(path, index=False)
        meta = dict(arm=manifest["arm"], **manifest["model"], pred_sha256=digest(path),
                    context_sha256=manifest["context_sha256"])
        (stage_dir / "manifest.json").write_text(json.dumps(meta, sort_keys=True))
        publish_dir(stage_dir, out)
    return meta


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    k = sub.add_parser("pack")
    k.add_argument("--out", type=Path, required=True)
    k.add_argument("--arm", choices=("clean", "baseline"), default="clean")  # baseline = same recipe on the old table
    j = sub.add_parser("join")
    j.add_argument("--pack", type=Path, required=True)
    j.add_argument("--results", type=Path, nargs=3, required=True)
    j.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    if a.command == "pack":
        info = pack(a.out, a.arm)
        print(json.dumps({k: info[k] for k in ("csv_digits", "csv_digits_reason", "context_sha256")}, indent=2))
        for fold, plan in info["folds"].items():
            print(fold, "input_sha256", plan["files"], plan["counts"])
    else:
        print(json.dumps(join(a.pack, a.results, a.out), indent=2))
