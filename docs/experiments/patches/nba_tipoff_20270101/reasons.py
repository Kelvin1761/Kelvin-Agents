"""DNP reason census. Reads identifiers/declarations only, one completed season at a time."""

import argparse
import csv
from collections import Counter
from pathlib import Path
import sys

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_tipoff_20270101 import build as B


def census(src, out):
    cols = [
        "game_id",
        "game_date",
        "season_type",
        "team_id",
        "opponent_team_id",
        "athlete_id",
        "did_not_play",
        "reason",
    ]
    rows = []
    for year in range(2017, 2027):
        raw = pd.read_parquet(src / "player" / f"player_box_{year}.parquet", columns=cols)
        group = B.source_rows(raw, year)
        counts = B.dnp_counts(group)
        rows += [dict(season=year, **r) for r in counts]
        total = Counter()
        for r in counts:
            total[r["kind"]] += r["n"]
        print(
            year,
            len(group),
            int(group.did_not_play.isna().sum()),
            sum(total.values()),
            *(total[k] for k in ("coach", "inactive", "unknown")),
            flush=True,
        )
    with out.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["season", "kind", "reason", "n"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("src", type=Path)
    ap.add_argument("out", type=Path)
    a = ap.parse_args()
    census(a.src, a.out)
