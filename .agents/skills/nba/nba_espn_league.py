"""League tables computed from ESPN box scores (2026-10-31).

Team advanced stats (pace, offensive/defensive rating) and player advanced
stats (usage, true shooting, assist rate) used to come from stats.nba.com,
which refused this machine's scripted requests from 2026-10-29. Both tables
are arithmetic on box-score totals, which ESPN serves; since EXP-20261101-60
ESPN is the only source and players are keyed by ESPN athlete id.

Two honest differences from nba.com, measured in EXP-20261031-01:

* nba.com counts possessions from play-by-play; here they are the standard
  box-score estimate ``FGA + 0.44*FTA - OREB + TOV``, which runs about 2%
  high against nba.com. ``POSSESSION_SCALE`` (0.98) was fitted on the
  10-22..10-24 windows and checked on 10-25..10-27: median |error| PACE 0.65,
  OFF/DEF rating 1.1 / 0.85, DEF_RANK 1 place (3.2 / 2.6 unscaled).
* nba.com's usage and assist rates use the team's numbers *while the player
  was on court*; a box score only has whole-game team totals.

Player OFF/DEF/NET rating and player PACE need on-court possessions: they are
filled from play-by-play lineups (``nba_espn_lineups``, EXP-20261101-01) by
``fill_on_court_ratings``. PIE did not reproduce (median |error| 4.5 points)
and stays ``None`` -- nothing downstream reads it. Key defenders and team
defence-vs-position are tracking data with no ESPN equivalent; they are not
computed here.

Completed games never change, so every final box score and every closed
scoreboard day is cached on disk for good: after the first fill a run asks
ESPN only for the days it has not seen.
"""
from __future__ import annotations

import json
import logging
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nba_schedule import canonical_team_abbr

SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
US_EASTERN = ZoneInfo("America/New_York")
REGULAR_SEASON = 2
POSTSEASON = 3
SOURCE = "espn_box"
POSSESSION_SCALE = 0.98
_repair_retry_after = {}
_REPAIR_RETRY_SECONDS = 300


def cache_root() -> Path:
    override = os.environ.get("WC_NBA_ESPN_BOX_DIR")
    if override:
        return Path(override)
    return Path.home() / ".cache" / "wongchoi" / "espn_box"


def _get_json(url, get=None, timeout=20):
    import nba_espn_http
    return nba_espn_http.get_json(url, get=get, timeout=timeout)


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write(path: Path, payload) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        pass   # a cache must not break a run


def _window_day(date_to) -> date | None:
    """nba_api ``date_to_nullable`` ('MM/DD/YYYY') -> date."""
    try:
        return datetime.strptime(str(date_to), "%m/%d/%Y").date()
    except (TypeError, ValueError):
        return None


def _day_closed(day: date) -> bool:
    """Every game of ``day`` (US Eastern) is final: 06:00 ET the next day."""
    closes = datetime.combine(day + timedelta(days=1), datetime.min.time(),
                              US_EASTERN) + timedelta(hours=6)
    return datetime.now(US_EASTERN) >= closes


def _scoreboard_events(day: date, get=None) -> list[dict]:
    """[{id, season_type, final}] for one US date; cached once the day closes."""
    path = cache_root() / "scoreboard" / f"{day.isoformat()}.json"
    cached = _read(path)
    if cached is not None:
        return cached
    payload = _get_json(f"{SITE}/scoreboard?dates={day:%Y%m%d}&limit=50", get=get)
    events = []
    for event in payload.get("events") or []:
        status = ((event.get("status") or {}).get("type") or {})
        events.append({
            "id": str(event.get("id")),
            "season_type": int(((event.get("season") or {}).get("type")) or 0),
            "final": bool(status.get("completed")),
        })
    if _day_closed(day):
        _write(path, events)
    return events


def _split(value) -> tuple[float, float]:
    made, _, attempted = str(value or "0-0").partition("-")
    return float(made or 0), float(attempted or 0)


def _num(value) -> float:
    try:
        return float(str(value).replace("+", ""))
    except (TypeError, ValueError):
        return 0.0


def parse_summary(payload: dict, day: date) -> dict | None:
    """One final game -> team totals and player lines, or None if incomplete."""
    box = payload.get("boxscore") or {}
    competition = ((payload.get("header") or {}).get("competitions") or [{}])[0]
    # The summary's status carries no period count; the line scores do (5+ = OT).
    periods = max([len(c.get("linescores") or []) for c in competition.get("competitors") or []]
                  + [int(((competition.get("status") or {}).get("period")) or 0), 4])
    team_minutes = 5 * (48 + 5 * max(periods - 4, 0))
    points = {}
    for competitor in competition.get("competitors") or []:
        abbr = canonical_team_abbr(((competitor.get("team") or {}).get("abbreviation")) or "")
        points[abbr] = _num(competitor.get("score"))
    teams, players = {}, []
    for side in box.get("players") or []:
        abbr = canonical_team_abbr(((side.get("team") or {}).get("abbreviation")) or "")
        block = (side.get("statistics") or [{}])[0]
        names = block.get("names") or block.get("labels") or []
        totals = dict.fromkeys(("FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "OREB", "DREB",
                                "REB", "AST", "STL", "BLK", "TOV", "PF", "PTS"), 0.0)
        for athlete in block.get("athletes") or []:
            stats = dict(zip(names, athlete.get("stats") or []))
            if athlete.get("didNotPlay") or not stats.get("MIN"):
                continue
            # ESPN sometimes lists an inactive DNP with "--" minutes and zero stats.
            # Skip only a fully identifiable zero placeholder; contradictory rows fail validation.
            if athlete.get("active") is False and stats.get("MIN") == "--":
                keys = ("PTS", "REB", "AST", "TO", "STL", "BLK", "OREB", "DREB", "PF")
                try:
                    if (all(float(stats[k]) == 0 for k in keys)
                            and all(stats[k] == "0-0" for k in ("FG", "3PT", "FT"))):
                        continue
                except (KeyError, TypeError, ValueError):
                    pass
            # Every field consumed downstream must be present and numeric, including real zeroes.
            try:
                for key in ("MIN", "PTS", "REB", "AST", "TO", "STL", "BLK", "OREB", "DREB", "PF"):
                    float(stats[key])
                for key in ("FG", "3PT", "FT"):
                    parts = str(stats[key]).split("-")
                    if len(parts) != 2:
                        return None
                    float(parts[0]); float(parts[1])
            except (KeyError, TypeError, ValueError):
                return None
            line = {"MIN": _num(stats.get("MIN")), "PTS": _num(stats.get("PTS")),
                    "REB": _num(stats.get("REB")), "AST": _num(stats.get("AST")),
                    "TOV": _num(stats.get("TO")), "STL": _num(stats.get("STL")),
                    "BLK": _num(stats.get("BLK")), "OREB": _num(stats.get("OREB")),
                    "DREB": _num(stats.get("DREB")), "PF": _num(stats.get("PF"))}
            line["FGM"], line["FGA"] = _split(stats.get("FG"))
            line["FG3M"], line["FG3A"] = _split(stats.get("3PT"))
            line["FTM"], line["FTA"] = _split(stats.get("FT"))
            for key in totals:
                totals[key] += line[key]
            person = athlete.get("athlete") or {}
            players.append({"espn_id": str(person.get("id") or ""),
                            "name": str(person.get("displayName") or ""),
                            "team": abbr, **line})
        teams[abbr] = totals
    # Team-credited turnovers (shot clock, 8-second...) are in no player line
    # but are possessions: take the team's own total where ESPN gives it.
    for side in box.get("teams") or []:
        abbr = canonical_team_abbr(((side.get("team") or {}).get("abbreviation")) or "")
        stats = {item.get("name"): item.get("displayValue") for item in side.get("statistics") or []}
        if abbr in teams and stats.get("totalTurnovers") is not None:
            teams[abbr]["PLAYER_TOV"] = teams[abbr]["TOV"]
            teams[abbr]["TOV"] = _num(stats["totalTurnovers"])
    if len(teams) != 2 or set(teams) != set(points):
        return None
    for abbr, totals in teams.items():
        totals["PTS"] = points[abbr]
        totals["MIN"] = float(team_minutes)
    game = {"date": day.isoformat(), "teams": teams, "players": players}
    return game if valid_game(game) else None


MIN_PLAYERS = 5             # a real NBA side never finishes with fewer than five players on the floor
MINUTES_TOLERANCE = 0.05    # whole-minute player lines sum to within a few minutes of 5 x game length


def valid_game(game) -> bool:
    """A complete final box score: each side has >= 5 player lines with an ESPN id and minutes,
    those minutes add up to the side's game minutes, and FGA／REB／PTS totals are not zero.

    An ESPN summary with a score but no athletes (``athletes: []``) used to pass as a game with
    no players and zero rebounds: every regular looked absent and the opponent allowed 0 REB.
    """
    try:
        teams, players = game["teams"], game["players"]
        if not isinstance(teams, dict) or len(teams) != 2 or not isinstance(players, list):
            return False
        for abbr, totals in teams.items():
            lines = [p for p in players if p.get("team") == abbr and p.get("espn_id")]
            active = [p for p in lines if float(p["MIN"]) > 0]
            team_minutes = float(totals["MIN"])
            for key in ("AST", "FG3M", "FGA", "REB"):
                if any(key not in p for p in lines):
                    return False
                if abs(sum(float(p[key]) for p in lines) - float(totals[key])) > 0.01:
                    return False
            if len(active) < MIN_PLAYERS or team_minutes <= 0:
                return False
            if abs(sum(float(p["MIN"]) for p in active) - team_minutes) > MINUTES_TOLERANCE * team_minutes:
                return False
            if min(float(totals["FGA"]), float(totals["REB"]), float(totals["PTS"])) <= 0:
                return False
    except (KeyError, TypeError, ValueError, AttributeError):
        return False
    return True


def _game(event_id: str, day: date, get=None, *, offline=False) -> dict | None:
    path = cache_root() / "games" / f"{event_id}.json"
    cached = _read(path)
    if cached is not None and valid_game(cached):
        return cached
    if offline:
        import nba_espn_http
        url = f"{SITE}/summary?event={event_id}"
        payload = nba_espn_http.cached(url, datetime(1970, 1, 1, tzinfo=US_EASTERN))
        return parse_summary(payload, day) if payload else None
    if time.monotonic() < _repair_retry_after.get(path, 0):
        return None
    # A cached game that fails validation (written before the check existed) is re-read, never used.
    # One request per game, ever: the raw summary is cached by
    # nba_espn_lineups.fetch_summary, which also builds the lineups from it.
    import nba_espn_lineups
    import requests
    repairing = cached is not None
    try:
        game = parse_summary(nba_espn_lineups.fetch_summary(event_id, day, get=get), day)
        if game is None and get is None:
            repairing = True
            game = parse_summary(nba_espn_lineups.fetch_summary(event_id, day, refresh=True), day)
    except (OSError, requests.RequestException) as exc:
        if not repairing:
            raise
        logging.getLogger(__name__).warning('ESPN game %s repair failed: %s', event_id, exc)
        _repair_retry_after[path] = time.monotonic() + _REPAIR_RETRY_SECONDS
        return None
    if game is not None:
        _repair_retry_after.pop(path, None)
        _write(path, game)
    else:
        logging.getLogger(__name__).warning('ESPN game %s remains incomplete; retry later', event_id)
        _repair_retry_after[path] = time.monotonic() + _REPAIR_RETRY_SECONDS
    return game


def season_games(season: str, date_to, *, get=None, season_types=(REGULAR_SEASON,), missing_games=None,
                 offline=False) -> list[dict]:
    """Final games of ``season`` ('2026-27') on or before ``date_to``, regular season by default.

    Point-in-time by construction: only US dates <= ``date_to`` are read, the
    same window the nba_api calls use. Each game carries its ESPN ``event_id``.
    """
    last = _window_day(date_to)
    if last is None:
        return []
    day = date(int(str(season)[:4]), 10, 1)
    games = []
    while day <= last:
        if offline:
            events = _read(cache_root() / "scoreboard" / f"{day.isoformat()}.json")
            if events is None:
                if missing_games is not None:
                    missing_games.append(day.isoformat())
                day += timedelta(days=1)
                continue
        else:
            events = _scoreboard_events(day, get=get)
        for event in events:
            if event["season_type"] in season_types and event["final"]:
                game = (_game(event["id"], day, offline=True) if offline else _game(event["id"], day, get=get))
                if game is not None:
                    games.append({**game, "event_id": event["id"], "season_type": event["season_type"]})
                elif missing_games is not None:
                    missing_games.append(event["id"])
        day += timedelta(days=1)
    return games


def possessions(team: dict) -> float:
    return POSSESSION_SCALE * (team["FGA"] + 0.44 * team["FTA"] - team["OREB"] + team["TOV"])


def team_advanced(games: list[dict]) -> dict:
    """``fetch_team_advanced_stats``-shaped table from box scores.

    Season ratios of totals, not means of per-game ratings, as nba.com does.
    """
    acc: dict[str, dict] = {}
    for game in games:
        (a, ta), (b, tb) = game["teams"].items()
        for abbr, own, opp in ((a, ta, tb), (b, tb, ta)):
            row = acc.setdefault(abbr, {"pts": 0.0, "opp_pts": 0.0, "poss": 0.0,
                                        "opp_poss": 0.0, "min": 0.0, "gp": 0})
            row["pts"] += own["PTS"]
            row["opp_pts"] += opp["PTS"]
            row["poss"] += possessions(own)
            row["opp_poss"] += possessions(opp)
            row["min"] += own["MIN"]
            row["gp"] += 1
    result = {}
    for abbr, row in acc.items():
        if row["poss"] <= 0 or row["opp_poss"] <= 0:
            continue
        off = 100 * row["pts"] / row["poss"]
        defence = 100 * row["opp_pts"] / row["opp_poss"]
        result[abbr] = {
            "name": abbr,
            "DEF_RATING": round(defence, 1),
            "OFF_RATING": round(off, 1),
            "PACE": round(48 * (row["poss"] + row["opp_poss"]) / (2 * row["min"] / 5), 2),
            "NET_RATING": round(off - defence, 1),
            "GP": row["gp"],
            "source": SOURCE,
        }
    for rank, abbr in enumerate(sorted(result, key=lambda k: result[k]["DEF_RATING"]), 1):
        result[abbr]["DEF_RANK"] = rank
    return result


def player_advanced(games: list[dict]) -> dict:
    """``fetch_all_player_advanced_stats``-shaped table, keyed by ESPN athlete id."""
    acc: dict[str, dict] = {}
    for game in games:
        teams = game["teams"]
        for line in game["players"]:
            team = teams.get(line["team"])
            if team is None or line["MIN"] <= 0:
                continue
            if not line["espn_id"]:
                continue
            row = acc.setdefault(line["espn_id"], {"name": line["name"], **{
                k: 0.0 for k in ("MIN", "PTS", "FGM", "FGA", "FG3M", "FTA", "TOV", "AST",
                                 "usage_den", "ast_den", "tm_min")}})
            for key in ("MIN", "PTS", "FGM", "FGA", "FG3M", "FTA", "TOV", "AST"):
                row[key] += line[key]
            row["tm_min"] += team["MIN"]
            row["usage_den"] += (team["FGA"] + 0.44 * team["FTA"] + team["TOV"]) * line["MIN"] / (team["MIN"] / 5)
            row["ast_den"] += line["MIN"] / (team["MIN"] / 5) * team["FGM"] - line["FGM"]
    result = {}
    for espn_id, row in acc.items():
        shots = row["FGA"] + 0.44 * row["FTA"]
        result[espn_id] = {
            "USG_PCT": round(100 * (shots + row["TOV"]) / row["usage_den"], 1) if row["usage_den"] > 0 else 0.0,
            "TS_PCT": round(100 * row["PTS"] / (2 * shots), 1) if shots > 0 else 0.0,
            "OFF_RATING": None,
            "DEF_RATING": None,
            "NET_RATING": None,
            "PACE": None,
            "PIE": None,
            "AST_PCT": round(100 * row["AST"] / row["ast_den"], 1) if row["ast_den"] > 0 else 0.0,
            "EFG_PCT": round(100 * (row["FGM"] + 0.5 * row["FG3M"]) / row["FGA"], 1) if row["FGA"] > 0 else 0.0,
            "source": SOURCE,
        }
    return result


def fill_on_court_ratings(table: dict, ratings: dict) -> int:
    """Fill the on-court fields ``player_advanced`` leaves None from
    ``nba_espn_lineups.player_ratings`` (same ESPN ids). Returns rows filled."""
    filled = 0
    for espn_id, row in table.items():
        rating = ratings.get(espn_id)
        if not rating:
            continue
        for key in ("OFF_RATING", "DEF_RATING", "NET_RATING", "PACE"):
            row[key] = rating[key]
        row["on_court_source"] = rating["source"]
        filled += 1
    return filled
