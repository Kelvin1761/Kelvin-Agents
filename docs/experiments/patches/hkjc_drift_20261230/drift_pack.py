"""Build an immutable, local-only study pack. Neither table is an upload artifact."""
import argparse
import json
import tempfile
from pathlib import Path

from data import KEY, reference, study, validate_reference

REFERENCE = [*KEY, "meeting", "number", "id", "status", "sp", "pos", "x_hv", "x_field", "blend_raw", "engine"]


def write(frame, dest):
    columns = study.approved_views_columns()
    validate_reference(frame)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "pack"
        stage.mkdir()
        files = {}
        for name, fields in (("context", columns), ("reference", REFERENCE)):
            path = stage / (name + ".csv.gz")
            frame[fields].sort_values(KEY).to_csv(
                path, index=False, compression={"method": "gzip", "mtime": 0})
            files[path.name] = study.digest(path)
        manifest = dict(experiment="EXP-20261230-06", sha256=files, rows=len(frame),
                        columns=columns, d26=study.SEALED_VIEWS, upload_authorized=False,
                        period=[frame.date.min(), frame.date.max()], trial="both excluded")
        (stage / "manifest.json").write_text(json.dumps(manifest, indent=2))
        study.publish_dir(stage, dest)
    return manifest


def pack(dest):
    return write(reference(), dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    print(json.dumps(pack(parser.parse_args().out), indent=2))
