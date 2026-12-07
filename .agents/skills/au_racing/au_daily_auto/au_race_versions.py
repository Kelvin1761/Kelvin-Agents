"""Local candidate index and conditional race pointers; not a publication authority.

Callers must supply an authoritative start time and expected previous ID. The
future remote publisher must enforce the same conditions using its own clock.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wongchoi_paths import prediction_snapshot_dir


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware clock required")
    return value.astimezone(timezone.utc)


def resolve_snapshot(meeting_dir: Path, snapshot_name: str, manifest_sha: str) -> Path:
    if not snapshot_name or Path(snapshot_name).name != snapshot_name:
        raise ValueError("invalid snapshot name")
    snapshot = prediction_snapshot_dir(Path(meeting_dir), "_prediction_snapshots") / snapshot_name
    actual = hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest()
    if actual != manifest_sha:
        raise ValueError("manifest SHA mismatch")
    return snapshot


class RaceVersions:
    def __init__(self, path: Path):
        self.path = str(path)
        with self._connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS candidates (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    snapshot_name TEXT NOT NULL, manifest_sha TEXT NOT NULL, captured_at TEXT NOT NULL,
                    PRIMARY KEY (meeting, race, prediction_id));
                CREATE TABLE IF NOT EXISTS published (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    PRIMARY KEY (meeting, race));
            ''')

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def write_candidate(self, meeting_dir: Path, race: int, prediction_id: str,
                        snapshot_name: str, manifest_sha: str, captured_at: datetime):
        meeting_dir = Path(meeting_dir)
        if not prediction_id or not isinstance(race, int) or isinstance(race, bool) or race < 1:
            raise ValueError("race and prediction ID required")
        snapshot = resolve_snapshot(meeting_dir, snapshot_name, manifest_sha)
        manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
        if manifest.get("domain") != "au" or manifest.get("event_id") != meeting_dir.name:
            raise ValueError("manifest meeting mismatch")
        if f"Race_{race}_Logic.json" not in {item['name'] for item in manifest['files']}:
            raise ValueError("race absent from manifest")
        clock = _utc(captured_at).isoformat()
        if _utc(datetime.fromisoformat(manifest['created_at'])).isoformat() != clock:
            raise ValueError("candidate clock differs from manifest")
        values = (meeting_dir.name, race, prediction_id, snapshot_name, manifest_sha, clock)
        with self._connect() as db:
            db.execute("INSERT OR IGNORE INTO candidates VALUES (?, ?, ?, ?, ?, ?)", values)
            row = db.execute("SELECT * FROM candidates WHERE meeting=? AND race=? AND prediction_id=?", values[:3]).fetchone()
            if tuple(row) != values:
                raise ValueError("prediction ID already identifies different evidence")
        return dict(row)

    def get_published(self, meeting: str, race: int):
        with self._connect() as db:
            row = db.execute('''SELECT c.* FROM published p JOIN candidates c
                ON c.meeting=p.meeting AND c.race=p.race AND c.prediction_id=p.prediction_id
                WHERE p.meeting=? AND p.race=?''', (meeting, race)).fetchone()
            return dict(row) if row else None

    def publish(self, meeting: str, race: int, prediction_id: str, *, expected_id: str | None,
                start_at: datetime, now: datetime):
        now, start = _utc(now), _utc(start_at)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            candidate = db.execute("SELECT * FROM candidates WHERE meeting=? AND race=? AND prediction_id=?",
                                   (meeting, race, prediction_id)).fetchone()
            if candidate is None:
                raise ValueError("candidate missing")
            current = db.execute('''SELECT c.* FROM published p JOIN candidates c
                ON c.meeting=p.meeting AND c.race=p.race AND c.prediction_id=p.prediction_id
                WHERE p.meeting=? AND p.race=?''', (meeting, race)).fetchone()
            if current and current['prediction_id'] == prediction_id:
                return dict(current)
            if now >= start - timedelta(seconds=120):
                raise ValueError("race publication deadline passed")
            if (current['prediction_id'] if current else None) != expected_id:
                raise ValueError("stale previous version")
            if current and candidate['captured_at'] <= current['captured_at']:
                raise ValueError("candidate is not newer")
            db.execute("INSERT OR REPLACE INTO published VALUES (?, ?, ?)", (meeting, race, prediction_id))
            return dict(candidate)
