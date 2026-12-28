#!/usr/bin/env python3
"""NBA ESPN public box-score context builder for Google Colab (research / display only).

Fetches public ESPN scoreboard + game summary box scores for the current and
previous NBA seasons (free public API only), computes strictly point-in-time
per-player per-game context features, and writes a Parquet dataset plus JSON
summary.

Scope:
- Research & display metadata only (未入分); never modifies ``nba_engine`` scoring.
- Designed to be 100% self-contained when uploaded to a disposable Google Colab
  CPU runtime (no local repo imports required on Colab).
- Supports two execution paths:
  1. Direct compute (on Colab via ``colab run`` / ``colab exec`` or locally):
       python3 colab_boxscore_context.py --as-of 2026-12-14 --output-dir /content/out
  2. One-shot Colab launcher from Mac (creates CPU runtime, runs, downloads
     Parquet + summary into ``~/WongChoiData/Wong Choi NBA Analysis/research/boxscore_context/``,
     and always stops the runtime in ``finally``):
       python3 .agents/skills/nba/research/colab_boxscore_context.py --colab
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
from zoneinfo import ZoneInfo

try:
    import requests
except ImportError:  # pragma: no cover - fallback when requests is absent
    requests = None

SCHEMA_VERSION = 1
SCORING_STATUS = "未入分（只作研究／顯示資料）"
DATA_SOURCE = "espn_public_boxscore"
ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
US_EASTERN = ZoneInfo("America/New_York")

TEAM_ALIASES = {
    "GS": "GSW",
    "NO": "NOP",
    "NY": "NYK",
    "SA": "SAS",
    "UTAH": "UTA",
    "WSH": "WAS",
}

NBA_TEAMS = frozenset({
    "ATL", "BKN", "BOS", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GSW",
    "HOU", "IND", "LAC", "LAL", "MEM", "MIA", "MIL", "MIN", "NOP", "NYK",
    "OKC", "ORL", "PHI", "PHX", "POR", "SAC", "SAS", "TOR", "UTA", "WAS",
})

SEASON_TYPE_NAMES = {
    2: "regular",
    3: "postseason",
    5: "play_in",
}
DEFAULT_SEASON_TYPES = (2, 3, 5)

L10_WINDOW = 10
MINUTES_DEVIATION_THRESHOLD = 0.25
FOUL_TROUBLE_THRESHOLD = 5
BLOWOUT_MARGIN_THRESHOLD = 20
DEFAULT_WORKERS = 4
DEFAULT_MIN_INTERVAL = 0.15
DEFAULT_COLAB_TIMEOUT = 1800

STAT_HEADER_MAP = {
    "min": "MIN",
    "minutes": "MIN",
    "pts": "PTS",
    "points": "PTS",
    "pf": "PF",
    "fouls": "PF",
    "+/-": "PLUS_MINUS",
    "plusminus": "PLUS_MINUS",
    "plus_minus": "PLUS_MINUS",
    "pm": "PLUS_MINUS",
    "reb": "REB",
    "rebounds": "REB",
    "totalrebounds": "REB",
    "oreb": "OREB",
    "offensiverebounds": "OREB",
    "dreb": "DREB",
    "defensiverebounds": "DREB",
    "ast": "AST",
    "assists": "AST",
    "stl": "STL",
    "steals": "STL",
    "blk": "BLK",
    "blocks": "BLK",
    "to": "TOV",
    "tov": "TOV",
    "turnovers": "TOV",
    "fg": "FG",
    "fieldgoalsmade-fieldgoalsattempted": "FG",
    "3pt": "FG3",
    "threepointfieldgoalsmade-threepointfieldgoalsattempted": "FG3",
    "ft": "FT",
    "freethrowsmade-freethrowsattempted": "FT",
}

_INJURY_KEYWORDS = (
    "injur", "illness", "sick", "flu", "covid", "health and safety",
    "concussion", "sprain", "strain", "sore", "pain", "surgery", "fracture",
    "broken", "torn", "tear", "contusion", "bruise", "swelling", "inflammation",
    "tendinitis", "tendon", "spasm", "tightness", "laceration", "dislocat",
    "hyperexten", "impingement", "knee", "ankle", "foot", "heel", "toe",
    "calf", "shin", "hamstring", "quad", "thigh", "groin", "hip", "glute",
    "back", "lumbar", "spine", "rib", "chest", "abdominal", "oblique",
    "shoulder", "arm", "elbow", "wrist", "hand", "finger", "thumb", "neck",
    "head", "eye", "nose", "jaw", "achilles", "meniscus", "acl", "mcl",
    "plantar", "reconditioning", "return to competition", "recovery",
    "management",
)

_PERSONAL_SUSPENSION_KEYWORDS = (
    "personal", "suspens", "not with team", "g league", "g-league",
    "trade", "excused", "family", "bereavement", "birth",
)

_REST_KEYWORDS = ("rest", "load management")

_COACH_DECISION_KEYWORDS = ("coach's decision", "coaches decision", "coach decision")

OUTPUT_COLUMNS = [
    "season",
    "season_type",
    "game_date",
    "event_id",
    "team",
    "opponent",
    "home_away",
    "team_score",
    "opp_score",
    "score_margin",
    "abs_score_margin",
    "q3_margin",
    "periods",
    "is_overtime",
    "player_key",
    "player_id",
    "player_name",
    "position",
    "starter",
    "minutes",
    "fouls",
    "plus_minus",
    "pts",
    "reb",
    "ast",
    "stl",
    "blk",
    "tov",
    "fgm",
    "fga",
    "fg3m",
    "fg3a",
    "ftm",
    "fta",
    "prior_season_games",
    "prior_l10_games",
    "prior_l10_min_avg",
    "prior_l10_min_median",
    "prior_l10_min_std",
    "min_diff_vs_l10",
    "min_pct_vs_l10",
    "min_spike_ge_25pct",
    "min_drop_le_25pct",
    "min_outlier_25pct",
    "min_vs_l10_status",
    "foul_trouble_ge5",
    "fouled_out",
    "blowout_ge20",
    "blowout_type",
    "team_games_missed_before",
    "days_since_last_played",
    "prior_missed_injury_games",
    "prior_missed_unexplained_games",
    "return_from_injury_confirmed",
    "return_from_injury_inferred",
    "return_from_injury",
    "return_from_injury_source",
    "prior_injury_reasons",
    "prev_starter",
    "prior_l5_start_share",
    "prior_l10_start_share",
    "role_switch",
    "role_changed",
    "changed_team",
    "context_tags",
    "context_summary_zh",
    "scoring_status",
]


def canonical_team_abbr(value: object) -> str:
    abbr = str(value or "").strip().upper()
    return TEAM_ALIASES.get(abbr, abbr)


def normalize_name_key(name: object) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", str(name or "").strip().lower()).strip()
    return cleaned


def default_seasons(as_of: date | None = None) -> list[str]:
    """Return [previous_season, current_season] in NBA 'YYYY-ZZ' format."""
    ref = as_of or datetime.now(US_EASTERN).date()
    end_year = ref.year + 1 if ref.month >= 8 else ref.year
    prev_season = f"{end_year - 2}-{str(end_year - 1)[2:]}"
    curr_season = f"{end_year - 1}-{str(end_year)[2:]}"
    return [prev_season, curr_season]


def season_date_bounds(season: str, as_of: date | None = None) -> tuple[date, date]:
    """US Eastern date bounds for fetching ESPN scoreboard of one NBA season."""
    match = re.match(r"^(\d{4})-(\d{2})$", str(season).strip())
    if not match:
        raise ValueError(f"Invalid NBA season format (expected YYYY-ZZ): {season!r}")
    start_year = int(match.group(1))
    end_suffix = int(match.group(2))
    if (start_year + 1) % 100 != end_suffix:
        raise ValueError(f"Inconsistent NBA season years: {season!r}")
    start = date(start_year, 10, 1)
    cap = as_of or datetime.now(US_EASTERN).date()
    end = min(date(start_year + 1, 7, 1), cap)
    return start, end


def parse_minutes(value: object) -> float | None:
    """Parse ESPN minutes ('31', '31:24', '--') into decimal minutes."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if not text or text in ("--", "-", "DNP", "N/A", "nan", "None"):
        return None
    if ":" in text:
        mins_s, _, secs_s = text.partition(":")
        try:
            mins = int(mins_s)
            secs = int(secs_s)
            if mins < 0 or secs < 0 or secs >= 60:
                return None
            return round(mins + secs / 60.0, 2)
        except ValueError:
            return None
    try:
        parsed = float(text)
    except ValueError:
        return None
    return round(parsed, 2) if parsed >= 0 else None


def parse_int_stat(value: object) -> int | None:
    """Parse signed or unsigned integer box-score values ('+8', '-6', '5')."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip().replace("+", "")
    if not text or text in ("--", "-", "N/A", "nan", "None"):
        return None
    try:
        return int(round(float(text)))
    except ValueError:
        return None


def parse_made_attempted(value: object) -> tuple[int, int]:
    made_s, sep, att_s = str(value or "").partition("-")
    if not sep:
        return 0, 0
    made = parse_int_stat(made_s)
    att = parse_int_stat(att_s)
    return (made or 0), (att or 0)


def classify_dnp_reason(reason: object) -> str:
    """Classify an ESPN DNP reason string into a clean category."""
    text = str(reason or "").strip().lower()
    text = re.sub(r"^dnp\s*[-:]\s*", "", text).strip()
    if not text or text == "cd" or any(k in text for k in _COACH_DECISION_KEYWORDS):
        return "coach_decision"
    if any(k in text for k in _REST_KEYWORDS):
        return "rest"
    if any(k in text for k in _PERSONAL_SUSPENSION_KEYWORDS):
        return "personal_suspension"
    if any(k in text for k in _INJURY_KEYWORDS):
        return "injury_illness"
    return "other"


def is_injury_out_status(status: object) -> bool:
    text = str(status or "").strip().lower()
    return (
        text.startswith("out")
        or text in ("doubtful", "inactive", "ir")
        or "injured reserve" in text
    )


def _format_injury_entry(entry: dict) -> str:
    status = str(entry.get("status") or "Out").strip()
    details = entry.get("details") if isinstance(entry.get("details"), dict) else {}
    parts = [
        str(details.get(k) or "").strip()
        for k in ("side", "location", "type", "detail")
        if str(details.get(k) or "").strip()
    ]
    desc = " ".join(dict.fromkeys(parts))
    if not desc:
        desc = str(entry.get("shortComment") or entry.get("longComment") or "").strip()
    return f"{status}: {desc}" if desc else status


def _parse_game_date(value: object) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    if re.match(r"^\d{4}-\d{2}-\d{2}$", text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(US_EASTERN).date()
    return dt.date()


def _normalize_headers(block: dict) -> list[str]:
    raw = block.get("names") or block.get("keys") or block.get("labels") or []
    return [STAT_HEADER_MAP.get(str(h).strip().lower(), str(h).strip().upper()) for h in raw]


def parse_scoreboard_events(
    payload: dict,
    *,
    season_types: tuple[int, ...] = DEFAULT_SEASON_TYPES,
    expected_season_year: int | None = None,
    filter_nba_teams: bool = True,
) -> list[dict]:
    """Extract completed NBA game event stubs from an ESPN scoreboard payload."""
    events: list[dict] = []
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        event_id = str(event.get("id") or "").strip()
        if not event_id:
            continue
        season_info = event.get("season") or {}
        if expected_season_year is not None and season_info.get("year") is not None:
            try:
                if int(season_info["year"]) != expected_season_year:
                    continue
            except (TypeError, ValueError):
                pass
        try:
            s_type = int(season_info.get("type") or 0)
        except (TypeError, ValueError):
            s_type = 0
        if s_type not in season_types:
            continue
        status_type = (event.get("status") or {}).get("type") or {}
        if not bool(status_type.get("completed")):
            continue
        title = " ".join(
            str(event.get(k) or "") for k in ("name", "shortName")
        ).lower()
        slug = str(season_info.get("slug") or "").lower()
        if "all-star" in title or "all star" in title or "all-star" in slug:
            continue
        competitions = event.get("competitions") or []
        comp = competitions[0] if competitions and isinstance(competitions[0], dict) else {}
        comp_type = str((comp.get("type") or {}).get("abbreviation") or "").upper()
        if comp_type in ("ALLSTAR", "EXH"):
            continue
        teams = [
            canonical_team_abbr((c.get("team") or {}).get("abbreviation"))
            for c in (comp.get("competitors") or [])
            if isinstance(c, dict)
        ]
        if filter_nba_teams and (len(teams) != 2 or any(t not in NBA_TEAMS for t in teams)):
            continue
        game_day = _parse_game_date(comp.get("date") or event.get("date"))
        events.append({
            "event_id": event_id,
            "season_type": SEASON_TYPE_NAMES.get(s_type, str(s_type)),
            "season_type_id": s_type,
            "game_date": game_day.isoformat() if game_day else None,
        })
    return events


def parse_boxscore_summary(
    payload: dict,
    *,
    event_id: str = "",
    game_date: date | str | None = None,
    season: str = "",
    season_type: str = "regular",
    filter_nba_teams: bool = False,
) -> dict | None:
    """Parse one ESPN ``summary?event=`` JSON payload into structured team/player rows."""
    if not isinstance(payload, dict):
        return None
    header = payload.get("header") or {}
    competitions = header.get("competitions") or []
    comp = competitions[0] if competitions and isinstance(competitions[0], dict) else {}
    status_type = (comp.get("status") or {}).get("type") or {}
    if status_type.get("completed") is False:
        return None

    resolved_event_id = str(event_id or header.get("id") or "").strip()
    resolved_day = _parse_game_date(game_date) or _parse_game_date(comp.get("date"))
    if resolved_day is None:
        return None

    competitors = comp.get("competitors") or []
    if len(competitors) != 2:
        return None

    team_id_to_abbr: dict[str, str] = {}
    team_meta: dict[str, dict] = {}
    max_linescores = 0
    for c in competitors:
        if not isinstance(c, dict):
            return None
        team_obj = c.get("team") or {}
        abbr = canonical_team_abbr(team_obj.get("abbreviation"))
        if not abbr:
            return None
        score = parse_int_stat(c.get("score"))
        if score is None:
            return None
        tid = str(team_obj.get("id") or "").strip()
        if tid:
            team_id_to_abbr[tid] = abbr
        linescores = c.get("linescores") or []
        max_linescores = max(max_linescores, len(linescores))
        q3_score: int | None = None
        if len(linescores) >= 3:
            q_vals = [parse_int_stat(ls.get("displayValue") if isinstance(ls, dict) else ls) for ls in linescores[:3]]
            if all(v is not None for v in q_vals):
                q3_score = int(sum(q_vals))  # type: ignore[arg-type]
        team_meta[abbr] = {
            "score": score,
            "home_away": str(c.get("homeAway") or "").lower(),
            "q3_score": q3_score,
        }

    if len(team_meta) != 2:
        return None
    if filter_nba_teams and any(t not in NBA_TEAMS for t in team_meta):
        return None

    team_list = list(team_meta.keys())
    for idx, abbr in enumerate(team_list):
        opp = team_list[1 - idx]
        team_meta[abbr]["opp"] = opp
        team_meta[abbr]["opp_score"] = team_meta[opp]["score"]
        own_q3 = team_meta[abbr]["q3_score"]
        opp_q3 = team_meta[opp]["q3_score"]
        team_meta[abbr]["q3_margin"] = (own_q3 - opp_q3) if (own_q3 is not None and opp_q3 is not None) else None

    status_period = parse_int_stat((comp.get("status") or {}).get("period")) or 0
    periods = max(max_linescores, status_period, 4)

    box = payload.get("boxscore") or {}
    players: list[dict] = []
    dnp_by_team_player: dict[tuple[str, str], dict] = {}
    played_by_team: dict[str, set[str]] = {t: set() for t in team_meta}

    for side in box.get("players") or []:
        if not isinstance(side, dict):
            continue
        team_obj = side.get("team") or {}
        abbr = canonical_team_abbr(team_obj.get("abbreviation"))
        if not abbr and team_obj.get("id"):
            abbr = team_id_to_abbr.get(str(team_obj.get("id")), "")
        if abbr not in team_meta:
            continue
        stats_blocks = side.get("statistics") or []
        if not stats_blocks or not isinstance(stats_blocks[0], dict):
            continue
        block = stats_blocks[0]
        headers = _normalize_headers(block)
        for athlete in block.get("athletes") or []:
            if not isinstance(athlete, dict):
                continue
            person = athlete.get("athlete") or {}
            player_id = str(person.get("id") or "").strip()
            player_name = str(person.get("displayName") or person.get("fullName") or "").strip()
            if not player_id and not player_name:
                continue
            player_key = player_id if player_id else f"name:{normalize_name_key(player_name)}"
            position = str((person.get("position") or {}).get("abbreviation") or "").strip().upper()
            raw_starter = athlete.get("starter")
            starter = raw_starter if isinstance(raw_starter, bool) else None
            stat_vals = athlete.get("stats") or []
            row = dict(zip(headers, stat_vals))
            minutes = parse_minutes(row.get("MIN"))
            is_dnp = bool(athlete.get("didNotPlay")) or not stat_vals or minutes is None or minutes <= 0.0

            if is_dnp:
                reason = str(athlete.get("reason") or "").strip()
                dnp_by_team_player[(abbr, player_key)] = {
                    "player_key": player_key,
                    "player_id": player_id,
                    "player_name": player_name,
                    "team": abbr,
                    "reason": reason,
                    "reason_category": classify_dnp_reason(reason),
                    "from_injury_report": False,
                }
                continue

            fgm, fga = parse_made_attempted(row.get("FG"))
            fg3m, fg3a = parse_made_attempted(row.get("FG3"))
            ftm, fta = parse_made_attempted(row.get("FT"))
            played_by_team[abbr].add(player_key)
            players.append({
                "player_key": player_key,
                "player_id": player_id,
                "player_name": player_name,
                "team": abbr,
                "position": position,
                "starter": starter,
                "minutes": minutes,
                "fouls": parse_int_stat(row.get("PF")),
                "plus_minus": parse_int_stat(row.get("PLUS_MINUS")),
                "pts": parse_int_stat(row.get("PTS")),
                "reb": parse_int_stat(row.get("REB")),
                "ast": parse_int_stat(row.get("AST")),
                "stl": parse_int_stat(row.get("STL")),
                "blk": parse_int_stat(row.get("BLK")),
                "tov": parse_int_stat(row.get("TOV")),
                "fgm": fgm,
                "fga": fga,
                "fg3m": fg3m,
                "fg3a": fg3a,
                "ftm": ftm,
                "fta": fta,
            })

    # ESPN often omits injured inactive players from boxscore.players and lists
    # them under top-level `injuries`. Merge those into dnp_players.
    for inj_block in payload.get("injuries") or []:
        if not isinstance(inj_block, dict):
            continue
        team_obj = inj_block.get("team") or {}
        abbr = canonical_team_abbr(team_obj.get("abbreviation"))
        if not abbr and team_obj.get("id"):
            abbr = team_id_to_abbr.get(str(team_obj.get("id")), "")
        if abbr not in team_meta:
            continue
        for entry in inj_block.get("injuries") or []:
            if not isinstance(entry, dict) or not is_injury_out_status(entry.get("status")):
                continue
            person = entry.get("athlete") or {}
            player_id = str(person.get("id") or "").strip()
            player_name = str(person.get("displayName") or person.get("fullName") or "").strip()
            if not player_id and not player_name:
                continue
            player_key = player_id if player_id else f"name:{normalize_name_key(player_name)}"
            if player_key in played_by_team[abbr]:
                continue
            reason = _format_injury_entry(entry)
            existing = dnp_by_team_player.get((abbr, player_key))
            if existing is None:
                dnp_by_team_player[(abbr, player_key)] = {
                    "player_key": player_key,
                    "player_id": player_id,
                    "player_name": player_name,
                    "team": abbr,
                    "reason": reason,
                    "reason_category": "injury_illness",
                    "from_injury_report": True,
                }
            else:
                existing["reason_category"] = "injury_illness"
                existing["from_injury_report"] = True
                if reason and reason.lower() not in existing["reason"].lower():
                    existing["reason"] = f"{existing['reason']}; {reason}" if existing["reason"] else reason

    if not players:
        return None

    return {
        "event_id": resolved_event_id,
        "game_date": resolved_day.isoformat(),
        "season": season,
        "season_type": season_type,
        "periods": periods,
        "is_overtime": periods > 4,
        "teams": team_meta,
        "players": players,
        "dnp_players": list(dnp_by_team_player.values()),
    }


def _build_context_labels(row: dict) -> tuple[str, str]:
    tags: list[str] = []
    zh: list[str] = []
    if row["min_spike_ge_25pct"]:
        tags.append("min_high_25pct")
        zh.append("分鐘升≥25%")
    elif row["min_drop_le_25pct"]:
        tags.append("min_low_25pct")
        zh.append("分鐘跌≥25%")
    if row["foul_trouble_ge5"]:
        tags.append("foul_trouble_ge5")
        zh.append("犯規≥5")
    if row["blowout_type"] == "blowout_win":
        tags.append("blowout_win")
        zh.append("大勝≥20分")
    elif row["blowout_type"] == "blowout_loss":
        tags.append("blowout_loss")
        zh.append("大敗≥20分")
    if row["return_from_injury"]:
        tags.append(
            "return_from_injury_confirmed"
            if row["return_from_injury_confirmed"]
            else "return_from_injury_inferred"
        )
        zh.append("傷癒復出" if row["return_from_injury_confirmed"] else "缺陣復出")
    if row["role_switch"] == "bench_to_starter":
        tags.append("bench_to_starter")
        zh.append("後備→首發")
    elif row["role_switch"] == "starter_to_bench":
        tags.append("starter_to_bench")
        zh.append("首發→後備")
    return ",".join(tags), "｜".join(zh)


def build_player_game_context(games: list[dict]) -> list[dict]:
    """Compute strictly point-in-time context rows for every played player-game.

    History resets per season so offseason gaps do not pollute game-1 baselines.
    Within each season, every rolling feature uses only games strictly earlier
    in ``(game_date, event_id)`` order.
    """
    deduped: dict[str, dict] = {}
    for g in games:
        if not isinstance(g, dict):
            continue
        eid = str(g.get("event_id") or "")
        key = eid if eid else f"{g.get('season')}|{g.get('game_date')}|{sorted((g.get('teams') or {}).keys())}"
        if key not in deduped:
            deduped[key] = g

    ordered = sorted(
        deduped.values(),
        key=lambda g: (str(g.get("season") or ""), str(g.get("game_date") or ""), str(g.get("event_id") or "")),
    )

    rows: list[dict] = []
    current_season: str | None = None
    # Per-season state:
    # player_history[player_key] -> list of (game_date_obj, team, minutes, starter)
    player_history: dict[str, list[tuple[date, str, float, bool | None]]] = {}
    # team_schedule[team] -> list of (game_date_obj, event_id, played_keys_set, dnp_map)
    team_schedule: dict[str, list[tuple[date, str, set[str], dict[str, dict]]]] = {}

    for game in ordered:
        season = str(game.get("season") or "")
        if season != current_season:
            current_season = season
            player_history = {}
            team_schedule = {}

        game_day = date.fromisoformat(str(game["game_date"]))
        event_id = str(game.get("event_id") or "")
        teams_meta = game.get("teams") or {}

        for p in game.get("players") or []:
            team = p["team"]
            t_info = teams_meta.get(team)
            if t_info is None:
                continue
            pk = p["player_key"]
            minutes = float(p["minutes"])
            fouls = p.get("fouls")
            starter = p.get("starter")
            prior = player_history.get(pk, [])
            l10 = prior[-L10_WINDOW:]

            prior_l10_games = len(l10)
            if prior_l10_games > 0:
                l10_mins = [entry[2] for entry in l10]
                raw_avg = sum(l10_mins) / len(l10_mins)
                l10_avg = round(raw_avg, 2)
                l10_med = round(statistics.median(l10_mins), 2)
                l10_std = round(statistics.pstdev(l10_mins), 2) if len(l10_mins) >= 2 else 0.0
                min_diff = round(minutes - raw_avg, 2)
                min_pct = round((minutes - raw_avg) / raw_avg, 4) if raw_avg > 0 else None
            else:
                l10_avg = None
                l10_med = None
                l10_std = None
                min_diff = None
                min_pct = None

            min_spike = bool(min_pct is not None and min_pct >= MINUTES_DEVIATION_THRESHOLD)
            min_drop = bool(min_pct is not None and min_pct <= -MINUTES_DEVIATION_THRESHOLD)
            min_outlier = min_spike or min_drop
            if min_pct is None:
                min_status = "insufficient_history"
            elif min_spike:
                min_status = "high_25pct"
            elif min_drop:
                min_status = "low_25pct"
            else:
                min_status = "normal"

            foul_trouble = bool(fouls is not None and fouls >= FOUL_TROUBLE_THRESHOLD)
            fouled_out = bool(fouls is not None and fouls >= 6)

            score_margin = int(t_info["score"]) - int(t_info["opp_score"])
            abs_margin = abs(score_margin)
            blowout = abs_margin >= BLOWOUT_MARGIN_THRESHOLD
            blowout_type = (
                "blowout_win"
                if score_margin >= BLOWOUT_MARGIN_THRESHOLD
                else ("blowout_loss" if score_margin <= -BLOWOUT_MARGIN_THRESHOLD else "normal")
            )

            # Missed games & return from injury (strictly before current game)
            last_played_day = prior[-1][0] if prior else None
            days_since = (game_day - last_played_day).days if last_played_day is not None else None
            prior_team_games = team_schedule.get(team, [])

            missed_entries: list[dict | None] = []
            if last_played_day is not None:
                for prev_day, _, played_keys, dnp_map in reversed(prior_team_games):
                    if pk in played_keys or prev_day <= last_played_day:
                        break
                    missed_entries.append(dnp_map.get(pk))
            else:
                # Season debut after missing opening team games on injury report
                for _, _, played_keys, dnp_map in reversed(prior_team_games):
                    if pk in played_keys:
                        break
                    dnp_info = dnp_map.get(pk)
                    if dnp_info and dnp_info.get("reason_category") == "injury_illness":
                        missed_entries.append(dnp_info)
                    else:
                        break

            team_games_missed = len(missed_entries)
            missed_injury_games = sum(
                1 for item in missed_entries
                if item is not None and item.get("reason_category") == "injury_illness"
            )
            missed_unexplained_games = sum(1 for item in missed_entries if item is None)
            injury_reasons = list(dict.fromkeys(
                str(item.get("reason") or "").strip()
                for item in reversed(missed_entries)
                if item is not None
                and item.get("reason_category") == "injury_illness"
                and str(item.get("reason") or "").strip()
            ))

            return_confirmed = missed_injury_games >= 1
            return_inferred = (
                not return_confirmed
                and last_played_day is not None
                and missed_unexplained_games >= 1
                and (team_games_missed >= 2 or (days_since is not None and days_since >= 7))
            )
            return_from_injury = return_confirmed or return_inferred
            return_source = (
                "espn_injury_report"
                if return_confirmed
                else ("missed_games_inferred" if return_inferred else "none")
            )

            # Starter / bench role switch
            known_prior_starts = [entry[3] for entry in prior if entry[3] is not None]
            prev_starter = known_prior_starts[-1] if known_prior_starts else None
            l5_starts = [entry[3] for entry in prior[-5:] if entry[3] is not None]
            l10_starts = [entry[3] for entry in l10 if entry[3] is not None]
            l5_share = round(sum(l5_starts) / len(l5_starts), 4) if l5_starts else None
            l10_share = round(sum(l10_starts) / len(l10_starts), 4) if l10_starts else None

            if starter is True and prev_starter is False:
                role_switch = "bench_to_starter"
            elif starter is False and prev_starter is True:
                role_switch = "starter_to_bench"
            elif starter is not None and prev_starter is not None:
                role_switch = "unchanged"
            else:
                role_switch = "unknown"
            role_changed = role_switch in ("bench_to_starter", "starter_to_bench")
            changed_team = bool(prior and prior[-1][1] != team)

            out_row = {
                "season": season,
                "season_type": str(game.get("season_type") or "regular"),
                "game_date": game_day.isoformat(),
                "event_id": event_id,
                "team": team,
                "opponent": t_info["opp"],
                "home_away": t_info.get("home_away") or "",
                "team_score": int(t_info["score"]),
                "opp_score": int(t_info["opp_score"]),
                "score_margin": score_margin,
                "abs_score_margin": abs_margin,
                "q3_margin": t_info.get("q3_margin"),
                "periods": int(game.get("periods") or 4),
                "is_overtime": bool(game.get("is_overtime")),
                "player_key": pk,
                "player_id": str(p.get("player_id") or ""),
                "player_name": str(p.get("player_name") or ""),
                "position": str(p.get("position") or ""),
                "starter": starter,
                "minutes": minutes,
                "fouls": fouls,
                "plus_minus": p.get("plus_minus"),
                "pts": p.get("pts"),
                "reb": p.get("reb"),
                "ast": p.get("ast"),
                "stl": p.get("stl"),
                "blk": p.get("blk"),
                "tov": p.get("tov"),
                "fgm": p.get("fgm"),
                "fga": p.get("fga"),
                "fg3m": p.get("fg3m"),
                "fg3a": p.get("fg3a"),
                "ftm": p.get("ftm"),
                "fta": p.get("fta"),
                "prior_season_games": len(prior),
                "prior_l10_games": prior_l10_games,
                "prior_l10_min_avg": l10_avg,
                "prior_l10_min_median": l10_med,
                "prior_l10_min_std": l10_std,
                "min_diff_vs_l10": min_diff,
                "min_pct_vs_l10": min_pct,
                "min_spike_ge_25pct": min_spike,
                "min_drop_le_25pct": min_drop,
                "min_outlier_25pct": min_outlier,
                "min_vs_l10_status": min_status,
                "foul_trouble_ge5": foul_trouble,
                "fouled_out": fouled_out,
                "blowout_ge20": blowout,
                "blowout_type": blowout_type,
                "team_games_missed_before": team_games_missed,
                "days_since_last_played": days_since,
                "prior_missed_injury_games": missed_injury_games,
                "prior_missed_unexplained_games": missed_unexplained_games,
                "return_from_injury_confirmed": return_confirmed,
                "return_from_injury_inferred": return_inferred,
                "return_from_injury": return_from_injury,
                "return_from_injury_source": return_source,
                "prior_injury_reasons": "; ".join(injury_reasons),
                "prev_starter": prev_starter,
                "prior_l5_start_share": l5_share,
                "prior_l10_start_share": l10_share,
                "role_switch": role_switch,
                "role_changed": role_changed,
                "changed_team": changed_team,
                "context_tags": "",
                "context_summary_zh": "",
                "scoring_status": SCORING_STATUS,
            }
            tags, summary_zh = _build_context_labels(out_row)
            out_row["context_tags"] = tags
            out_row["context_summary_zh"] = summary_zh
            rows.append(out_row)

        # Update history AFTER all players in this game are scored.
        played_per_team: dict[str, set[str]] = {t: set() for t in teams_meta}
        for p in game.get("players") or []:
            team = p["team"]
            if team not in teams_meta:
                continue
            pk = p["player_key"]
            played_per_team[team].add(pk)
            player_history.setdefault(pk, []).append((game_day, team, float(p["minutes"]), p.get("starter")))

        dnp_per_team: dict[str, dict[str, dict]] = {t: {} for t in teams_meta}
        for dnp in game.get("dnp_players") or []:
            team = dnp.get("team")
            if team in dnp_per_team and dnp.get("player_key"):
                dnp_per_team[team][dnp["player_key"]] = dnp

        for team in teams_meta:
            team_schedule.setdefault(team, []).append(
                (game_day, event_id, played_per_team[team], dnp_per_team[team])
            )

    return rows


class PoliteEspnClient:
    """Thread-safe polite HTTP client for public ESPN endpoints with optional disk cache."""

    def __init__(
        self,
        *,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        timeout: float = 20.0,
        max_retries: int = 4,
        cache_dir: Path | None = None,
        get=None,
    ):
        self.min_interval = max(0.0, float(min_interval))
        self.timeout = float(timeout)
        self.max_retries = max(1, int(max_retries))
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._custom_get = get
        self._lock = threading.Lock()
        self._last_ts = 0.0
        self._local = threading.local()
        self.network_calls = 0
        self.cache_hits = 0
        self.failures = 0

    def _session(self):
        if requests is None:
            return None
        sess = getattr(self._local, "session", None)
        if sess is None:
            sess = requests.Session()
            sess.headers.update({
                "User-Agent": "Mozilla/5.0 (compatible; WongChoiResearch/1.0)",
                "Accept": "application/json",
            })
            self._local.session = sess
        return sess

    def _wait_turn(self) -> None:
        if self.min_interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            pause = self._last_ts + self.min_interval - now
            if pause > 0:
                time.sleep(pause)
                now = time.monotonic()
            self._last_ts = now

    def _cache_path(self, key: str) -> Path | None:
        if self.cache_dir is None:
            return None
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}.json"

    def get_json(self, url: str, *, cache_key: str | None = None) -> dict:
        if self._custom_get is not None:
            resp = self._custom_get(url, timeout=self.timeout)
            if hasattr(resp, "raise_for_status"):
                resp.raise_for_status()
            return resp.json() if hasattr(resp, "json") else resp

        cpath = self._cache_path(cache_key or url)
        if cpath is not None and cpath.is_file():
            try:
                data = json.loads(cpath.read_text(encoding="utf-8"))
                with self._lock:
                    self.cache_hits += 1
                return data
            except (OSError, ValueError):
                pass

        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            self._wait_turn()
            with self._lock:
                self.network_calls += 1
            try:
                sess = self._session()
                if sess is not None:
                    resp = sess.get(url, timeout=self.timeout)
                    status = resp.status_code
                    if status in (429, 500, 502, 503, 504) and attempt < self.max_retries - 1:
                        retry_after = resp.headers.get("Retry-After")
                        wait_s = float(retry_after) if (retry_after and retry_after.isdigit()) else min(30.0, 2.0 ** (attempt + 1))
                        time.sleep(wait_s)
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                else:
                    req = urllib.request.Request(
                        url,
                        headers={
                            "User-Agent": "Mozilla/5.0 (compatible; WongChoiResearch/1.0)",
                            "Accept": "application/json",
                        },
                    )
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        payload = json.loads(resp.read().decode("utf-8"))
                if cpath is not None:
                    try:
                        cpath.parent.mkdir(parents=True, exist_ok=True)
                        tmp = cpath.with_suffix(f".tmp.{threading.get_ident()}")
                        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                        os.replace(tmp, cpath)
                    except OSError:
                        pass
                return payload
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self.max_retries - 1:
                    time.sleep(min(30.0, 2.0 ** (attempt + 1)))
                    continue
        with self._lock:
            self.failures += 1
        assert last_exc is not None
        raise last_exc


def fetch_seasons_boxscores(
    seasons: list[str],
    *,
    as_of: date | None = None,
    season_types: tuple[int, ...] = DEFAULT_SEASON_TYPES,
    workers: int = DEFAULT_WORKERS,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    cache_dir: Path | None = None,
    get=None,
    filter_nba_teams: bool = True,
    max_games: int | None = None,
) -> tuple[list[dict], dict]:
    """Fetch and parse completed ESPN box scores for all requested NBA seasons."""
    client = PoliteEspnClient(
        min_interval=min_interval,
        cache_dir=cache_dir,
        get=get,
    )
    today_us = datetime.now(US_EASTERN).date()
    effective_as_of = as_of or today_us

    # Step 1: Discover all completed game events across calendar days
    event_tasks: list[tuple[str, str, str, str]] = []  # (season, season_type, game_date, event_id)
    seen_event_ids: set[str] = set()
    scoreboard_days = 0
    scoreboard_errors = 0

    day_queries: list[tuple[str, date]] = []
    for season in seasons:
        start_d, end_d = season_date_bounds(season, as_of=effective_as_of)
        cur = start_d
        while cur <= end_d:
            day_queries.append((season, cur))
            cur += timedelta(days=1)

    def _fetch_day(item: tuple[str, date]) -> tuple[str, date, list[dict]]:
        season_label, day = item
        expected_year = int(season_label[:4]) + 1
        url = f"{ESPN_SITE}/scoreboard?dates={day:%Y%m%d}&limit=50"
        # Only disk-cache closed days (strictly before today US Eastern)
        ck = f"scoreboard:{day.isoformat()}" if day < today_us else None
        payload = client.get_json(url, cache_key=ck)
        stubs = parse_scoreboard_events(
            payload,
            season_types=season_types,
            expected_season_year=expected_year,
            filter_nba_teams=filter_nba_teams,
        )
        return season_label, day, stubs

    pool_workers = max(1, int(workers)) if get is None else 1
    with ThreadPoolExecutor(max_workers=pool_workers) as pool:
        futures = [pool.submit(_fetch_day, dq) for dq in day_queries]
        for fut in as_completed(futures):
            scoreboard_days += 1
            try:
                season_label, day, stubs = fut.result()
            except Exception as exc:  # noqa: BLE001
                scoreboard_errors += 1
                print(f"[warn] scoreboard fetch failed: {exc}", file=sys.stderr)
                continue
            for stub in stubs:
                eid = stub["event_id"]
                if eid in seen_event_ids:
                    continue
                seen_event_ids.add(eid)
                gdate = stub.get("game_date") or day.isoformat()
                event_tasks.append((season_label, stub["season_type"], gdate, eid))

    event_tasks.sort(key=lambda t: (t[0], t[2], t[3]))
    if max_games is not None and max_games > 0:
        event_tasks = event_tasks[:max_games]

    # Step 2: Fetch and parse per-game box-score summaries
    games: list[dict] = []
    summary_errors = 0
    summary_skipped = 0

    def _fetch_game(item: tuple[str, str, str, str]) -> dict | None:
        season_label, s_type, gdate, eid = item
        url = f"{ESPN_SITE}/summary?event={eid}"
        payload = client.get_json(url, cache_key=f"summary:{eid}")
        return parse_boxscore_summary(
            payload,
            event_id=eid,
            game_date=gdate,
            season=season_label,
            season_type=s_type,
            filter_nba_teams=filter_nba_teams,
        )

    with ThreadPoolExecutor(max_workers=pool_workers) as pool:
        futures = [pool.submit(_fetch_game, task) for task in event_tasks]
        for fut in as_completed(futures):
            try:
                parsed = fut.result()
            except Exception as exc:  # noqa: BLE001
                summary_errors += 1
                print(f"[warn] summary fetch failed: {exc}", file=sys.stderr)
                continue
            if parsed is None:
                summary_skipped += 1
            else:
                games.append(parsed)

    games.sort(key=lambda g: (g["season"], g["game_date"], g["event_id"]))
    fetch_stats = {
        "scoreboard_days": scoreboard_days,
        "scoreboard_errors": scoreboard_errors,
        "events_discovered": len(event_tasks),
        "games_parsed": len(games),
        "summary_skipped": summary_skipped,
        "summary_errors": summary_errors,
        "network_calls": client.network_calls,
        "cache_hits": client.cache_hits,
    }
    return games, fetch_stats


def summarize_context_rows(
    rows: list[dict],
    *,
    seasons: list[str],
    as_of: str,
    fetch_stats: dict | None = None,
    sample_limit: int = 5,
) -> dict:
    """Build a compact metadata + QA + sample-row summary dict."""
    total = len(rows)

    def _rate(count: int) -> float:
        return round(count / total, 4) if total else 0.0

    by_season: dict[str, dict] = {}
    for s in seasons:
        s_rows = [r for r in rows if r["season"] == s]
        by_season[s] = {
            "rows": len(s_rows),
            "games": len({r["event_id"] for r in s_rows}),
            "players": len({r["player_key"] for r in s_rows}),
            "date_min": min((r["game_date"] for r in s_rows), default=None),
            "date_max": max((r["game_date"] for r in s_rows), default=None),
        }

    counts = {
        "min_spike_ge_25pct": sum(1 for r in rows if r["min_spike_ge_25pct"]),
        "min_drop_le_25pct": sum(1 for r in rows if r["min_drop_le_25pct"]),
        "min_outlier_25pct": sum(1 for r in rows if r["min_outlier_25pct"]),
        "foul_trouble_ge5": sum(1 for r in rows if r["foul_trouble_ge5"]),
        "blowout_ge20": sum(1 for r in rows if r["blowout_ge20"]),
        "return_from_injury": sum(1 for r in rows if r["return_from_injury"]),
        "return_from_injury_confirmed": sum(1 for r in rows if r["return_from_injury_confirmed"]),
        "return_from_injury_inferred": sum(1 for r in rows if r["return_from_injury_inferred"]),
        "role_changed": sum(1 for r in rows if r["role_changed"]),
        "bench_to_starter": sum(1 for r in rows if r["role_switch"] == "bench_to_starter"),
        "starter_to_bench": sum(1 for r in rows if r["role_switch"] == "starter_to_bench"),
    }

    # Pick diverse sample rows (prefer rows with context tags triggered, newest first)
    tagged = [r for r in reversed(rows) if r.get("context_tags")]
    pool = tagged if len(tagged) >= sample_limit else list(reversed(rows))
    sample_fields = (
        "season", "game_date", "team", "opponent", "player_name",
        "starter", "minutes", "prior_l10_min_avg", "min_pct_vs_l10",
        "fouls", "plus_minus", "score_margin", "return_from_injury_source",
        "role_switch", "context_summary_zh",
    )
    samples = [{k: r.get(k) for k in sample_fields} for r in pool[:sample_limit]]

    return {
        "schema_version": SCHEMA_VERSION,
        "scoring_status": SCORING_STATUS,
        "source": DATA_SOURCE,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "as_of": as_of,
        "seasons": seasons,
        "total_rows": total,
        "unique_games": len({r["event_id"] for r in rows}),
        "unique_players": len({r["player_key"] for r in rows}),
        "date_min": min((r["game_date"] for r in rows), default=None),
        "date_max": max((r["game_date"] for r in rows), default=None),
        "by_season": by_season,
        "feature_counts": counts,
        "feature_rates": {k: _rate(v) for k, v in counts.items()},
        "fetch_stats": fetch_stats or {},
        "sample_rows": samples,
    }


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def write_context_outputs(
    rows: list[dict],
    output_dir: Path,
    *,
    seasons: list[str],
    as_of: str,
    fetch_stats: dict | None = None,
    parquet_name: str = "boxscore_context.parquet",
    summary_name: str = "boxscore_context_summary.json",
) -> tuple[Path, Path, dict]:
    """Write Parquet dataset and companion JSON summary atomically."""
    import pandas as pd

    out_dir = Path(output_dir).expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    parquet_path = out_dir / parquet_name
    summary_path = out_dir / summary_name

    df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
    tmp_parquet = parquet_path.with_name(f".{parquet_path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        df.to_parquet(tmp_parquet, index=False)
        os.replace(tmp_parquet, parquet_path)
    finally:
        if tmp_parquet.exists():
            try:
                tmp_parquet.unlink()
            except OSError:
                pass

    summary = summarize_context_rows(
        rows,
        seasons=seasons,
        as_of=as_of,
        fetch_stats=fetch_stats,
    )
    summary["parquet_path"] = str(parquet_path)
    summary["parquet_bytes"] = parquet_path.stat().st_size
    _atomic_write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    return parquet_path, summary_path, summary


def default_local_output_dir() -> Path:
    """Resolve ~/WongChoiData/Wong Choi NBA Analysis/research/boxscore_context/."""
    for root in Path(__file__).resolve().parents:
        module = root / "wongchoi_paths.py"
        if module.is_file():
            if str(root) not in sys.path:
                sys.path.insert(0, str(root))
            import wongchoi_paths
            return Path(wongchoi_paths.NBA_ANALYSIS) / "research" / "boxscore_context"
        if (root / ".agents" / "skills" / "nba" / "research").is_dir():
            raise FileNotFoundError(f"Missing repository path configuration: {module}")
    return Path.home() / "WongChoiData" / "Wong Choi NBA Analysis" / "research" / "boxscore_context"


def default_compute_output_dir() -> Path:
    if Path("/content").is_dir():
        return Path("/content")
    return default_local_output_dir()


def find_colab_cli() -> str:
    found = shutil.which("colab")
    if found:
        return found
    candidate = Path.home() / ".local" / "bin" / "colab"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return str(candidate)
    raise FileNotFoundError("colab CLI not found in PATH or ~/.local/bin/colab")


def parse_colab_usage(text: str) -> dict | None:
    """Parse remaining Compute Units balance from `colab usage` output."""
    if not text:
        return None
    patterns = (
        r"(?:balance|remaining|available)[^0-9]*([0-9]+(?:\.[0-9]+)?)",
        r"([0-9]+(?:\.[0-9]+)?)\s*(?:compute units|cu)\b",
    )
    for pat in patterns:
        match = re.search(pat, text, re.IGNORECASE)
        if match:
            try:
                return {"balance": float(match.group(1)), "raw": text.strip()[:300]}
            except ValueError:
                continue
    return None


def read_colab_usage(colab_bin: str, runner=None) -> dict | None:
    call = runner or subprocess.run
    try:
        proc = call([colab_bin, "usage"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return parse_colab_usage((proc.stdout or "") + "\n" + (proc.stderr or ""))


def run_on_colab(
    *,
    seasons: list[str],
    as_of: str,
    local_output_dir: Path,
    timeout: int = DEFAULT_COLAB_TIMEOUT,
    workers: int = DEFAULT_WORKERS,
    min_interval: float = DEFAULT_MIN_INTERVAL,
    max_games: int | None = None,
    dry_run: bool = False,
    runner=None,
) -> dict:
    """Launch a disposable CPU Colab runtime, build Parquet on Colab, download, and stop."""
    colab_bin = "colab" if (dry_run or runner is not None) else find_colab_cli()
    session = f"wc-nba-box-{uuid.uuid4().hex[:10]}"
    script_path = Path(__file__).resolve()
    out_dir = Path(local_output_dir).expanduser()
    local_parquet = out_dir / "boxscore_context.parquet"
    local_summary = out_dir / "boxscore_context_summary.json"
    remote_script = "/content/colab_boxscore_context.py"
    remote_out = "/content/out"
    remote_parquet = f"{remote_out}/boxscore_context.parquet"
    remote_summary = f"{remote_out}/boxscore_context_summary.json"

    remote_argv = [
        "--seasons", ",".join(seasons),
        "--as-of", as_of,
        "--output-dir", remote_out,
        "--cache-dir", "/content/espn_cache",
        "--workers", str(workers),
        "--min-interval", str(min_interval),
    ]
    if max_games is not None:
        remote_argv.extend(["--max-games", str(max_games)])

    with tempfile.TemporaryDirectory(prefix="wc-nba-colab-") as tmp:
        tmp_dir = Path(tmp)
        wrapper = tmp_dir / "run_boxscore_context.py"
        wrapper.write_text(
            "import runpy, sys\n"
            f"sys.argv = [{remote_script!r}] + {remote_argv!r}\n"
            f"runpy.run_path({remote_script!r}, run_name='__main__')\n",
            encoding="utf-8",
        )
        tmp_parquet = tmp_dir / "boxscore_context.parquet"
        tmp_summary = tmp_dir / "boxscore_context_summary.json"

        commands = [
            [colab_bin, "new", "-s", session],
            [colab_bin, "upload", "-s", session, str(script_path), remote_script],
            [colab_bin, "exec", "-s", session, "-f", str(wrapper), "--timeout", str(timeout)],
            [colab_bin, "download", "-s", session, remote_parquet, str(tmp_parquet)],
            [colab_bin, "download", "-s", session, remote_summary, str(tmp_summary)],
        ]
        stop_cmd = [colab_bin, "stop", "-s", session]

        if dry_run:
            return {
                "dry_run": True,
                "session": session,
                "local_output_dir": str(out_dir),
                "commands": [" ".join(c) for c in commands + [stop_cmd]],
            }

        call = runner or subprocess.run
        cu_before = read_colab_usage(colab_bin, runner=call)
        started = time.time()
        error: str | None = None
        stop_error: str | None = None
        exec_stdout = ""
        try:
            for cmd in commands:
                cmd_timeout = timeout + 60 if cmd[1] == "exec" else 180
                proc = call(cmd, capture_output=True, text=True, timeout=cmd_timeout)
                if cmd[1] == "exec":
                    exec_stdout = proc.stdout or ""
                if proc.returncode != 0:
                    detail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-600:]
                    raise RuntimeError(f"colab {cmd[1]} failed (rc={proc.returncode}): {detail}")
            out_dir.mkdir(parents=True, exist_ok=True)
            for src, dst in ((tmp_parquet, local_parquet), (tmp_summary, local_summary)):
                staged = dst.with_name(f".{dst.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
                try:
                    shutil.copy2(src, staged)
                    os.replace(staged, dst)
                finally:
                    if staged.exists():
                        try:
                            staged.unlink()
                        except OSError:
                            pass
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            error = str(exc)
        finally:
            try:
                stop_proc = call(stop_cmd, capture_output=True, text=True, timeout=60)
                if stop_proc.returncode != 0:
                    stop_error = (stop_proc.stderr or stop_proc.stdout or "stop failed").strip()[-300:]
            except (OSError, subprocess.SubprocessError) as exc:
                stop_error = f"{type(exc).__name__}: {exc}"

        cu_after = read_colab_usage(colab_bin, runner=call)
        cu_used = None
        if cu_before and cu_after:
            cu_used = round(max(0.0, cu_before["balance"] - cu_after["balance"]), 4)

        summary_data = None
        if error is None and local_summary.is_file():
            try:
                summary_data = json.loads(local_summary.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                summary_data = None

        result = {
            "ok": error is None and stop_error is None,
            "session": session,
            "seconds": round(time.time() - started, 1),
            "cu_before": cu_before["balance"] if cu_before else None,
            "cu_after": cu_after["balance"] if cu_after else None,
            "cu_used": cu_used,
            "parquet_path": str(local_parquet) if local_parquet.is_file() else None,
            "summary_path": str(local_summary) if local_summary.is_file() else None,
            "summary": summary_data,
            "error": error,
            "stop_error": stop_error,
            "exec_stdout_tail": exec_stdout[-800:] if exec_stdout else "",
        }
        return result


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build NBA ESPN public box-score context dataset (research / display only; 未入分)."
    )
    parser.add_argument(
        "--seasons",
        default="",
        help="Comma-separated NBA seasons, e.g. '2025-26,2026-27' (default: previous + current season).",
    )
    parser.add_argument(
        "--as-of",
        default="",
        help="US Eastern cutoff date YYYY-MM-DD (default: today US Eastern).",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Directory for boxscore_context.parquet and summary JSON.",
    )
    parser.add_argument(
        "--cache-dir",
        default="",
        help="Optional disk cache directory for raw ESPN JSON responses.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help=f"Concurrent ESPN HTTP workers (default: {DEFAULT_WORKERS}).",
    )
    parser.add_argument(
        "--min-interval",
        type=float,
        default=DEFAULT_MIN_INTERVAL,
        help=f"Minimum seconds between ESPN HTTP calls (default: {DEFAULT_MIN_INTERVAL}).",
    )
    parser.add_argument(
        "--max-games",
        type=int,
        default=None,
        help="Optional cap on number of games fetched (useful for smoke runs).",
    )
    parser.add_argument(
        "--colab",
        action="store_true",
        help="Launch on a disposable Google Colab CPU runtime, download Parquet locally, and stop.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_COLAB_TIMEOUT,
        help=f"Colab exec timeout in seconds (default: {DEFAULT_COLAB_TIMEOUT}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="With --colab, print planned colab commands without executing.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    as_of_date = date.fromisoformat(args.as_of) if args.as_of else datetime.now(US_EASTERN).date()
    seasons = (
        [s.strip() for s in args.seasons.split(",") if s.strip()]
        if args.seasons
        else default_seasons(as_of_date)
    )

    if args.colab:
        out_dir = Path(args.output_dir).expanduser() if args.output_dir else default_local_output_dir()
        result = run_on_colab(
            seasons=seasons,
            as_of=as_of_date.isoformat(),
            local_output_dir=out_dir,
            timeout=args.timeout,
            workers=args.workers,
            min_interval=args.min_interval,
            max_games=args.max_games,
            dry_run=args.dry_run,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("dry_run") or result.get("ok") else 1

    out_dir = Path(args.output_dir).expanduser() if args.output_dir else default_compute_output_dir()
    cache_dir = Path(args.cache_dir).expanduser() if args.cache_dir else (
        Path("/content/espn_cache") if Path("/content").is_dir() else None
    )

    games, fetch_stats = fetch_seasons_boxscores(
        seasons,
        as_of=as_of_date,
        workers=args.workers,
        min_interval=args.min_interval,
        cache_dir=cache_dir,
        max_games=args.max_games,
    )
    rows = build_player_game_context(games)
    _, _, summary = write_context_outputs(
        rows,
        out_dir,
        seasons=seasons,
        as_of=as_of_date.isoformat(),
        fetch_stats=fetch_stats,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
