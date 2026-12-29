#!/usr/bin/env python3
"""Shared NBA schedule/date and team-tag normalization helpers."""
from __future__ import annotations

import json
import sys
from datetime import date, datetime, timedelta
from http.client import HTTPException
from urllib import request
from urllib.error import HTTPError
from zoneinfo import ZoneInfo


SYDNEY = ZoneInfo("Australia/Sydney")
ESPN_SCOREBOARD = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
)
TEAM_ALIASES = {
    "GS": "GSW",
    "NO": "NOP",
    "NY": "NYK",
    "SA": "SAS",
    "UTAH": "UTA",
    "WSH": "WAS",
}


def canonical_team_abbr(value: object) -> str:
    abbreviation = str(value or "").strip().upper()
    return TEAM_ALIASES.get(abbreviation, abbreviation)


def canonical_game_tag(value: object) -> str:
    text = str(value or "").strip().upper().replace(" @ ", "_")
    text = text.replace("@", "_").replace(" ", "_")
    parts = [part for part in text.split("_") if part]
    if len(parts) != 2:
        return text
    return f"{canonical_team_abbr(parts[0])}_{canonical_team_abbr(parts[1])}"


def event_sydney_start(event: dict) -> datetime | None:
    raw = event.get("date")
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(SYDNEY)


def event_sydney_date(event: dict) -> date | None:
    start = event_sydney_start(event)
    return start.date() if start is not None else None


def history_cutoff_day(date_value):
    """NBA game logs use US game dates. Exclude the entire event's US day."""
    # K221：唯一定義。nba_extractor 由呢度 import（佢 import 時會註冊 atexit 印 ESPN 摘要，
    # 而且 nba_opportunities 被佢 import，反向 import 會循環），所以放喺呢個冇副作用嘅模組。
    text = str(date_value)
    parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo('Australia/Sydney'))
    return parsed.astimezone(ZoneInfo('America/New_York')).date()


def events_for_sydney_date(payload: dict, target_date: str) -> dict[str, datetime]:
    target = date.fromisoformat(target_date)
    events: dict[str, datetime] = {}
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        starts_at = event_sydney_start(event)
        if starts_at is None or starts_at.date() != target:
            continue
        competitions = event.get("competitions") or []
        if not isinstance(competitions, list) or not competitions or not isinstance(competitions[0], dict):
            continue
        away = home = ""
        competitors = competitions[0].get("competitors") or []
        if not isinstance(competitors, list):
            continue
        for competitor in competitors:
            if not isinstance(competitor, dict) or not isinstance(competitor.get("team"), dict):
                continue
            team = competitor.get("team") or {}
            raw_abbreviation = team.get("abbreviation")
            abbreviation = canonical_team_abbr(raw_abbreviation) if isinstance(raw_abbreviation, str) else ""
            if competitor.get("homeAway") == "home":
                home = abbreviation
            elif competitor.get("homeAway") == "away":
                away = abbreviation
        if away and home:
            tag = f"{away}_{home}"
            current = events.get(tag)
            if current is None or starts_at < current:
                events[tag] = starts_at
    return events


def _every_event_is_another_day(payload: dict, target_date: str) -> bool:
    """每場都讀得到日期而且唔係目標日；有一場判斷唔到就 False（唔可以當冇賽事）。"""
    target = date.fromisoformat(target_date)
    days = [event_sydney_date(event) if isinstance(event, dict) else None for event in payload["events"]]
    return not payload.get("errors") and all(day is not None and day != target for day in days)


def tags_for_sydney_date(payload: dict, target_date: str) -> set[str]:
    return set(events_for_sydney_date(payload, target_date))


def load_espn_events(
    target_date: str, *, timeout: int = 10, confirm_empty: bool = False
) -> tuple[dict[str, datetime], bool]:
    """Return exact Australia/Sydney game starts and source reachability.

    ESPN indexes by US date, so two adjacent indexes are queried. Every event
    is converted from its UTC start time and retained only when its Sydney date
    exactly matches ``target_date``.

    ``confirm_empty=True`` 用嚟證明「嗰日冇波打」：有任何一場判斷唔到日期、或者
    係目標日但讀唔到隊名，都當賽程不可用。
    """
    target = date.fromisoformat(target_date)
    events: dict[str, datetime] = {}
    successful_queries = 0
    for query_date in (target - timedelta(days=1), target):
        url = f"{ESPN_SCOREBOARD}?dates={query_date:%Y%m%d}"
        try:
            req = request.Request(
                url,
                headers={
                    "User-Agent": "curl/8.7.1",
                    "Accept": "application/json",
                },
            )
            with request.urlopen(req, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            reason = f"HTTP {exc.code}" + (" rate_limit" if exc.code == 429 else "")
        except json.JSONDecodeError as exc:
            reason = f"format: invalid JSON at line {exc.lineno} column {exc.colno} ({exc.msg})"
        except UnicodeError as exc:
            reason = f"format: invalid UTF-8 ({type(exc).__name__})"
        except (OSError, HTTPException) as exc:
            reason = f"network: {type(exc).__name__}: {exc}"
        except Exception as exc:
            reason = f"unexpected: {type(exc).__name__}: {exc}"
        else:
            reason = ""
            if isinstance(payload, dict) and ("error" in payload or payload.get("errors")):
                reason = "source error in scoreboard response"
            elif not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
                reason = "format: expected an events list"
        if reason:
            print(f"ESPN scoreboard {query_date} {reason}", file=sys.stderr)
            continue
        parsed = events_for_sydney_date(payload, target_date)
        for tag, starts_at in parsed.items():
            current = events.get(tag)
            if current is None or starts_at < current:
                events[tag] = starts_at
        for index, event in enumerate(payload["events"]):
            day = event_sydney_date(event) if isinstance(event, dict) else None
            if day is None:
                reason = f"format: event[{index}] missing or invalid date"
                break
            if day == target and not events_for_sydney_date({"events": [event]}, target_date):
                reason = f"format: event[{index}] missing team pairing"
                break
        if reason:
            print(f"ESPN scoreboard {query_date} {reason}", file=sys.stderr)
            continue
        if confirm_empty and not _every_event_is_another_day(payload, target_date):
            print(f"ESPN scoreboard {query_date} target day {target} has games", file=sys.stderr)
            continue
        successful_queries += 1
    return events, successful_queries == 2


def load_espn_schedule(target_date: str, *, timeout: int = 10) -> tuple[set[str], bool]:
    """Backward-compatible tag-only schedule view."""
    events, reachable = load_espn_events(target_date, timeout=timeout)
    return set(events), reachable
