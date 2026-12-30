"""EXP-20261230-05. The sealed clean projection shared by all local entry points."""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "hkjc_tabicl_clean_20261229"))
import study
from assemble import verified
from rebuild import OUT, dev
from hkjc_result_position import result_position
from hkjc_racing_engine.venue_names import canonical_venue
from hkjc_tabicl_features import is_valid_start


def panel():
    clean = study.source("clean")
    keys = verified(OUT / "tables/runner_keys.csv.gz", study.registered())
    stamp = json.loads((OUT / "clean/manifest.json").read_text())
    scores = verified(OUT / "clean/blend_raw.csv.gz", stamp)
    keys = keys.loc[~keys.race.isin(study.exclusions()) & keys.status.map(is_valid_start)]
    cols = study.KEY
    joined = clean.merge(keys, on=cols, validate="1:1").merge(scores, on=cols, validate="1:1")
    if len(joined) != len(clean) or len(keys) != len(clean):
        raise ValueError("incomplete clean roster")
    official_pos = joined.status.map(lambda status: result_position(status) or 99)
    if not np.isfinite(joined.blend_raw).all() or not joined.pos.eq(official_pos).all():
        raise ValueError("invalid pre-trial raw or conflicting official position")
    validate_roster(joined)
    return joined.sort_values(cols).reset_index(drop=True)


def validate_roster(frame):
    identifiers = ["date", "race", "n", "meeting", "number"]
    if frame[identifiers].isna().any().any() or frame.duplicated(study.KEY).any():
        raise ValueError("duplicate or missing runner identity")
    for day in frame.date.unique():
        dev(day)
    if set(zip(frame.date, frame.number)) & study.WXNR_EXCLUDED:
        raise ValueError("unresolved WXNR field")
    cards = frame[["race", "meeting", "number", "date"]].drop_duplicates()
    if (cards.race.duplicated().any() or cards.duplicated(["meeting", "number"]).any()
            or not cards.meeting.str[:10].eq(cards.date).all()):
        raise ValueError("contradictory official race identity")
    if not np.isfinite(frame.blend_raw).all() or not frame.pos.between(1, 99).all() or (frame.pos % 1).any():
        raise ValueError("invalid local score or label")


def races(frame, score):
    for _, g in frame.groupby(["meeting", "number"], sort=True):
        day = dev(g.date.iloc[0])
        h = [dict(n=int(r.n), pos=None if r.pos == 99 else int(r.pos), raw=float(getattr(r, score)))
             for r in g.itertuples()]
        yield dict(date=day, meeting=g.meeting.iloc[0], race=int(g.number.iloc[0]),
                   venue=canonical_venue(g.meeting.iloc[0][11:]), picks=[r["n"] for r in sorted(h, key=lambda r: (-r["raw"], r["n"]))],
                   horses=h)


if __name__ == "__main__":
    frame = panel()
    target = Path(sys.argv[1])
    with target.open("w") as stream:
        for race in races(frame, "blend_raw"):
            print(json.dumps(race, allow_nan=False), file=stream)
    print(len(frame), frame.race.nunique(), "debut coverage", frame.debut.mean())
