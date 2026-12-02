"""Append-only snapshots of the Formguide versions produced by the extractor."""
import hashlib
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import wongchoi_paths  # noqa: E402

DB_NAME = "AU_Formguide_First_Seen.sqlite"


def record_formguide(path, content, meeting_date, venue, race_no, runs):
    """Commit one complete source version and its written history atomically."""
    digest = hashlib.sha256(content).hexdigest()
    history_digest = hashlib.sha256(json.dumps(runs, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    observed = datetime.now(timezone.utc).isoformat()
    root = Path(wongchoi_paths.AU_RACING)
    root.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(root / DB_NAME, timeout=10) as db:
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("""CREATE TABLE IF NOT EXISTS formguide_versions (
            id INTEGER PRIMARY KEY, meeting_date TEXT NOT NULL, venue TEXT NOT NULL,
            race_number TEXT NOT NULL, source_file TEXT NOT NULL,
            sha256 TEXT NOT NULL, history_sha256 TEXT NOT NULL,
            observed_at_utc TEXT NOT NULL, content BLOB NOT NULL,
            provenance TEXT NOT NULL DEFAULT 'captured',
            UNIQUE(meeting_date, venue, race_number, sha256, history_sha256))""")
        columns = {row[1] for row in db.execute("PRAGMA table_info(formguide_versions)")}
        if "provenance" not in columns:
            db.execute("ALTER TABLE formguide_versions ADD COLUMN provenance TEXT NOT NULL DEFAULT 'captured'")
        db.execute("""CREATE TABLE IF NOT EXISTS formguide_history (
            version_id INTEGER NOT NULL REFERENCES formguide_versions(id),
            ordinal INTEGER NOT NULL, track TEXT, race_date TEXT, race_number TEXT,
            distance TEXT, horse TEXT, winning_time TEXT, margin TEXT, going TEXT,
            race_class TEXT, PRIMARY KEY(version_id, ordinal))""")
        with db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO formguide_versions "
                "(meeting_date, venue, race_number, source_file, sha256, history_sha256, observed_at_utc, content) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (meeting_date, venue, str(race_no), str(Path(path).resolve()),
                 digest, history_digest, observed, content),
            )
            if cursor.rowcount == 0:
                return
            db.executemany(
                "INSERT INTO formguide_history VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(cursor.lastrowid, i, *row) for i, row in enumerate(runs)],
            )
