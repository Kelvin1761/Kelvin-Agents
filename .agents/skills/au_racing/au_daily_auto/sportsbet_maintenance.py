"""Sportsbet maintenance time parsing and best-effort alert deduplication."""
from __future__ import annotations

import fcntl
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

STATE = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT", Path.home() / "WongChoiData" / "WongChoiControl")) / "au-sportsbet-maintenance.json"
SYDNEY = ZoneInfo("Australia/Sydney")


def sportsbet_maintenance(response) -> datetime | None:
    if response.status_code != 503:
        return None
    try:
        body = response.json()
        raw = body.get("releaseEndTime") if isinstance(body, dict) else None
        if not isinstance(raw, str) or not re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d", raw):
            return None
        value = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
        if value.tzinfo is not None:
            return value.astimezone(SYDNEY)
        # Round trip both folds: reject nonexistent and ambiguous wall times.
        candidates = [value.replace(tzinfo=SYDNEY, fold=fold) for fold in (0, 1)]
        valid = [v for v in candidates if v.astimezone(timezone.utc).astimezone(SYDNEY).replace(tzinfo=None) == value]
        if not valid or len({v.utcoffset() for v in valid}) != 1:
            logging.warning("Sportsbet maintenance: invalid or ambiguous Sydney time %s", raw)
            return None
        logging.warning("Sportsbet maintenance: no offset in %s; assuming Australia/Sydney", raw)
        return valid[0]
    except (ValueError, TypeError, AttributeError):
        return None


def retry_time(until: datetime) -> datetime:
    return (until.astimezone(timezone.utc) + timedelta(minutes=15)).astimezone(SYDNEY)



def notify_once(until: datetime, notify) -> None:
    """Serialize alert deduplication; corrupt/unavailable state never stops a run."""
    key = until.astimezone(timezone.utc).isoformat()
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        with STATE.with_suffix(".lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                data = json.loads(STATE.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or not isinstance(data.get("notified", []), list):
                    data = {}
            except (OSError, ValueError, TypeError):
                data = {}
            now = datetime.now(timezone.utc)
            notified_at = data.get("notified_at")
            if not isinstance(notified_at, dict):
                notified_at = {}
            recent = {}
            for old_key, value in notified_at.items():
                try:
                    if now.timestamp() - datetime.fromisoformat(value).timestamp() < 3 * 86400:
                        recent[old_key] = value
                except (ValueError, TypeError, OverflowError):
                    continue
            # Read old state too, including offset representations of the same instant.
            for old_key in data.get("notified", []):
                try:
                    parsed = datetime.fromisoformat(old_key)
                    sent = datetime.fromisoformat(notified_at.get(old_key, old_key))
                    if (parsed.tzinfo and sent.tzinfo and now.timestamp() - sent.timestamp() < 3 * 86400
                            and parsed.astimezone(timezone.utc).isoformat() == key):
                        return
                except (ValueError, TypeError):
                    continue
            if key in recent:
                return
            if notify(f"Sportsbet 維護至 {until.astimezone(SYDNEY):%H:%M}，之後自動重試"):
                recent[key] = now.isoformat()
                tmp = STATE.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_text(json.dumps({"notified_at": recent}, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, STATE)
    except (OSError, ValueError, TypeError) as exc:
        logging.warning("Sportsbet maintenance notification state unavailable: %s", exc)
