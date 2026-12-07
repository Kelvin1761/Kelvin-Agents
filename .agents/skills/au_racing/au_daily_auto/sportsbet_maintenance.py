"""Parse Sportsbet maintenance deadlines."""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

SYDNEY = ZoneInfo("Australia/Sydney")


def sportsbet_maintenance(response, *, now: datetime | None = None) -> datetime | None:
    if response.status_code != 503:
        return None
    try:
        body = response.json()
        raw = body.get("releaseEndTime") if isinstance(body, dict) else None
        if not isinstance(raw, str) or not re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d", raw):
            return None
        value = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
        if value.tzinfo is not None:
            value = value.astimezone(SYDNEY)
            return _validated(value, now)
        # Round trip both folds: reject nonexistent and ambiguous wall times.
        candidates = [value.replace(tzinfo=SYDNEY, fold=fold) for fold in (0, 1)]
        valid = [v for v in candidates if v.astimezone(timezone.utc).astimezone(SYDNEY).replace(tzinfo=None) == value]
        if not valid or len({v.utcoffset() for v in valid}) != 1:
            logging.warning("Sportsbet maintenance: invalid or ambiguous Sydney time %s", raw)
            return None
        logging.warning("Sportsbet maintenance: no offset in %s; assuming Australia/Sydney", raw)
        return _validated(valid[0], now)
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def _validated(value: datetime, now: datetime | None) -> datetime | None:
    now = now or datetime.now(timezone.utc)
    seconds = value.timestamp() - now.timestamp()
    retry_time(value)  # Ensure even the deferred time is representable.
    return value if -6 * 3600 <= seconds <= 48 * 3600 else None


def retry_time(until: datetime) -> datetime:
    return (until.astimezone(timezone.utc) + timedelta(minutes=15)).astimezone(SYDNEY)
