"""Reproduce the clean control packs locally. Only the existing D27 fold files are copied."""
import argparse
from datetime import date
import json
from pathlib import Path
from shutil import copyfile
import tempfile

from hkdim_panel import OUT, study
from rebuild import digest, publish_dir
import colab_queue

PACK = OUT / "f2/clean-refit"
MANIFEST = "2d7b6ac1d8b9b25b43dac640b95e2059af47f106db8b2745020b0ce16adb7400"


def copy_clean(src, dest):
    if digest(src / "manifest.json") != MANIFEST:
        raise ValueError("not the sealed three-fold clean manifest")
    spec = json.loads((src / "manifest.json").read_text())
    if spec["context_sha256"] != study.context_digest(study.source("clean")):
        raise ValueError("clean context changed")
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        staged = Path(temp) / "pack"
        staged.mkdir()
        for year, fold in spec["folds"].items():
            folder = staged / year
            folder.mkdir()
            for name, sha in {**fold["files"], "run.py": fold["script"]}.items():
                path = folder / name
                copyfile(src / year / name, path)
                if digest(path) != sha:
                    raise ValueError(f"changed clean fold member {year}/{name}")
            shards = sorted(folder.glob("*.csv"))
            colab_queue.validate_hkjc_views_pack(folder / "run.py", shards)
            cutoff = date.fromisoformat(fold["hi"])
            for shard in shards:
                colab_queue.colab_job.validate_queue_member(shard, cutoff, scan_all_values=True)
                colab_queue.validate_domain_csv(shard, "hkjc", cutoff, set())
        publish_dir(staged, dest)
    return dict(manifest=MANIFEST, context=spec["context_sha256"],
                fold_files={y: f["members"] for y, f in spec["folds"].items()},
                local_reference_only=str(src / "reference.csv.gz"), queued=False)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    print(json.dumps(copy_clean(PACK, parser.parse_args().destination), indent=2))
