"""Read the registered dev universe and the single pre-trial engine baseline."""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hkjc_tabicl_clean_20261229"))
import study
from eval_metrics import complete_top_three
from pit_sources import strict_venue_key
from hkjc_result_position import result_position
from hkjc_tabicl_features import is_valid_start

KEY = study.KEY
SOURCE_MANIFESTS = {
    "clean/manifest.json": "77c0aa9c3da8ba333f7ea0487adde2c572d5f12a4454c0cea731ec5fdce6a6d1",
    "tables/manifest.json": "281b1ec8a27c308aa0237b71ab6e5d17e5486d86efb16656e16a5d7c1c02bdd3",
}


def reference():
    for name, digest in SOURCE_MANIFESTS.items():
        if study.digest(study.OUT / name) != digest:
            raise ValueError(f"registered source manifest changed: {name}")
    frame = study.source("clean")
    keys = study.verified(study.OUT / "tables/runner_keys.csv.gz", study.registered())
    excluded = study.exclusions()
    keys = keys[keys.status.map(is_valid_start) & ~keys.race.isin(excluded)]
    folder = study.OUT / "clean"
    manifest = json.loads((folder / "manifest.json").read_text())
    scores = study.verified(folder / "blend_raw.csv.gz", manifest)
    scores = scores.loc[~scores.race.isin(excluded), [*KEY, "blend_raw"]]
    merged = frame.merge(keys, on=KEY, how="outer", validate="one_to_one")
    merged = merged.merge(scores, on=KEY, how="outer", validate="one_to_one")
    if len(merged) != len(frame):
        raise ValueError("incomplete official roster")
    merged["engine"] = manifest["engine"]
    validate_reference(merged)
    return merged.sort_values(KEY).reset_index(drop=True)


def validate_reference(frame):
    required = [*KEY, "meeting", "number", "id", "status", "x_hv", "x_field", "pos", "blend_raw", "engine"]
    if frame.empty or frame[required].isna().any().any() or frame.duplicated(KEY).any():
        raise ValueError("missing or duplicate runner")
    if frame.engine.nunique() != 1:
        raise ValueError("mixed engine fingerprints")
    if frame.duplicated(["meeting", "number", "id"]).any():
        raise ValueError("duplicate horse identity")
    for day in frame.date.unique():
        study.dev(day)
    venue = frame.meeting.str[11:].map(strict_venue_key)
    if (not frame.meeting.str[:10].eq(frame.date).all() or venue.eq("").any()
            or not frame.x_hv.isin([0, 1]).all() or not venue.eq("跑馬地").eq(frame.x_hv).all()):
        raise ValueError("conflicting venue or date")
    groups = frame.groupby("race")
    if (groups[["date", "meeting", "number"]].nunique().ne(1).any().any()
            or frame.groupby(["meeting", "number"]).race.nunique().ne(1).any()
            or not groups.n.transform("size").eq(frame.x_field).all()):
        raise ValueError("incomplete or contradictory race field")
    official = frame.status.map(lambda s: result_position(s) or 99)
    if (not np.isfinite(frame.blend_raw).all() or not frame.status.map(is_valid_start).all()
            or not official.eq(frame.pos).all()):
        raise ValueError("invalid pre-trial score, position or nonstarter")
    for race, group in groups:
        rows = [dict(horse_no=n, placing=p, pos_text=s) for n, p, s in zip(group.n, group.pos, group.status)]
        if not complete_top_three(rows):
            raise ValueError(f"incomplete official top three in race {race}")


def engine_races(frame):
    for (day, meeting, number), group in frame.groupby(["date", "meeting", "number"], sort=True):
        horses = [dict(n=r.n, raw=r.blend_raw, pos=r.pos) for r in group.itertuples()]
        yield dict(date=day, meeting=meeting, race=int(number), horses=horses,
                   venue="HV" if group.x_hv.iloc[0] else "ST",
                   engine=group.engine.iloc[0],
                   picks=[h["n"] for h in sorted(horses, key=lambda h: (-h["raw"], h["n"]))])
