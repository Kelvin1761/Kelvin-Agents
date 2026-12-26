"""Read committed AU Formguide observations at a caller-specified cutoff.

This module is deliberately independent of live scoring.  Rows are observations,
not deduplicated races: downstream consumers must resolve conflicting values using
only the returned observations. History absent from the store has an unknown
visibility time and is excluded from replay, including before capture began on
2026-12-01. Live scoring continues to use its current data; this module does not
provide or alter live inputs.
"""
from datetime import date, datetime, time, timezone
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo


def replay_cutoff(target_date):
    """Sydney midnight at the start of the target race day, in UTC."""
    day = date.fromisoformat(target_date)
    return datetime.combine(day, time.min, ZoneInfo("Australia/Sydney")).astimezone(timezone.utc)


def normalize_race_date(value):
    """Return an ISO calendar date, or None if the source is unparseable."""
    value = str(value or "").strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def require_iso_date(value):
    """Target dates in any accepted format → ISO（Sol 2026-12-02：`20261101` 唔可以用原字串比較）。"""
    normalized = normalize_race_date(value)
    if normalized is None:
        raise ValueError(f"invalid target date: {value!r}")
    return normalized


def first_seen_query(db_path, target_date, cutoff_utc, *, horse=None, key=None, audit=None):
    """Return observations visible by cutoff for races strictly before target_date.

    key, if supplied, is (track, race_date, race_number, distance). Cutoffs must
    be timezone-aware. Open read-only so a missing database cannot be created.
    """
    target_date = require_iso_date(target_date)
    if cutoff_utc.tzinfo is None or cutoff_utc.utcoffset() is None:
        raise ValueError("cutoff must be timezone-aware")
    cutoff = cutoff_utc.astimezone(timezone.utc).isoformat(timespec="microseconds")
    sql = ("SELECT h.*, v.observed_at_utc, v.meeting_date, v.venue, "
           "v.race_number AS source_race_number, v.sha256 "
           "FROM formguide_history h JOIN formguide_versions v ON v.id=h.version_id "
           "WHERE utc_timestamp(v.observed_at_utc) <= ?")
    params = [cutoff]
    if horse is not None:
        sql += " AND normalized_horse(h.horse) = ?"
        params.append(str(horse).strip().casefold())
    if key is not None:
        if len(key) != 4:
            raise ValueError("key must have four fields")
        from claw_sportsbet_form import clean_run_track
        sql += " AND normalized_track(h.track) = ? AND h.race_number = ? AND h.distance = ?"
        params.extend((clean_run_track(str(key[0])).strip().casefold(), str(key[2]), str(key[3])))
    sql += " ORDER BY utc_timestamp(v.observed_at_utc), v.id, h.ordinal"
    with sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True) as db:
        def utc_timestamp(value):
            parsed = datetime.fromisoformat(value)
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise ValueError("stored timestamp must be timezone-aware")
            return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")

        db.create_function("utc_timestamp", 1, utc_timestamp, deterministic=True)
        db.create_function("normalized_horse", 1, lambda value: str(value or "").strip().casefold(), deterministic=True)
        if key is not None:
            db.create_function("normalized_track", 1, lambda value: clean_run_track(str(value or "")).strip().casefold(), deterministic=True)
        db.row_factory = sqlite3.Row
        result = []
        contents = {}
        for record in db.execute(sql, params):
            row = dict(record)
            normalized = normalize_race_date(row["race_date"])
            if normalized is None:
                if audit is not None:
                    audit["invalid_date_rows"] += 1
                continue
            if normalized >= target_date or (key is not None and normalized != normalize_race_date(key[1])):
                continue
            version_id = row["version_id"]
            if version_id not in contents:
                contents[version_id] = db.execute(
                    "SELECT content FROM formguide_versions WHERE id = ?", (version_id,)
                ).fetchone()[0]
            row["content"] = contents[version_id]
            result.append(row)
        return result


def target_formguide_version(db_path, meeting_date, venue, race_number, cutoff_utc):
    """Return the latest committed source version visible at cutoff, or None.

    The caller can use ``cache_key`` for derived data; it includes both the
    precise UTC cutoff and the immutable database version ID and content hashes.
    """
    date.fromisoformat(meeting_date)
    if cutoff_utc.tzinfo is None or cutoff_utc.utcoffset() is None:
        raise ValueError("cutoff must be timezone-aware")
    cutoff = cutoff_utc.astimezone(timezone.utc)
    with sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(
            "SELECT * FROM formguide_versions WHERE meeting_date = ? AND venue = ? AND race_number = ?",
            (meeting_date, venue, str(race_number)),
        )
        visible = []
        for row in rows:
            observed = datetime.fromisoformat(row["observed_at_utc"])
            if observed.tzinfo is None or observed.utcoffset() is None:
                raise ValueError("stored timestamp must be timezone-aware")
            observed = observed.astimezone(timezone.utc)
            if observed <= cutoff:
                visible.append((observed, row["id"], dict(row)))
        if not visible:
            return None
        _, _, result = max(visible, key=lambda item: (item[0], item[1]))
        result["cache_key"] = (str(Path(db_path).resolve()), meeting_date, venue,
                               str(race_number), cutoff.isoformat(timespec="microseconds"),
                               result["id"], result["sha256"], result.get("history_sha256"))
        return result
