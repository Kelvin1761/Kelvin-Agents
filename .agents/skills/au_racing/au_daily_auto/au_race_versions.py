"""Local candidate index and conditional race pointers; not a publication authority.

Callers must supply an authoritative start time and expected previous ID. The
future remote publisher must enforce the same conditions using its own clock.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from wongchoi_paths import prediction_snapshot_dir

INDEX_PATH = Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or
                  Path.home() / "WongChoiData" / "WongChoiControl") / "au_race_versions.sqlite"


def _utc(value):
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware clock required")
    return value.astimezone(timezone.utc)


def _now_utc():
    return datetime.now(timezone.utc)


def resolve_snapshot(meeting_dir: Path, snapshot_name: str, manifest_sha: str) -> Path:
    if not snapshot_name or Path(snapshot_name).name != snapshot_name:
        raise ValueError("invalid snapshot name")
    snapshot = prediction_snapshot_dir(Path(meeting_dir), "_prediction_snapshots") / snapshot_name
    actual = hashlib.sha256((snapshot / "manifest.json").read_bytes()).hexdigest()
    if actual != manifest_sha:
        raise ValueError("manifest SHA mismatch")
    return snapshot


class RaceVersions:
    def __init__(self, path: Path, *, timeout: float = 30):
        self.path = str(path)
        self.timeout = timeout
        with self._connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS candidates (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    snapshot_name TEXT NOT NULL, manifest_sha TEXT NOT NULL, captured_at TEXT NOT NULL,
                    PRIMARY KEY (meeting, race, prediction_id));
                CREATE TABLE IF NOT EXISTS race_start_times (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    start_at TEXT NOT NULL, PRIMARY KEY (meeting, race, prediction_id));
                CREATE TABLE IF NOT EXISTS deadline_rejections (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    attempted_at TEXT NOT NULL, start_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS published (
                    meeting TEXT NOT NULL, race INTEGER NOT NULL, prediction_id TEXT NOT NULL,
                    PRIMARY KEY (meeting, race));
            ''')

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=self.timeout)
        db.row_factory = sqlite3.Row
        return db

    def write_candidate(self, meeting_dir: Path, race: int, prediction_id: str,
                        snapshot_name: str, manifest_sha: str, captured_at: datetime, *,
                        start_at: datetime | None = None):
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
            if start_at is not None:
                start = _utc(start_at).isoformat()
                db.execute("INSERT OR IGNORE INTO race_start_times VALUES (?, ?, ?, ?)", (*values[:3], start))
                existing = db.execute("SELECT start_at FROM race_start_times WHERE meeting=? AND race=? AND prediction_id=?", values[:3]).fetchone()
                if existing[0] != start:
                    raise ValueError("prediction ID already identifies different start time")
        return dict(row)

    def get_published(self, meeting: str, race: int):
        with self._connect() as db:
            row = db.execute('''SELECT c.* FROM published p JOIN candidates c
                ON c.meeting=p.meeting AND c.race=p.race AND c.prediction_id=p.prediction_id
                WHERE p.meeting=? AND p.race=?''', (meeting, race)).fetchone()
            return dict(row) if row else None

    def publish(self, meeting: str, race: int, prediction_id: str, *, expected_id: str | None,
                start_at: datetime):
        start = _utc(start_at)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            candidate = db.execute("SELECT * FROM candidates WHERE meeting=? AND race=? AND prediction_id=?",
                                   (meeting, race, prediction_id)).fetchone()
            if candidate is None:
                raise ValueError("candidate missing")
            recorded = db.execute("SELECT start_at FROM race_start_times WHERE meeting=? AND race=? AND prediction_id=?",
                                  (meeting, race, prediction_id)).fetchone()
            if not recorded or _utc(datetime.fromisoformat(recorded[0])) != start:
                raise ValueError("missing or inconsistent candidate start time")
            current = db.execute('''SELECT c.* FROM published p JOIN candidates c
                ON c.meeting=p.meeting AND c.race=p.race AND c.prediction_id=p.prediction_id
                WHERE p.meeting=? AND p.race=?''', (meeting, race)).fetchone()
            if current and current['prediction_id'] == prediction_id:
                return dict(current)
            now = _utc(_now_utc())
            if now >= start - timedelta(seconds=120):
                db.execute("INSERT INTO deadline_rejections VALUES (?, ?, ?, ?, ?)",
                           (meeting, race, prediction_id, now.isoformat(), start.isoformat()))
                db.commit()
                raise ValueError("race publication deadline passed")
            if (current['prediction_id'] if current else None) != expected_id:
                raise ValueError("stale previous version")
            if current and candidate['captured_at'] <= current['captured_at']:
                raise ValueError("candidate is not newer")
            db.execute("INSERT OR REPLACE INTO published VALUES (?, ?, ?)", (meeting, race, prediction_id))
            return dict(candidate)


def report(path: Path, day: str):
    # Read-only: a diagnostic must neither create nor migrate an index.
    date = datetime.strptime(day, "%Y-%m-%d").date()
    if date.isoformat() != day:
        raise ValueError("date must be YYYY-MM-DD")
    with sqlite3.connect(f"file:{Path(path).resolve().as_posix()}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("""SELECT c.meeting, c.race, COUNT(*) AS candidates,
            p.prediction_id AS published,
            (SELECT COUNT(*) FROM deadline_rejections d WHERE d.meeting=c.meeting
             AND d.race=c.race AND d.attempted_at >= d.start_at) AS rejected_after_start,
            (SELECT COUNT(*) FROM deadline_rejections d WHERE d.meeting=c.meeting
             AND d.race=c.race) AS rejected_deadline
            FROM candidates c LEFT JOIN published p ON p.meeting=c.meeting AND p.race=c.race
            WHERE substr(c.meeting, 1, 10)=? GROUP BY c.meeting, c.race
            ORDER BY c.meeting, c.race""", (day,)).fetchall()
        return [dict(row) for row in rows]


def main():
    parser = argparse.ArgumentParser(description="Read-only AU shadow version report")
    parser.add_argument("command", choices=["report"])
    parser.add_argument("--date", required=True)
    args = parser.parse_args()
    print(json.dumps(report(INDEX_PATH, args.date), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
