"""Verified, development-only inputs. Keep today's price out of the feature projection."""

import gzip
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from benter_design_power import ARCHIVE, REPLAY, REPLAY_SHA

ROOT = Path(__file__).resolve().parents[4]
HK = ROOT / ".agents/skills/hkjc_racing"
sys.path[:0] = [
    str(Path(__file__).resolve().parents[1] / "hkjc_tabicl_clean_20261229"),
    str(ROOT / ".agents/skills/shared_racing"),
]
from rebuild import DATA, END, FROZEN, OUT, SCRATCH, WXNR_EXCLUDED, dev, digest
from hkjc_pit_sections_build import official_start_price
from hkjc_result_position import result_position, is_dead_heat, is_confirmed_race
from hkjc_racing_engine.starts import is_valid_start
from pit_sources import strict_venue_key
from hkjc_replay_compare_v5 import season

WORK = SCRATCH / "hkjc-benter-increment-20270102"
KEY = ["date", "race", "n"]
RKEY = ["date", "meeting", "number", "n"]
FOLD = OUT / "f2/clean-refit/2023"
PINS = {
    FOLD / "dev_0.csv": "01ffdb40367c93569f5bb5f42a7a0bcdbfcb6a339ac825778b51c882cf810605",
    FOLD / "dev_1.csv": "7a738e9dd46e124abddf52c757e1e036231c2a044f3a523128ad8b9ce13a8d98",
    OUT / "tables/runner_keys.csv.gz": "6aba986c0c2c25cf7cb2fd817479890f895f8c912a0aaf238cd3164ad7ee736e",
    DATA / "horses_dev.jsonl.gz": "fdaeefd02b18e34a36fbff2f845a54b75d6ac6496a5a2385d6b920e5e5a0a8a7",
    REPLAY: REPLAY_SHA,
}


def first_hk(runs):
    dates = []
    for run in runs:
        venue = run["venue_track"]
        if not venue or not run["pos"]:
            raise ValueError("unknown profile venue or start")
        day = datetime.strptime(run["date"], "%d/%m/%Y").date().isoformat()
        if day > END:
            raise ValueError("profile outside dev")
        if strict_venue_key(re.split(r"草地|全天候|/", venue, maxsplit=1)[0]) and is_valid_start(run["pos"]):
            dates.append(day)
    return min(dates, default=None)


def paired_merge(a, b, on):
    df = a.merge(b, on=on, how="outer", indicator=True, validate="one_to_one")
    if not df._merge.eq("both").all():
        raise ValueError(f"incomplete runner/field match on {on}")
    return df.drop(columns="_merge")


def pair(frame, keys, replay, earliest):
    for d in keys.date.unique():
        dev(d)
    if (
        keys[[*RKEY, "id", "race", "status"]].isna().any().any()
        or keys.duplicated(["race", "id"]).any()
        or not keys.meeting.str[:10].eq(keys.date).all()
        or not keys.meeting.str[10:].str.startswith("_").all()
        or not keys.meeting.str[11:].map(strict_venue_key).all()
        or keys.groupby("race")[["date", "meeting", "number"]].nunique().ne(1).any().any()
        or keys.duplicated(RKEY).any()
        or keys.duplicated(KEY).any()
    ):
        raise ValueError("ambiguous official race/runner identity")
    df = paired_merge(keys, replay, RKEY)
    if not np.isfinite(df.formal).all():
        raise ValueError("missing formal score")
    started = []
    for row in df.itertuples():
        _, ran, _ = official_start_price(dict(pos=row.status, win_odds=None if pd.isna(row.sp) else row.sp))
        started.append(ran)
    df["label"] = df.status.map(lambda s: result_position(s) or 99)
    if not df.label.eq(df.official_pos).all():
        raise ValueError("formal replay and official placing disagree")
    df = df.loc[started].copy()
    if not set(df.id).issubset(earliest):
        raise ValueError("missing horse profile")
    # Official starts can fill a profile gap, but today's start never counts as prior.
    observed = df.groupby("id").date.min().to_dict()
    first = {i: min(observed[i], earliest[i] or observed[i]) for i in observed}
    df["no_hk"] = df.date.le(df.id.map(first))
    excluded = df[["date", "number"]].apply(tuple, axis=1).isin(WXNR_EXCLUDED)
    counts = {"wxnr_races": int(df.loc[excluded, "race"].nunique())}
    df = paired_merge(frame, df.loc[~excluded], KEY)
    blind = df.date.ge("2023-09-01")
    if (
        not df.pos.isna().eq(blind).all()
        or not df.loc[~blind, "pos"].eq(df.loc[~blind, "label"]).all()
        or not df.x_field.eq(df.groupby("race").n.transform("size")).all()
    ):
        raise ValueError("blind boundary, field size or label conflict")
    df["pos"] = df.pop("label")
    if not np.isfinite(df.raw).all():
        raise ValueError("missing first-stage raw")
    by = df.groupby("race")
    reason = pd.Series("", index=by.size().index)
    top = df.pos.le(3)
    distinct = df[top].groupby("race").pos.nunique().reindex(reason.index, fill_value=0)
    bad = (
        (top.groupby(df.race).sum() != 3) | distinct.ne(3) | (top & df.status.map(is_dead_heat)).groupby(df.race).any()
    )
    for rid, group in by:
        row = group.iloc[0]
        venue = row.meeting[11:]
        official = dict(
            racedate=row.date, race_no=int(row.number), venue=venue, results=[dict(pos=s) for s in group.status]
        )
        if not is_confirmed_race(official, row.date, venue, row.number):
            reason.loc[rid] = "placing_conflict"
    reason.loc[bad] = "top_three"
    reason.loc[by.size() < 4] = "small_field"
    missing = (~np.isfinite(df.sp) | df.sp.le(1)).groupby(df.race).any()
    reason.loc[reason.eq("") & missing] = "missing_price"
    counts.update({k: int(v) for k, v in reason[reason.ne("")].value_counts().items()})
    selected = df.loc[df.race.isin(reason[reason.eq("")].index)].sort_values(KEY).reset_index(drop=True)
    selected["season"] = selected.date.map(season)
    return selected, counts


def load():
    if not ARCHIVE.is_mount():
        raise ValueError("archive offline")
    for path, sha in PINS.items():
        if digest(path) != sha:
            raise ValueError(f"dev input fingerprint changed: {path}")
    columns = json.loads(FROZEN.read_text())["training_columns"]
    frame = pd.concat([pd.read_csv(FOLD / name) for name in ("dev_0.csv", "dev_1.csv")], ignore_index=True)
    if list(frame.columns) != columns:
        raise ValueError("unexpected F2 schema")
    keys = pd.read_csv(OUT / "tables/runner_keys.csv.gz")
    replay = []
    with REPLAY.open() as stream:
        for r in map(json.loads, stream):
            dev(r["date"])
            if r["race_date_mismatch"] or r["field"] != sum(bool(h["pos"]) for h in r["horses"]):
                raise ValueError("formal race/field mismatch")
            replay.extend(
                dict(
                    date=r["date"],
                    meeting=r["meeting"],
                    number=r["race"],
                    n=h["n"],
                    formal=h["raw"],
                    official_pos=h["pos"] or 99,
                )
                for h in r["horses"]
            )
    earliest = {}
    with gzip.open(DATA / "horses_dev.jsonl.gz", "rt") as stream:
        for profile in map(json.loads, stream):
            i = profile["horse_id"]
            if i in earliest or not profile["runs"]:
                raise ValueError("duplicate or empty horse history")
            earliest[i] = first_hk(profile["runs"])
    data, counts = pair(frame, keys, pd.DataFrame(replay), earliest)
    features = [c for c in columns if c not in [*KEY, "pos"]]
    if np.isinf(data[features].to_numpy()).any():
        raise ValueError("infinite F2 feature")
    return data, features, counts
