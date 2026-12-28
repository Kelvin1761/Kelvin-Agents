"""EXP-20261228-04. CPU-default Colab entry assembled by prepare.py."""

import argparse
import csv
import gzip
import hashlib
import itertools
import json
import os
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date
from pathlib import Path
import tempfile
import zipfile

import numpy as np
import pandas as pd

from sgm_model import (
    Leg,
    STATS,
    RISK,
    adjusted,
    base_fit,
    distributions,
    independent,
    joint,
    joint_fit,
    marginal_fit,
    milestone,
    tickets,
)


def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for buf in iter(lambda: f.read(1024 * 1024), b""):
            h.update(buf)
    return h.hexdigest()


def json_file(path, data):
    path.write_text(json.dumps(data, allow_nan=False, separators=(",", ":")))


@contextmanager
def checkpoint(root, name, signature):
    """Only complete immutable directories can be resumed. A crashed writer leaves no accepted part."""
    final = root / name
    if final.exists():
        seal = json.loads((final / "seal.json").read_text())
        files = {f.name: sha(f) for f in final.iterdir() if f.name != "seal.json"}
        if seal != [signature, files] or not files:
            raise ValueError("checkpoint differs: " + name)
        yield None
        return
    with tempfile.TemporaryDirectory(dir=root) as parent:
        part = Path(parent) / name
        part.mkdir()
        yield part
        files = {f.name: sha(f) for f in part.iterdir()}
        if not files:
            raise ValueError("empty checkpoint")
        json_file(part / "seal.json", [signature, files])
        part.rename(final)


def raw_rows(root, inventory):
    paths = sorted(root.glob("hoopr*.csv.gz"))
    if not 1 <= len(paths) <= 20 or {p.name: sha(p) for p in paths} != inventory:
        raise ValueError("public file inventory mismatch")
    for p in paths:
        with gzip.open(p, "rb") as f:
            if p.stat().st_size > 10_000_000 or len(f.read(10_000_001)) > 10_000_000:
                raise ValueError("oversize CSV")
        with gzip.open(p, "rt", newline="") as f:
            reader = csv.DictReader(f, strict=True)
            if reader.fieldnames != globals().get("INPUT_HEADER"):
                raise ValueError("unregistered public CSV header")
            yield from reader


def read_season(rows, year):
    from history_model import NUM

    games, labels, played = {}, {}, defaultdict(list)
    incomplete = set()
    for r in rows:
        day = date.fromisoformat(r["date"]).isoformat()
        gid, t, opp = (int(r[k]) for k in ("game_id", "team_id", "z_opp_id"))
        kind, home = int(r["z_rest_phase"]), int(r["z_rest_home"])
        if (
            not 2002 <= year <= 2026
            or not f"{year - 1}-07-01" <= day < f"{year}-11-01"
            or day >= "2026-07-01"
        ):
            raise ValueError("season/date outside public history")
        if r["stat"] == "G":
            if gid in games or t == opp or home != 1 or kind not in (2, 3):
                raise ValueError("conflicting game")
            games[gid] = dict(
                day=day,
                game_id=gid,
                home_id=t,
                away_id=opp,
                home_abbreviation=str(t),
                away_abbreviation=str(opp),
                season_type=kind,
            )
            continue
        g = games[gid]
        pid = int(r["player_id"])
        if (
            g["day"] != day
            or g["season_type"] != kind
            or {t, opp} != {g["home_id"], g["away_id"]}
            or bool(home) != (t == g["home_id"])
            or (gid, pid) in labels
        ):
            raise ValueError("conflicting player/game")
        *numbers, pos, starter = r["y"].split("|")
        if pos not in ("1", "2", "3") or starter not in ("", "0", "1"):
            raise ValueError("invalid historical position or starter")
        vals = [None if v == "" else int(v) for v in numbers]
        if (
            len(vals) != len(NUM)
            or r["stat"] not in ("P", "V", "U")
            or any(v is not None and v < 0 for v in vals)
        ):
            raise ValueError("invalid box")
        state = r["stat"]
        if state == "V" and any(vals) or state == "P" and None in vals[1:5]:
            raise ValueError("contradictory settlement")
        labels[gid, pid] = (t, state, vals)
        if vals[0] and (state != "P" or any(v is None for v in vals)):
            incomplete.add(gid)
        if state == "P" and vals[0] and all(v is not None for v in vals):
            played[day].append(
                dict(
                    zip(NUM, vals),
                    game_id=gid,
                    date=day,
                    season=year,
                    season_type=kind,
                    team_id=t,
                    opponent_team_id=opp,
                    team_abbreviation=str(t),
                    athlete_id=pid,
                    starter=None if starter == "" else int(starter),
                    pos={1: "G", 2: "F", 3: "C"}[int(pos)],
                )
            )
    teams_played = defaultdict(set)
    for rows in played.values():
        for row in rows:
            teams_played[row["game_id"]].add(row["team_id"])
    for gid, g in games.items():
        if teams_played[gid] != {g["home_id"], g["away_id"]}:
            incomplete.add(gid)
        g["incomplete_history"] = gid in incomplete
    if incomplete:
        played = {d: [r for r in group if r["game_id"] not in incomplete] for d, group in played.items()}
    return games, labels, played


def add_history_day(history, day, rows):
    history.add_day(day, rows)
    offsets = Counter()
    for row in reversed(rows):
        pid = row["athlete_id"]
        offsets[pid] += 1
        history.logs[pid][-offsets[pid]]["gid"] = row["game_id"]


def game_features(h, games, day, canonical=str):
    from candidate_pool import candidates
    from round_feature import model_value

    for g in games:
        for pid, cand in candidates([g], h, canonical).items():
            f, why = h.features(day, cand)
            row = dict(day=day, year=h.year, game_id=g["game_id"], team=cand["team_id"], player=pid)
            if f is not None:
                log = h.logs[pid][-10:]
                mins = [x["MIN"] for x in log]
                row["minute_games"] = [x["gid"] for x in log]
                row["minute_values"] = mins
                row.update(
                    {c: model_value(c, v) for c, v in f.items()},
                    early=np.mean([m < 0.6 * f["z_minutes_s"] for m in mins]),
                    blowout=min(2.0, max(f["z_pace_ownabs"], f["z_pace_oppabs"]) / 20),
                    foul=np.mean([x["PF"] >= 5 for x in log]),
                    volatility=np.std(mins) / max(1, np.mean(mins)),
                )
                row.update({"last_" + s: [int(x[s]) for x in log] for s in STATS})
            yield row, why


def feature_table(year, previous, career, games, labels, played):
    from history_model import History

    h = History(year, dict(career))

    def add(day, rows):
        if rows:
            add_history_day(h, day, sorted(rows, key=lambda r: (r["game_id"], r["team_id"], r["athlete_id"])))

    for day in sorted(previous):
        add(day, previous[day])
    byday = defaultdict(list)
    for g in games.values():
        byday[g["day"]].append(g)
    rows, audit = [], {str(g): Counter() for g in games}
    for gid, g in games.items():
        if g["incomplete_history"]:
            audit[str(gid)]["incomplete_history_game"] = 1
    for day in sorted(byday):
        for row, why in game_features(h, byday[day], day):
            gid, pid = row["game_id"], row["player"]
            if why:
                audit[str(gid)][why] += 1
                continue
            t, state, vals = labels.get((gid, pid), (row["team"], "U", [None] * 5))
            if t != row["team"]:
                state = "U"
            # Labels never feed today's features, including absent or late-traded players.
            row.update(
                state=state,
                MIN=vals[0] if state == "P" else None,
                **{s: vals[k + 1] if state == "P" else None for k, s in enumerate(STATS)},
            )
            rows.append(row)
            audit[str(gid)]["eligible"] += 1
        add(day, played.get(day, []))
    return pd.DataFrame(rows), audit


def leg_groups(frame, tails):
    games = defaultdict(list)
    for i, r in enumerate(frame.itertuples()):
        for s in STATS:
            t = tails[s][i]
            k = milestone(t)
            if k is None:
                continue
            hist = getattr(r, "last_" + s)
            state = r.state if r.state != "P" else "H" if getattr(r, s) >= k else "M"
            games[r.game_id].append(
                Leg(
                    int(r.player),
                    int(r.team),
                    s,
                    k,
                    float(t[k]),
                    sum(v >= k for v in hist) / len(hist),
                    tuple(getattr(r, k) for k in RISK),
                    r.z_minutes_s,
                    state,
                    tuple(map(int, r.minute_games)),
                    tuple(map(float, r.minute_values)),
                )
            )
    return games


def observations(game, legs, coefs, factors):
    def identity(c):
        return [[x.player, x.stat, x.line] for x in c]

    singles = [[l.player, l.stat, l.line, l.p, *adjusted(l, coefs), l.state, l.team, l.l10] for l in legs]
    combos = []
    for size, ref, pick in tickets(legs, factors):
        combos.append(
            [size, identity(ref), identity(pick), independent(ref), joint(ref, factors), joint(pick, factors)]
        )
    return dict(game=game, legs=singles, tickets=combos)


def run(root, work, device, inventory, until=2027, first=2022):
    import xgboost as xgb

    if not 2022 <= first <= until <= 2027:
        raise ValueError("unknown last fold")
    work.mkdir(parents=True, exist_ok=True)
    import sys
    import scipy
    import pyarrow

    signature = [
        sha(Path(__file__)),
        inventory,
        device,
        xgb.__version__,
        np.__version__,
        pd.__version__,
        scipy.__version__,
        pyarrow.__version__,
        sys.version.split()[0],
    ]
    previous, career, years = {}, Counter(), []
    for year, group in itertools.groupby(raw_rows(root, inventory), lambda r: int(r["z_rate_season"])):
        years.append(year)
        games, labels, played = read_season(group, year)
        if year >= 2009:
            with checkpoint(work, f"features{year}", signature) as part:
                if part:
                    table, audit = feature_table(year, previous, career, games, labels, played)
                    if table.empty:
                        raise ValueError("empty season")
                    table.to_parquet(part / "features.parquet", index=False)
                    json_file(part / "games.json", {g: [games[int(g)]["day"], a] for g, a in audit.items()})
        career.update(r["athlete_id"] for rows in previous.values() for r in rows)
        previous = played
    if years != list(range(2002, 2027)):
        raise ValueError("incomplete or unordered seasons")
    table = pd.concat(
        [pd.read_parquet(work / f"features{y}/features.parquet") for y in range(2009, 2027)],
        ignore_index=True,
    )
    for year in range(first - 1, until + 1):
        dest = work / f"base{year}"
        with checkpoint(work, dest.name, signature) as part:
            if part:
                meta = base_fit(table[table.year < year], year, part, device)
                json_file(part / "base.json", meta)
                if year <= 2026:
                    target = table[table.year == year]
                    tails = distributions(target, meta, part)
                    groups = leg_groups(target, tails)
                    if year >= 2022:
                        actual = target[list(STATS)].fillna(-2).to_numpy(dtype="int32", copy=True)
                        actual[target.state.to_numpy() == "V"] = -1
                        np.savez_compressed(
                            part / "full.npz",
                            game=target.game_id.to_numpy("int64"),
                            player=target.player.to_numpy("int64"),
                            actual=actual,
                            risk=target[list(RISK)].to_numpy(),
                            **tails,
                        )
                    with gzip.open(part / "oof.gz", "wt") as f:
                        for g, legs in groups.items():
                            f.write(
                                json.dumps([g, [list(vars(l).values()) for l in legs]], allow_nan=False)
                                + "\n"
                            )
        if year < first:
            continue
        with checkpoint(work, f"fold{year}", signature) as part:
            if part:

                def load_groups(y):
                    groups = {}
                    with gzip.open(work / f"base{y}/oof.gz", "rt") as f:
                        for line in f:
                            gid, legs = json.loads(line)
                            groups[int(gid)] = [Leg(*l) for l in legs]
                    return groups

                # Every calibration observation was predicted by an earlier frozen base model.
                previous_games = load_groups(year - 1).values()
                coefs, factors = marginal_fit(previous_games), joint_fit(previous_games)
                if year == 2027:
                    import shutil

                    for p in dest.glob("*.json"):
                        if p.name != "seal.json":
                            shutil.copyfile(p, part / p.name)
                    json_file(part / "sgm.json", dict(marginal=coefs, joint=factors))
                else:
                    with np.load(dest / "full.npz", allow_pickle=False) as full:
                        shift = np.column_stack([full["risk"] @ np.asarray(coefs[s][1]) for s in STATS])
                        np.savez_compressed(
                            part / "reference.npz",
                            game=full["game"],
                            player=full["player"],
                            actual=full["actual"],
                            risk=shift,
                            band=[coefs[s][0] for s in STATS],
                            **{s: full[s] for s in STATS},
                        )
                    groups = load_groups(year)
                    games = json.loads((work / f"features{year}/games.json").read_text())
                    with gzip.open(part / "events.gz", "wt") as f:
                        for g, (day, audit) in games.items():
                            row = observations(g, groups.get(int(g), []), coefs, factors)
                            outside = 4 * audit.get("eligible", 0) - len(row["legs"])
                            f.write(
                                json.dumps(
                                    dict(row, day=day, year=year, audit=audit, outside=outside),
                                    allow_nan=False,
                                )
                                + "\n"
                            )
        folder = work / f"fold{year}"
        name = "frozen.zip" if year == 2027 else f"season{year}.zip"
        with tempfile.NamedTemporaryFile(dir=work, delete=False) as handle:
            tmp = Path(handle.name)
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(folder.iterdir()):
                z.write(p, p.name)
        os.replace(tmp, work / name)
        print("completed season", year, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, default=Path("/content"))
    ap.add_argument("--work", type=Path, default=Path("/content/sgm"))
    ap.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    ident = Path(__file__).stem.rsplit("_", 1)[-1]
    single = int(ident) if ident.isdigit() else None
    ap.add_argument("--first", type=int, default=single or 2022)
    ap.add_argument("--until", type=int, default=single or 2027)
    a, _ = ap.parse_known_args()
    if "INPUT_SHA" not in globals():
        ap.error("use the sealed entry from prepare.py")
    run(a.input, a.work, a.device, globals()["INPUT_SHA"], a.until, a.first)
