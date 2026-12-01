"""Read committed AU Formguide observations at a caller-specified cutoff.

This module is deliberately independent of live scoring.  Rows are observations,
not deduplicated races: downstream consumers must resolve conflicting values using
only the returned observations.
"""
from datetime import date, datetime, time, timezone
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo


def replay_cutoff(target_date):
    """Sydney midnight at the start of the target race day, in UTC."""
    day = date.fromisoformat(target_date)
    return datetime.combine(day, time.min, ZoneInfo("Australia/Sydney")).astimezone(timezone.utc)


def first_seen_query(db_path, target_date, cutoff_utc, *, horse=None, key=None):
    """Return observations visible by cutoff for races strictly before target_date.

    key, if supplied, is (track, race_date, race_number, distance). Cutoffs must
    be timezone-aware. Open read-only so a missing database cannot be created.
    """
    date.fromisoformat(target_date)
    if cutoff_utc.tzinfo is None or cutoff_utc.utcoffset() is None:
        raise ValueError("cutoff must be timezone-aware")
    cutoff = cutoff_utc.astimezone(timezone.utc).isoformat(timespec="microseconds")
    sql = ("SELECT h.*, v.observed_at_utc, v.meeting_date, v.venue, "
           "v.race_number AS source_race_number, v.sha256, v.content "
           "FROM formguide_history h JOIN formguide_versions v ON v.id=h.version_id "
           "WHERE h.race_date < ? AND utc_timestamp(v.observed_at_utc) <= ?")
    params = [target_date, cutoff]
    if horse is not None:
        sql += " AND h.horse = ?"
        params.append(horse)
    if key is not None:
        if len(key) != 4:
            raise ValueError("key must have four fields")
        sql += " AND h.track = ? AND h.race_date = ? AND h.race_number = ? AND h.distance = ?"
        params.extend(str(value) for value in key)
    sql += " ORDER BY utc_timestamp(v.observed_at_utc), v.id, h.ordinal"
    with sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True) as db:
        def utc_timestamp(value):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("stored timestamp must be timezone-aware")
            return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")

        db.create_function("utc_timestamp", 1, utc_timestamp, deterministic=True)
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute(sql, params)]
