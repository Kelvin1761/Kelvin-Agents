"""SQLite reservation ledger. An unchained reservation is visible until retried."""
import sqlite3
from pathlib import Path


def connect(root):
    path = Path(root) / 'learning' / 'registrations.sqlite'
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('CREATE TABLE IF NOT EXISTS slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT, PRIMARY KEY(month, domain))')
    return db


def reserve(root, month, domain, arm, sha, registered_at):
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT arm_id, manifest_sha256, registered_at FROM slots WHERE month=? AND domain=?', (month, domain)).fetchone()
        if row:
            if row[:2] != (arm, sha):
                raise ValueError('quota_full')
            return False
        if db.execute('SELECT count(*) FROM slots WHERE month=?', (month,)).fetchone()[0] >= 4:
            raise ValueError('quota_full')
        db.execute('INSERT INTO slots VALUES (?,?,?,?,?)', (month, domain, arm, sha, registered_at))
        return True


def release(root, month, domain, arm, sha):
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM slots WHERE month=? AND domain=? AND arm_id=? AND manifest_sha256=?', (month, domain, arm, sha))


def slots(root):
    path = Path(root) / 'learning' / 'registrations.sqlite'
    if not path.exists():
        return []
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=30) as db:
        return [dict(zip(('month', 'domain', 'arm_id', 'manifest_sha256', 'registered_at'), row)) for row in db.execute('SELECT month, domain, arm_id, manifest_sha256, registered_at FROM slots ORDER BY month, domain')]
