"""Read original HKJC dev receipts locally and reproduce the upload boundary without submitting a job."""
import csv
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from benter_design_power import ARCHIVE

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / ".agents/scripts"))
import colab_queue as queue

SCRATCH = ARCHIVE / "WongChoi-Archive/scratch"
WORK = SCRATCH / "hkjc-benter-increment-20270102"


def check_views(fold, temp):
    original = fold / "run.py"
    inputs = sorted(fold.glob("dev_*.csv"))
    for path in inputs:
        with path.open() as stream:
            if set(next(csv.reader(stream))) != set(queue.HKJC_VIEW_COLUMNS):
                raise ValueError(f"unexpected D26 schema: {path}")
    alternate = temp / original.name
    alternate.write_bytes(original.read_bytes() + b"\n")
    queue.validate_hkjc_views_pack(original, inputs)
    try:
        queue.validate_hkjc_views_pack(alternate, inputs)
    except ValueError as exc:
        if "requires a sealed" not in str(exc):
            raise
        rejection = str(exc)
    else:
        raise ValueError("runner binding changed; review the experiment scope again")
    queue.validate_hkjc_views_pack(original, inputs)
    return dict(original=queue.hashes(dict(script=original, input=inputs)),
                changed_runner=queue.colab_job.inspect_file(alternate)["sha256"], rejection=rejection)


def check_f2():
    shards = []
    for arm in ("clean-refit", "baseline-refit"):
        for season in (2021, 2022, 2023):
            fold = SCRATCH / "hkjc-clean-20261229/f2" / arm / str(season)
            for path in sorted(fold.glob("dev_*.csv")):
                item = queue.colab_job.inspect_file(path)
                if item["sha256"] not in queue.HKJC_CLEAN_PACKS:
                    raise ValueError(f"unexpected input: {path}")
                with path.open() as stream:
                    rows = csv.DictReader(stream)
                    price_cols = [c for c in rows.fieldnames if queue.PRICE_PARTS.search(c)]
                    if not price_cols or not any(any(row[c] for c in price_cols) for row in rows):
                        raise ValueError(f"no historical price found: {path}")
                shards.append(dict(item, price_columns=price_cols))
    if {s["sha256"] for s in shards} != queue.HKJC_CLEAN_PACKS:
        raise ValueError("incomplete coverage of current approved file list")
    return shards


if __name__ == "__main__":
    if not ARCHIVE.is_mount():
        raise SystemExit("archive offline")
    WORK.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=WORK) as temp:
        views = {s: check_views(SCRATCH / "hkjc-views-20261229-pack" / str(s), Path(temp))
                 for s in (2021, 2022, 2023)}
    print(json.dumps(dict(views=views, f2=check_f2()), indent=2))
