"""Resolve the published game first, then read its hash-bound decision inputs."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date, datetime, timedelta

import corpus as C
from nba_availability import availability_current, classify_injury_status
from nba_identity import player_name_key
from nba_ou_sgm_ladbrokes import _sealed
from nba_prop_training import at, snapshot_source
from season_b import game_day
import nba_minutes
from services.nba_tracking import _verified_settlement


def publication_rows(day, ledger=C.LEDGER):
    if not C.dev(day):
        raise ValueError("outside current dev")
    games, final = defaultdict(dict), defaultdict(list)
    path = ledger / f"{day}.jsonl"
    if not path.is_file():
        return games, final
    with path.open() as fh:
        for line in fh:
            if '"production"' not in line and '"settlement"' not in line:
                continue
            row = json.loads(line)
            if row.get("target_date") != str(day):
                continue
            tag = row.get("game_tag")
            if row["row_type"] == "settlement" and _verified_settlement(row):
                final[tag].append(row)
            if (
                row["row_type"] != "model_obs"
                or row.get("snapshot_role") != "production"
                or row.get("tip_source") != "official_schedule"
                or row.get("post_tip") is not False
                or row.get("late_write")
                or row.get("tip_unknown")
            ):
                continue
            created, tip, written = map(
                at, (row.get("snapshot_created_at"), row.get("tip_off"), row.get("recorded_at"))
            )
            if not created or not written or not tip or not created <= written < tip:
                continue
            local = created.astimezone(C.SYD)
            if (
                local.date() != day - timedelta(days=1)
                or local.hour != 21
                or tip.astimezone(C.SYD).date() != day
            ):
                continue
            sid = row["snapshot_id"]
            info = games[tag].setdefault(sid, {"created": created, "tip": tip, "legs": set()})
            if (info["created"], info["tip"]) != (created, tip):
                raise ValueError("contradictory production observation")
            info["legs"].add((row["player"], row["market"], float(row["line"])))
    return games, final


def decision(day, tag, snapshots):
    if not C.dev(day) or not re.fullmatch("[A-Z]{2,3}_[A-Z]{2,3}", tag):
        raise ValueError("invalid dev identity")
    sid, info = min(snapshots.items(), key=lambda x: (x[1]["created"], x[0]))
    if sum(s["created"] == info["created"] for s in snapshots.values()) != 1:
        raise ValueError("ambiguous first publication")
    if not re.fullmatch(r"\d{8}-\d{6}-\d+", sid):
        raise ValueError("invalid snapshot ID")
    copies = [root / sid for root in C.snapshot_roots(day) if (root / sid / "manifest.json").is_file()]
    if not copies:
        raise ValueError("published_snapshot_missing")
    manifests = [(folder / "manifest.json").read_bytes() for folder in copies]
    if len(set(manifests)) != 1:
        raise ValueError("conflicting_snapshot_copies")
    m = json.loads(manifests[0])
    names = [e["name"] for e in m["files"]]
    needed = [f"nba_game_data_{tag}.json", f"Sportsbet_Odds_{tag}.json"]
    side_name = f"Game_{tag}_Full_Analysis.md.market_legs.json"
    if side_name in names:
        needed.append(side_name)
    folder = next((d for d in copies if all((d / n).is_file() for n in needed)), copies[0])
    if (m.get("snapshot_role"), m.get("target_date"), at(m["created_at"])) != (
        "production",
        str(day),
        info["created"],
    ):
        raise ValueError("manifest disagrees with publication")
    entries = {e["name"]: e for e in m["files"]}
    if len(entries) != len(m["files"]) or tag in (m.get("blocked_game_tags") or []):
        raise ValueError("ambiguous or blocked artifact")
    bound = snapshot_source(folder, m, tag, info["tip"], tip_source="official_schedule")
    if bound["status"] != "bound":
        raise ValueError(bound["status"])
    pkg = bound["game"]
    odds = _sealed(folder, entries, f"Sportsbet_Odds_{tag}.json")
    side = _sealed(folder, entries, side_name) if side_name in entries else {}
    created = info["created"]
    wall = created.astimezone(C.SYD)
    if (
        wall.date() != day - timedelta(days=1)
        or wall.hour != 21
        or info["tip"].astimezone(C.SYD).date() != day
    ):
        raise ValueError("not_the_2100_decision")
    if not availability_current(pkg, now=created):
        raise ValueError("unverified_or_stale_injuries")
    av = pkg["meta"]["availability"]
    if "team_captured_at" in av and set(av["team_captured_at"]) != set(av["rosters"]):
        raise ValueError("incomplete_team_capture_times")
    for stamp in [
        av["captured_at"],
        av.get("captured_at_max", av["captured_at"]),
        *(av.get("team_captured_at") or {}).values(),
    ]:
        if at(stamp) is None or not at(av["captured_at"]) <= at(stamp) <= created:
            raise ValueError("availability_after_decision")
    shadow = side.get("availability")
    if shadow and (shadow["injuries"] != pkg["injuries"] or shadow["meta"].get("availability") != av):
        raise ValueError("sidecar_injury_conflict")
    if (
        odds.get("target_analysis_date") != str(day)
        or tag != "_".join((odds["away_team"], odds["home_team"]))
        or at(odds["event_start_time"]) is None
        or created >= at(odds["event_start_time"])
        or at(odds["event_start_time"]).astimezone(C.SYD).date() != day
    ):
        raise ValueError("odds_identity_or_tip")
    stamps = {"odds": odds["extraction_time"]}
    if "extracted_at" in pkg["meta"]:
        stamps["package"] = pkg["meta"]["extracted_at"]
    for source, stamp in stamps.items():
        captured = datetime.fromisoformat(stamp)
        if captured.tzinfo is None:
            captured = captured.replace(tzinfo=C.SYD)  # Legacy extractors write Sydney wall time.
        if captured > created:
            raise ValueError(source + "_after_decision")
    if set(pkg["players"]) != set(av["rosters"]):
        raise ValueError("incomplete_team_rosters")
    seen_ids = set()
    for t, roster in pkg["players"].items():
        names = {player_name_key(p["name"]): p for p in roster}
        ids = {str(p["player_id"]) for p in roster}
        if (
            not roster
            or len(names) != len(roster)
            or len(ids) != len(roster)
            or seen_ids & ids
            or not all(pid.isdigit() for pid in ids)
        ):
            raise ValueError("ambiguous_roster")
        seen_ids.update(ids)
        for name, status in pkg["injuries"][t].items():
            p = names.get(player_name_key(name))
            if (
                p
                and p.get("roster_verified") is not False
                and classify_injury_status(status) != classify_injury_status(p.get("status"))
            ):
                raise ValueError("contradictory_injury_status")
    hashes = {
        name: entries[name]["sha256"]
        for name in (bound["artifact"], f"Sportsbet_Odds_{tag}.json", side_name)
        if name in entries
    }
    return pkg, odds, sid, hashes


def archived_history(pkg, team, starters, prior_boxes=()):
    """Reconstruct previous appearances from this decision package only, including prior team after a trade.

    Legacy packages store player season logs and team dates; starter identities come only
    from eligible local dev boxes. Prefer original sealed M2 base features when available.
    """
    cutoff = game_day(pkg)
    last_allowed = datetime.strptime(pkg["meta"]["history_date_to"], "%m/%d/%Y").date()
    if last_allowed >= cutoff:
        raise ValueError("history_cutoff_after_decision")
    days = (pkg.get("team_recent") or {}).get(team, {}).get("dates")
    if not days:
        raise ValueError("missing_team_schedule")
    games = {}

    def game(day):
        if date.fromisoformat(day) > last_allowed:
            raise ValueError("future_history")
        return games.setdefault(day, {"date": day, "teams": set(), "players": []})

    for day in days:
        game(day)["teams"].add(team)
    ids = set()
    for player in pkg["players"][team]:
        pid = str(player["player_id"])
        if pid in ids:
            raise ValueError("duplicate_player")
        ids.add(pid)
        log = player.get("gamelog") or {}
        season = log.get("season_log") or {}
        cols = [season.get(k, []) for k in ("dates", "seasons", "teams", "MIN")]
        if len(set(map(len, cols))) != 1:
            raise ValueError("incomplete_season_history")
        seen = set()
        for day, sy, t, mins in zip(*cols):
            if sy != pkg["meta"]["roster_season"]:
                continue
            if day in seen:
                raise ValueError("duplicate_history_day")
            seen.add(day)
            g = game(day)
            g["teams"].add(t)
            g["players"].append({"team": t, "espn_id": pid, "MIN": mins})

    def starters_of(g):
        marked, known = set(), set()
        for team_id in g["teams"]:
            flags = starters.get((g["date"], team_id), {})
            known.update(flags)
            marked.update(pid for pid, val in flags.items() if val)
        return nba_minutes.StarterSet(marked, known)

    # Prefer native past dev boxes when accessible. For the four protected dates,
    # use only history already present in the decision package. Never open their boxes.
    native = [b for b in prior_boxes if b["date"] <= last_allowed.isoformat()]
    covered_days = {b["date"] for b in native}
    past = [g for d, g in games.items() if d not in covered_days] + native
    absent, mains = {}, {}
    base = nba_minutes.team_features(past, team, cutoff, starters_of, absent, mains)
    archived = ((pkg.get("minutes_context") or {}).get("teams") or {}).get(team)
    unresolved = {}
    if archived is None:
        # Exact starter indicators are required for a reconstruction before minutes_context existed.
        unresolved = {pid: f for pid, f in base.items() if f["starters_unknown"]}
        base = {pid: f for pid, f in base.items() if not f["starters_unknown"]}
    else:
        base = {pid: dict(f) for pid, f in archived.items()}
    return base, absent, mains, unresolved
