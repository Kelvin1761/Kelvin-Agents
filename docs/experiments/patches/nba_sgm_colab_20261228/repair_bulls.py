"""Local, bounded correction to the 2025–26 public player box. Never uploaded."""

import hashlib
import json
from pathlib import Path

import pandas as pd

MANIFEST = Path(__file__).with_name("espn_bulls_sha256.json")
BULLS = 4
PLAYER = 5107156


def player_fields(athlete, names, columns):
    from nba_espn_stats import _split

    raw = athlete["stats"]
    dnp, starter = athlete["didNotPlay"], athlete["starter"]
    if type(dnp) is not bool or type(starter) is not bool:
        raise ValueError("missing DNP/starter flag")
    person = athlete["athlete"]
    fields = dict(athlete_id=int(person["id"]), starter=starter, did_not_play=dnp,
                  athlete_position_abbreviation=person["position"]["abbreviation"])
    if dnp:
        if raw:
            raise ValueError("explicit DNP with a stat line")
        return dict(fields, **dict.fromkeys(columns), plus_minus=None)
    if len(raw) != len(names) or len(set(names)) != len(names):
        raise ValueError("incomplete/duplicate stat columns")
    stats = dict(zip(names, raw))
    for key, made, attempts in (("FG", "FGM", "FGA"), ("3PT", "FG3M", "FG3A"), ("FT", "FTM", "FTA")):
        m, a = _split(stats[key])
        if m is None or a is None or not 0 <= m <= a:
            raise ValueError("invalid shooting counts")
        stats[made], stats[attempts] = m, a
    stats["TOV"] = stats["TO"]
    values = {col: int(stats[key]) for col, key in columns.items()}
    if min(values.values()) < 0:
        raise ValueError("negative count")
    return dict(fields, **values, plus_minus=int(stats["+/-"]))


def verified_row(summary, gid, identity, rows, columns):
    from nba_espn_stats import US_EASTERN

    day, home, away, _ = identity
    header = summary["header"]
    comp, = header["competitions"]
    start = pd.Timestamp(comp["date"])
    local_day = start.tz_convert(US_EASTERN).date().isoformat()
    if (header["id"] != str(gid) or comp["id"] != str(gid)
            or not "2025-07-01" <= day < "2026-07-01" or local_day != day
            or not rows.game_date_time.eq(start).all() or comp["status"]["type"]["completed"] is not True):
        raise ValueError("event/date/finality conflict")
    competitors = comp["competitors"]
    if (len(competitors) != 2 or
            {c["homeAway"]: int(c["team"]["id"]) for c in competitors} != {"home": home, "away": away}):
        raise ValueError("home/away conflict")
    teams = summary["boxscore"]["players"]
    if len(teams) != 2 or {int(t["team"]["id"]) for t in teams} != {home, away}:
        raise ValueError("box teams conflict")
    known = rows.loc[rows.team_id.eq(BULLS)]
    hole = rows.loc[rows.athlete_id.isna()]
    if (len(hole) != 1 or hole.team_id.iat[0] != BULLS or hole.athlete_short_name.iat[0] != "Olbrich"
            or rows.athlete_id.eq(PLAYER).any()):
        raise ValueError("wrong hoopR repair slot")
    other_ids = set(known.athlete_id.dropna())
    if len(other_ids) != len(known) - 1:
        raise ValueError("duplicate hoopR teammate")
    players = {}
    taken = set()
    for team in teams:
        block, = team["statistics"]
        for athlete in block["athletes"]:
            pid = int(athlete["athlete"]["id"])
            if pid in taken:
                raise ValueError("duplicate ESPN player")
            taken.add(pid)
            if int(team["team"]["id"]) == BULLS:
                players[pid] = player_fields(athlete, block["names"], columns)
    if players.keys() != other_ids | {PLAYER}:
        raise ValueError("ESPN/hoopR player set conflict")
    differences = []
    for row in known.dropna(subset=["athlete_id"]).itertuples():
        for key, expected in players[int(row.athlete_id)].items():
            actual = getattr(row, key)
            if expected is None and pd.isna(actual):
                continue
            if pd.isna(actual) or actual != expected:
                if key == "athlete_position_abbreviation":
                    differences.append(dict(game_id=gid, player_id=int(row.athlete_id),
                                            hoopr=None if pd.isna(actual) else actual, espn=expected))
                    continue
                raise ValueError(f"teammate {int(row.athlete_id)} {key}: hoopR={actual}, ESPN={expected}")
    fixed = players[PLAYER]
    slot = hole.iloc[0]
    for key in ("starter", "did_not_play"):
        if pd.notna(slot[key]) and slot[key] != fixed[key]:
            raise ValueError(f"repair slot {key} conflict")
    if fixed["did_not_play"] and hole[[*columns, "plus_minus"]].fillna(0).ne(0).any().any():
        raise ValueError("DNP contradicts original hoopR counts")
    score = int(next(c["score"] for c in competitors if int(c["team"]["id"]) == BULLS))
    before = int(known.loc[known.athlete_id.notna(), "points"].sum())
    if not known.team_score.eq(score).all() or before + (fixed["points"] or 0) != score:
        raise ValueError("repaired player sum disagrees with team score")
    return hole.index[0], fixed, dict(named_points=before, player_points=fixed["points"], team_points=score,
                                      teammate_position_differences=differences,
                                      olbrich_position=fixed["athlete_position_abbreviation"])


def repair(box, mapped, folder, columns):
    """Validate the whole manifest before applying a single in-memory update."""
    manifest = json.loads(MANIFEST.read_text())
    holes = box.loc[box.athlete_id.isna(), "game_id"]
    if (len(manifest) != 33 or len(holes) != len(manifest) or
            set(holes.map(str)) != manifest.keys()):
        raise ValueError("missing IDs differ from the 33 registered games")
    if {p.name for p in folder.glob("*.json")} != {gid + ".json" for gid in manifest}:
        raise ValueError("source repair file inventory mismatch")
    from nba_new_base_features import POS

    pending, audit = {}, {}
    position = None
    for key, sha in manifest.items():
        raw = (folder / (key + ".json")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            raise ValueError(f"source repair SHA mismatch: {key}")
        gid = int(key)
        try:
            idx, fixed, audit[key] = verified_row(json.loads(raw), gid, mapped[gid],
                                                   box.loc[box.game_id.eq(gid)], columns)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"source repair {gid}: {exc}") from exc
        current = fixed["athlete_position_abbreviation"]
        if current not in POS or (position is not None and current != position):
            raise ValueError(f"source repair {gid}: Olbrich position {current!r}, previous {position!r}")
        position = current
        pending[idx] = fixed
    result = box.copy()
    for idx, fields in pending.items():
        for col, value in fields.items():
            result.at[idx, col] = value
    return result, audit
