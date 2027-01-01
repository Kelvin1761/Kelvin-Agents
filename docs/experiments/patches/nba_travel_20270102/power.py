"""EXP-20270102-01: estimate design sensitivity from schedule covariates only."""
import argparse
from datetime import date
import hashlib
import itertools
import json
import math
from pathlib import Path
from statistics import NormalDist
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import travel
from nba_tipoff_20270101 import power as prior
from nba_tipoff_20270101.build import BASE_HEADER
from nba_absence_share_20261231.judge_sealed_ref import EXPECT, season_of

SLOPE = .04
ERROR_SHA = "fbb660636fcd8504699385478ba1d83df0ecd43f2f2c8bec85ed976408dfee6c"
IDENTITY = ["game_id", "date", "team_id"]
DESIGN = ["km", "east", "west", "road", "high", "clock"]


def sensitivity(frame, se):
    if frame.empty or not math.isfinite(se) or se <= 0:
        raise ValueError("empty panel or invalid historical SE")
    km, shift, road, high, hour = (frame[c] for c in travel.FEATURES)
    limits = [(km, 0, 20100), (shift, -24, 24), (road, 0, 200), (high, 0, 1), (hour, 0, 24)]
    if any(not v.dropna().between(low, up).all() for v, low, up in limits):
        raise ValueError("invalid travel covariate")
    if not frame.z_rest_home.isin([0, 1]).all() or not np.isfinite(frame.z_rest_owndays).all():
        raise ValueError("missing baseline stratum")
    x = pd.DataFrame(dict(km=(km/3000).clip(upper=1), east=(shift/3).clip(0, 1),
                          west=(-shift/3).clip(0, 1), road=(road/4).clip(upper=1),
                          high=high, clock=((hour-19).abs()/6).clip(upper=1)))
    strata = [frame.season, frame.z_rest_home, frame.z_rest_owndays.clip(0, 2)]
    centered = x - x.groupby(strata).transform("mean")
    a = centered.fillna(0.).to_numpy(float)
    cov = a.T @ a / len(a)
    directions = np.array(list(itertools.product((-1, 1), repeat=len(DESIGN))))
    gain = float(np.einsum("ij,jk,ik->i", directions, cov, directions).max()) * SLOPE**2/8
    normal = NormalDist()
    z = normal.inv_cdf(.975)
    def required(level):
        return math.sqrt((z + normal.inv_cdf(level))*se/gain) if gain > 0 else None
    return dict(max_gain=gain, se=se, power=normal.cdf(gain/se-z),
                half_power=normal.cdf(.25*gain/se-z), double_power=normal.cdf(4*gain/se-z),
                multiple_50=required(.5), multiple_80=required(.8),
                missing={c:int(v) for c,v in frame[travel.FEATURES].isna().sum().items()},
                n=len(frame))


def join_players(f, itinerary, year):
    if f.empty or f.duplicated(["game_id", "player_id"]).any():
        raise ValueError("empty or duplicate player-game")
    if any(season_of(d) != year or not travel.us_day_ok(d) for d in f.date.unique()):
        raise ValueError("wrong season or forbidden day")
    panel = f.merge(itinerary, on=IDENTITY, how="left", validate="m:1", indicator=True)
    if not panel._merge.eq("both").all() or not panel.z_rest_home.eq(panel.listed_home).all():
        raise ValueError(f"schedule date, team or home mismatch for {year}: "
                         f"{panel.loc[~panel.z_rest_home.eq(panel.listed_home), IDENTITY].head().to_dict('records')}")
    return panel.assign(season=year)


def estimate(schedule, table, historical_error):
    import pyarrow.parquet as pq
    raw = historical_error.read_bytes()
    if hashlib.sha256(raw).hexdigest() != ERROR_SHA:
        raise ValueError("unrecognized five-season error-scale receipt")
    error = json.loads(raw)
    if error["previous"] != prior.PREVIOUS or error["dev_rows"] != 4*sum(EXPECT.values()) or error["days"] != 1014:
        raise ValueError("historical error-scale coverage mismatch")
    # The master includes other seasons. Partition the scan before materializing any rows.
    filt = [("season", ">=", min(EXPECT)), ("season", "<=", max(EXPECT)),
            ("game_date", "<", date(2026, 7, 1)), ("season_type", "in", [2, 3, 5]),
            ("home_id", ">=", 1), ("home_id", "<=", 30), ("away_id", ">=", 1), ("away_id", "<=", 30)]
    g = pq.read_table(schedule, columns=travel.COLUMNS, filters=filt).to_pandas()
    itinerary = travel.itineraries(g)
    panels, counts = [], {}
    for year, count in EXPECT.items():
        path = table / f"feat.{year}.csv"
        with path.open("rb") as stream:
            if hashlib.sha256(stream.readline().strip()).hexdigest() != BASE_HEADER:
                raise ValueError(f"unexpected new-base header: {year}")
        f = pd.read_csv(path, usecols=IDENTITY + ["player_id", "z_rest_home", "z_rest_owndays"])
        p = join_players(f, itinerary, year)
        if len(p) != count:
            raise ValueError(f"incomplete player-game panel: {year}")
        panels.append(p)
        counts[year] = len(p)
    panel = pd.concat(panels, ignore_index=True)
    if panel.date.nunique() != error["days"] or panel.duplicated(["game_id", "player_id"]).any():
        raise ValueError("five-season coverage mismatch")
    result = sensitivity(panel, max(prior.SE_FLOOR, error["se_proxy"]))
    groups = {"altitude_guest": panel.z_rest_altitude_guest.eq(1), "two_zones": panel.z_rest_zone_shift.abs().ge(2),
              "four_away": panel.z_rest_away_run.ge(4)}
    return dict(exp="EXP-20270102-01", error_sha256=ERROR_SHA, seasons=counts, days=panel.date.nunique(),
                games=panel.game_id.nunique(), groups={k:int(v.sum()) for k,v in groups.items()}, **result)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    for arg in ("schedule", "table", "historical_error", "out"):
        ap.add_argument(arg, type=Path)
    args = ap.parse_args()
    result = estimate(args.schedule, args.table, args.historical_error)
    encoded = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.out.exists() and args.out.read_text() != encoded:
        raise ValueError("different precheck already recorded at output")
    if not args.out.exists():
        with args.out.open("x") as f:
            f.write(encoded)
    print(encoded)
