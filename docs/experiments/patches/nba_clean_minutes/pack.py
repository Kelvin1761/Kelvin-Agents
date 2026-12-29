"""Publish only already-named public dev columns to a separate, locally validated CSV."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import zipfile
from datetime import date

import corpus as C
import colab_queue
import replay

# This export needs neither spread nor any private bookmaker input. New injury
# fields stay in the local paired bundle pending explicit column approval.
COLUMNS = ("date", "game_id", "player_id", "y", "z_minutes_last", "z_minutes_start1", "z_minutes_start5")


def write_csv(games, file):
    writer = csv.writer(file)
    writer.writerow(COLUMNS)
    seen = set()
    count = 0
    for g in games:
        if not C.dev(date.fromisoformat(g["date"])) or not str(g["game_id"]).isdigit():
            raise ValueError("invalid dev event")
        for pid, r in sorted(g["players"].items()):
            if r["y"] is None:
                continue
            key = (g["game_id"], pid)
            if not pid.isdigit() or key in seen:
                raise ValueError("invalid or duplicate player-game")
            seen.add(key)
            x = r["clean2"]
            # feature_vector contains m_hl (1), last minus m_hl (3), previous
            # starter (15), last-five start share (16). No price terms projected.
            values = (r["y"], x[1] + x[3], x[15], x[16])
            if (
                not all(math.isfinite(v) for v in values)
                or min(values[:2]) <= 0
                or values[2] not in (0, 1)
                or not 0 <= values[3] <= 1
            ):
                raise ValueError("invalid public minutes row")
            writer.writerow([g["date"], *key, *values])
            count += 1
    return count


def local_bundle():
    manifest = (C.OUT / "verdict.json").read_bytes()
    expected = json.loads(manifest)["sha256"]
    sources = C.result_files()
    if set(expected) != {p.name for p in sources}:
        raise ValueError("incomplete verdict file list")
    dest = C.OUT / "EXP-20261229-09-local-only.zip"
    tmp = dest.with_suffix(f".{os.getpid()}.tmp")
    try:
        with zipfile.ZipFile(tmp, "x", compression=zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
            archive.writestr("verdict.json", manifest)
            for path in sources:
                raw = path.read_bytes()
                if hashlib.sha256(raw).hexdigest() != expected[path.name]:
                    raise ValueError("file changed since verdict: " + path.name)
                archive.writestr(path.name, raw)
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def main():
    if not C.ARCHIVE.parent.is_mount():
        raise RuntimeError("archive unavailable")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--local-bundle",
        action="store_true",
        help="Group the judged files, including private markets, for offline use only.",
    )
    if parser.parse_args().local_bundle:
        local_bundle()
        return
    target = C.OUT / "minutes-dev.csv"
    tmp = target.with_name(f"minutes-dev.{os.getpid()}.csv")
    try:
        with tmp.open("x", newline="") as f:
            n = write_csv(replay.read_games(), f)
        colab_queue.validate_domain_csv(
            tmp, "nba", colab_queue.domain_dev_end("nba"), set(map(date.fromisoformat, C.NBA_HOLDOUT_DAYS))
        )
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    print(json.dumps({"rows": n, "columns": COLUMNS, "local_only": True}))


if __name__ == "__main__":
    main()
