"""SQLite quota ledger; callers acquire the registration flock before writes."""
import sqlite3
import hashlib
import json
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path


def registration_month(domain, instant):
    """Use the domain's local calendar for monthly registration limits."""
    zone = 'Asia/Hong_Kong' if domain == 'hkjc' else 'Australia/Sydney'
    return instant.astimezone(ZoneInfo(zone)).strftime('%Y-%m')


def connect(root):
    path = Path(root) / 'learning' / 'registrations.sqlite'
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    db.execute('PRAGMA journal_mode=WAL')
    db.execute('CREATE TABLE IF NOT EXISTS slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT, PRIMARY KEY(month, domain))')
    if "status" not in [r[1] for r in db.execute("PRAGMA table_info(slots)")]:
        db.execute("ALTER TABLE slots ADD COLUMN status TEXT NOT NULL DEFAULT 'committed'")
    columns = list(db.execute('PRAGMA table_info(slots)'))
    if [r[1] for r in sorted((r for r in columns if r[5]), key=lambda r: r[5])] == ['month', 'domain']:
        with db:
            db.execute('ALTER TABLE slots RENAME TO slots_legacy')
            db.execute("CREATE TABLE slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT, status TEXT NOT NULL DEFAULT 'committed', PRIMARY KEY(month, domain, arm_id))")
            db.execute('INSERT INTO slots SELECT month, domain, arm_id, manifest_sha256, registered_at, status FROM slots_legacy')
            db.execute('DROP TABLE slots_legacy')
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
        db.execute("INSERT INTO slots (month, domain, arm_id, manifest_sha256, registered_at, status) VALUES (?,?,?,?,?, 'pending')", (month, domain, arm, sha, registered_at))
        return True


def release(root, month, domain, arm, sha):
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute("DELETE FROM slots WHERE month=? AND domain=? AND arm_id=? AND manifest_sha256=? AND status='pending'", (month, domain, arm, sha))


def slots(root):
    path = Path(root) / 'learning' / 'registrations.sqlite'
    if not path.exists():
        return []
    with sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=30) as db:
        columns = [r[1] for r in db.execute('PRAGMA table_info(slots)')]
        status = 'status' if 'status' in columns else "'committed'"
        return [dict(zip(('month', 'domain', 'arm_id', 'manifest_sha256', 'registered_at', 'status'), row)) for row in db.execute(f'SELECT month, domain, arm_id, manifest_sha256, registered_at, {status} FROM slots ORDER BY month, domain')]

def validate_manifest_unit(manifest):
    # Import lazily: proposer itself imports this module.
    import learning_proposer
    if (manifest.get('dsl', {}).get('domain') == 'au' and
            manifest.get('sample_unit') != learning_proposer.RULES['au']['sample_unit']):
        raise ValueError('AU sample unit must be race; re-sign the proposal')
    obj = manifest.get('dsl', {})
    if obj.get('domain') == 'hkjc' and 'version' in obj:
        if (type(obj['version']) is not int or obj['version'] != 2
                or obj.get('sample_unit') != 'race: meeting|race'
                or manifest.get('sample_unit') != obj['sample_unit']):
            raise ValueError('invalid HKJC version or sample unit; re-sign the proposal')


def reconcile(root, rows):
    committed = []
    for row in rows:
        arm, sha = row['arm_id'], row['manifest_sha256']
        if not isinstance(arm, str) or not arm or '/' in arm or arm in ('.', '..') or not isinstance(sha, str) or len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
            raise ValueError('invalid registration event')
        raw = (Path(root) / 'learning' / 'arms' / arm / (sha + '.json')).read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha: raise ValueError('manifest hash mismatch')
        manifest = json.loads(raw)
        validate_manifest_unit(manifest)
        at = manifest['registered_at']
        dt = datetime.fromisoformat(at.replace('Z', '+00:00'))
        if dt.tzinfo is None or manifest['arm_id'] != arm or row.get('at') != at: raise ValueError('invalid manifest registration')
        domain = manifest['dsl']['domain']
        committed.append((registration_month(domain, dt), domain, arm, sha, at))
    evidence = {(month, domain, arm, sha) for month, domain, arm, sha, _ in committed}
    identities = {(arm, sha) for _, _, arm, sha in evidence}
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        for month, domain, arm, sha, stored_at in db.execute("SELECT month, domain, arm_id, manifest_sha256, registered_at FROM slots").fetchall():
            if (arm, sha) in identities and (month, domain, arm, sha) not in evidence:
                # Migrate only the historical HKJC Sydney-month error, never a
                # different domain, timestamp or arbitrary inconsistent slot.
                match = next(row for row in committed if row[2:4] == (arm, sha))
                old_month = datetime.fromisoformat(match[4].replace('Z', '+00:00')).astimezone(ZoneInfo('Australia/Sydney')).strftime('%Y-%m')
                if domain != 'hkjc' or match[1] != domain or month != old_month or stored_at != match[4]:
                    raise ValueError('quota ledger inconsistency: slot identity mismatch')
                db.execute('DELETE FROM slots WHERE month=? AND domain=? AND arm_id=? AND manifest_sha256=?', (month, domain, arm, sha))
        for month, domain, arm, sha, at in committed:
            existing = db.execute('SELECT arm_id, manifest_sha256, registered_at FROM slots WHERE month=? AND domain=? AND arm_id=?', (month, domain, arm)).fetchone()
            if existing and existing != (arm, sha, at): raise ValueError('quota ledger conflict')
            if domain != 'hkjc' and db.execute('SELECT 1 FROM slots WHERE month=? AND domain=? AND arm_id<>?', (month, domain, arm)).fetchone():
                raise ValueError('quota ledger conflict')
            db.execute("INSERT OR REPLACE INTO slots (month, domain, arm_id, manifest_sha256, registered_at, status) VALUES (?, ?, ?, ?, ?, 'committed')", (month, domain, arm, sha, at))
        for month, domain, arm, sha in db.execute("SELECT month, domain, arm_id, manifest_sha256 FROM slots WHERE status='pending'").fetchall():
            if (month, domain, arm, sha) in evidence:
                db.execute("UPDATE slots SET status='committed' WHERE month=? AND domain=?", (month, domain))
            else:
                db.execute("DELETE FROM slots WHERE month=? AND domain=?", (month, domain))

def commit(root, month, domain, arm, sha):
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        cursor = db.execute("UPDATE slots SET status='committed' WHERE month=? AND domain=? AND arm_id=? AND manifest_sha256=? AND status='pending'", (month, domain, arm, sha))
        if cursor.rowcount != 1: raise ValueError('pending quota missing')
