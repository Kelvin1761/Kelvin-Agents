"""Local forecast adapter. Rebuild the pregame pool from the schedule and prior games only."""

import hashlib
import json
import sys
import tempfile
import types
import zipfile
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

import prepare
import train
from sgm_model import RISK, STATS, TOP, adjust, distributions

sys.path[:0] = [
    str(prepare.HERE.parents[3]),
    str(prepare.HERE.parent / "nba_mix_20261226"),
    str(prepare.NBA),
    str(prepare.HERE.parent / "nba_new_base_live_20261228"),
]
import nba_new_base_features as F
import parity
from nba_schedule import history_cutoff_day

CONFIRM_OPEN = ContextVar("shared_confirmation_open", default=False)


@contextmanager
def load_bundle(path):
    # Use only local trusted Python code. The downloaded artifact contains numeric trees/JSON.
    legacy = types.ModuleType("legacy_nb")
    source = prepare.selected(prepare.OLD / "train.py", ["apply", "nb_pmf"])
    from scipy.stats import nbinom

    legacy.__dict__.update(np=np, nbinom=nbinom)
    exec(source, legacy.__dict__)
    sys.modules["legacy_nb"] = legacy
    sys.modules["candidate_pool"] = parity
    from nba_engine import new_base

    sys.modules["round_feature"] = new_base
    from nba_engine.slips import joint

    sys.modules["joint_base"] = joint
    names = {"minutes.json", "base.json", "sgm.json", "seal.json"} | {
        s + suffix for s in STATS for suffix in ("_two.json", "_direct.json")
    }
    with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(path) as z:
        if set(z.namelist()) != names or len(z.namelist()) != len(names):
            raise ValueError("incomplete model bundle")
        root = Path(tmp)
        files = json.loads(z.read("seal.json"))[1]
        if set(files) != names - {"seal.json"}:
            raise ValueError("invalid model seal")
        for name, wanted in files.items():
            b = z.read(name)
            if hashlib.sha256(b).hexdigest() != wanted:
                raise ValueError("model digest")
            (root / name).write_bytes(b)
        meta = json.loads((root / "base.json").read_text())
        if meta["year"] != 2027:
            raise ValueError("expected final 2026-27 refit")
        meta["bundle_sha"] = train.sha(path)
        yield root, meta, json.loads((root / "sgm.json").read_text())


def cold_player(team, meta):
    return dict(
        team=team,
        minutes=None,
        games=[],
        mins=[],
        stats={s: {a: meta["prior"][s] for a in ("base", "band", "risk")} for s in STATS},
    )


def forecast(rows, model):
    """Full survival function incl P(X>=0)=1 and capped upper tail, for each player/stat."""
    root, meta, sgm = model
    records, missing = {}, {}
    frame = []
    for row, why in rows:
        key = str(row["player"])
        if key in records or key in missing:
            raise ValueError("duplicate player")
        if why:
            missing[key] = why
            records[key] = cold_player(row["team"], meta)
        else:
            records[key] = {}
            frame.append(row)
    if frame:
        tails = distributions(pd.DataFrame(frame), meta, root)
        for i, row in enumerate(frame):
            dst = records[str(row["player"])]
            dst.update(
                team=row["team"],
                minutes=row["z_minutes_s"],
                games=list(map(int, row["minute_games"])),
                mins=list(map(float, row["minute_values"])),
                stats={},
            )
            for s in STATS:
                t = tails[s][i]
                a, b = sgm["marginal"][s]
                offsets = {"base": 0, "band": a, "risk": sum(row[k] * v for k, v in zip(RISK, b))}
                dst["stats"][s] = {k: adjust(t, v).tolist() for k, v in offsets.items()}
    return dict(players=records, missing=missing)


def validate_dist(dist):
    if dist["missing"].keys() - dist["players"].keys() or any(not v for v in dist["missing"].values()):
        raise ValueError("unknown missing player")
    for p in dist["players"].values():
        if set(p["stats"]) != set(STATS):
            raise ValueError("incomplete four-stat forecast")
        for s, arrays in p["stats"].items():
            if set(arrays) != {"base", "band", "risk"}:
                raise ValueError("incomplete arm distribution")
            for v in arrays.values():
                if (
                    len(v) != TOP[s] + 1
                    or v[0] != 1
                    or not all(0 <= x <= 1 for x in v)
                    or any(x < y for x, y in zip(v, v[1:]))
                ):
                    raise ValueError("invalid survival distribution")


@contextmanager
def history_window(game_day):
    """Scope the existing offline season reader to admissible scoreboards before it opens them."""
    from unittest.mock import patch
    import nba_espn_league as league
    from mix_data import DEC, HOLDOUT, DecemberLocked

    if game_day.isoformat() >= DEC and not CONFIRM_OPEN.get():
        raise DecemberLocked("shared opening required for December history")
    read = league._read

    def scoped(path):
        if path.parent.name == "scoreboard":
            us = date.fromisoformat(path.stem)
            if us >= game_day:
                raise ValueError("same/future US scoreboard")
            if us.isoformat() in HOLDOUT or (us + timedelta(days=1)).isoformat() in HOLDOUT:
                return []  # A US calendar day can contain either Sydney date.
        return read(path)

    # Single-threaded research process. The production function has no date-exclusion argument.
    with patch.object(league, "_read", scoped):
        yield


def include_market_players(dist, required, teams, meta):
    # A newcomer can have a genuine line before their first team appearance.
    for pid, team in required.items():
        if pid not in dist["players"]:
            dist["players"][pid] = cold_player(teams[team], meta)
            dist["missing"][pid] = "not_in_prior_roster"
    validate_dist(dist)


def slate(day, games, prior, model):
    """Caller supplies sealed game metadata. Do not use current box/roster/position."""
    from local_b import D, CONFIRM

    for g in games:
        window = "confirm" if CONFIRM_OPEN.get() else "dev"
        D._gate(day, g["tip_at"], window, "forecast")
        if window == "confirm" and not CONFIRM[0] <= day <= CONFIRM[1]:
            raise D.DecemberLocked("outside shared calendar")
        if D.stamp(g["decision_at"], "decision") >= D.stamp(g["tip_at"], "tip"):
            raise ValueError("forecast cutoff after start")
    previous, career, teams, _ = prior
    game_day = history_cutoff_day(games[0]["tip_at"])
    if any(history_cutoff_day(g["tip_at"]) != game_day for g in games):
        raise ValueError("mixed US dates in slate")
    cutoff = (game_day - timedelta(days=1)).strftime("%m/%d/%Y")
    with history_window(game_day):
        raw, source = F.espn_records("2026-27", cutoff, offline=True)
    incomplete = bool(source["games_without_meta"] or source.get("games_missing_box", 0))
    # normalize() supplies zero for historical missing cells. A live comparison needs the same
    # complete two-sided boxes as the training rows, so mark the game before normalization.
    active = [r for r in raw if r.get("MIN") is not None and r["MIN"] > 0]
    bad = {r["game_id"] for r in active if any(F._missing(r.get(k)) for k in F.NUM)}
    identities = {(r["game_id"], r["athlete_id"]) for r in active}
    if len(identities) != len(active):
        raise ValueError("duplicate historical player/game")
    current = F.normalize([r for r in active if r["game_id"] not in bad], 2027, team_ids=teams.values())
    incomplete = incomplete or bool(bad) or len(current) != len(active)
    history = F.History(2027, career)
    import itertools

    for past_day, group in itertools.groupby(sorted(previous + current, key=F._order), lambda r: r["date"]):
        if past_day >= game_day.isoformat():
            raise ValueError("history crossed prediction boundary")
        train.add_history_day(history, past_day, list(group))
    output = []
    for g in games:
        away, home = g["game"].split("_")
        schedule = dict(
            game_id=g["game"],
            season_type=g["kind"],
            home_id=teams[home],
            away_id=teams[away],
            home_abbreviation=home,
            away_abbreviation=away,
        )
        if incomplete:
            # Partial box data cannot supply trusted factors for either side.
            known = parity.candidates([schedule], history, F.canonical_team_abbr)
            rows = [({"player": pid, "team": c["team_id"]}, "incomplete_history") for pid, c in known.items()]
        else:
            rows = train.game_features(history, [schedule], game_day.isoformat(), F.canonical_team_abbr)
        dist = forecast(rows, model)
        include_market_players(dist, g.get("required", {}), teams, model[1])
        output.append(
            dict(
                dist,
                day=day,
                game=g["game"],
                decision_at=g["decision_at"],
                history_through=cutoff,
                bundle_sha=model[1]["bundle_sha"],
            )
        )
    return output


if __name__ == "__main__":
    import argparse
    from local_b import D, gzip_output

    ap = argparse.ArgumentParser()
    for key in ("calendar", "bundle", "out"):
        ap.add_argument("--" + key, required=True, type=Path)
    args, _ = ap.parse_known_args()
    rows = D.read_csv(args.calendar, ("date", "game", "decision_at", "tip_at"), "dev")
    seen = set()
    for r in rows:
        d, tag = r["date"], r["game"]
        if (d, tag) in seen or D.stamp(r["decision_at"], "decision") >= D.stamp(r["tip_at"], "tip"):
            raise ValueError("conflicting calendar")
        seen.add((d, tag))
        r["kind"] = 2
    import itertools

    prior = F.load_prior()
    with load_bundle(args.bundle) as bundle, gzip_output(args.out) as out:
        key = lambda r: (r["date"], history_cutoff_day(r["tip_at"]))
        for (d, _), same in itertools.groupby(sorted(rows, key=lambda r: (*key(r), r["game"])), key):
            for r in slate(d, list(same), prior, bundle):
                out.write(json.dumps(r, allow_nan=False) + "\n")
