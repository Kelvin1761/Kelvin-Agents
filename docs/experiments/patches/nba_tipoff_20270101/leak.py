"""Offline two-season negative control; compare all feature cells on fixed player-game keys."""

import argparse
from pathlib import Path
import sys

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from nba_tipoff_20270101 import build as B


def check(src, table, reports, day):
    year = B.season_of(day)
    base = pd.read_csv(table / f"feat.{year}.csv")
    next_day = base.loc[base.date > day, "date"].min()
    keys = base[base.date.isin([day, next_day])]
    raw = B.read_box(src, year)
    when = raw.game_date.astype(str)
    raw = raw[when <= next_day].copy()
    early = B.early_reports(reports, set(keys.date))
    original, _ = B.make_features(raw, keys, early, year)
    mask = raw.game_date.astype(str) == day
    raw.loc[mask, "points"] = raw.loc[mask, "points"].fillna(0) + 40
    raw.loc[mask, "minutes"] = (raw.loc[mask, "minutes"].fillna(0) == 0).astype(float) * 36
    cd = mask & raw.did_not_play.eq(True) & raw.reason.map(B.reason_kind).eq("coach")
    if not cd.any():
        raise ValueError("no coach DNP to perturb")
    raw.loc[cd, "reason"] = "DNP - Coach’s Decision (changed details)"
    # Other nonblank DNP reasons are interchangeable within their declaration class.
    other = mask & raw.did_not_play.eq(True) & raw.reason.map(B.reason_kind).eq("inactive")
    raw.loc[other, "reason"] = "REST"
    raw.loc[mask & raw.did_not_play.eq(False), "reason"] = "unused played-row text"
    altered, _ = B.make_features(raw, keys, early, year)
    cols = [c for c in original if c.startswith("z_") and c != B.REPORT]
    assert len(cols) == 102 + 25 + 25 + 5
    before = original.date.eq(day)
    pd.testing.assert_frame_equal(original[before], altered[before])
    changed_after = int((original.loc[~before, cols] != altered.loc[~before, cols]).any(axis=1).sum())
    if not changed_after or not before.any():
        raise ValueError("empty day or missing positive control on next game date")
    print(
        day,
        int(before.sum()),
        "players ×",
        len(cols),
        "features identical;",
        int(cd.sum()),
        "coach rows kept and edited;",
        changed_after,
        "next-day player rows changed",
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ("src", "table", "reports"):
        ap.add_argument(name, type=Path)
    a = ap.parse_args()
    for d in ("2025-02-05", "2026-02-05"):
        check(a.src, a.table, a.reports, d)
