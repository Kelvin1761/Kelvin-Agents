"""SQLite quota ledger; callers acquire the registration flock before writes."""
import sqlite3
import hashlib
import json
import warnings
import logging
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
    _recover_interrupted_migration(db)
    db.execute('CREATE TABLE IF NOT EXISTS slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT, PRIMARY KEY(month, domain))')
    if "status" not in [r[1] for r in db.execute("PRAGMA table_info(slots)")]:
        db.execute("ALTER TABLE slots ADD COLUMN status TEXT NOT NULL DEFAULT 'committed'")
    columns = list(db.execute('PRAGMA table_info(slots)'))
    if [r[1] for r in sorted((r for r in columns if r[5]), key=lambda r: r[5])] == ['month', 'domain']:
        # Explicit transaction: Python's sqlite3 does not open one for DDL, so
        # an interruption after RENAME used to leave slots_legacy behind and
        # wedge the shared ledger on the next connect.
        db.execute('BEGIN IMMEDIATE')
        try:
            db.execute('ALTER TABLE slots RENAME TO slots_legacy')
            db.execute(_NEW_SLOTS_DDL)
            db.execute('INSERT INTO slots SELECT month, domain, arm_id, manifest_sha256, registered_at, status FROM slots_legacy')
            db.execute('DROP TABLE slots_legacy')
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise
    return db


_NEW_SLOTS_DDL = ("CREATE TABLE slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT, "
                  "status TEXT NOT NULL DEFAULT 'committed', PRIMARY KEY(month, domain, arm_id))")


def _recover_interrupted_migration(db):
    """Finish a pre-transaction migration that stopped after the RENAME."""
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if 'slots_legacy' not in tables:
        return
    db.execute('BEGIN IMMEDIATE')
    try:
        if 'slots' in tables:
            pk = [r[1] for r in sorted((r for r in db.execute('PRAGMA table_info(slots)') if r[5]), key=lambda r: r[5])]
            if pk != ['month', 'domain', 'arm_id']:
                # A fresh old-shape table was created by a later connect; its
                # rows (if any) are merged below, never dropped.
                db.execute('ALTER TABLE slots RENAME TO slots_partial')
                tables.add('slots_partial')
                tables.discard('slots')
        if 'slots' not in tables:
            db.execute(_NEW_SLOTS_DDL)
        db.execute('CREATE TABLE IF NOT EXISTS migration_warnings (source TEXT, month TEXT, domain TEXT, arm_id TEXT, kept_sha256 TEXT, discarded_sha256 TEXT)')
        legacy_cols = [r[1] for r in db.execute('PRAGMA table_info(slots_legacy)')]
        status = 'status' if 'status' in legacy_cols else "'committed'"
        _record_migration_conflicts(db, 'slots_legacy')
        db.execute(f'INSERT OR IGNORE INTO slots SELECT month, domain, arm_id, manifest_sha256, registered_at, {status} FROM slots_legacy')
        db.execute('DROP TABLE slots_legacy')
        if 'slots_partial' in tables:
            pcols = [r[1] for r in db.execute('PRAGMA table_info(slots_partial)')]
            pstatus = 'status' if 'status' in pcols else "'committed'"
            _record_migration_conflicts(db, 'slots_partial')
            db.execute(f'INSERT OR IGNORE INTO slots SELECT month, domain, arm_id, manifest_sha256, registered_at, {pstatus} FROM slots_partial')
            db.execute('DROP TABLE slots_partial')
        conflicts = db.execute('SELECT source, month, domain, arm_id, kept_sha256, discarded_sha256 FROM migration_warnings').fetchall()
        db.execute('COMMIT')
    except BaseException:
        db.execute('ROLLBACK')
        raise
    if conflicts:
        logging.getLogger(__name__).warning('quota migration conflicts recorded: %s', conflicts)
        warnings.warn(f'quota migration conflicts recorded: {conflicts}', RuntimeWarning)


def _record_migration_conflicts(db, source):
    db.execute(f"INSERT INTO migration_warnings SELECT ?, incoming.month, incoming.domain, incoming.arm_id, COALESCE(current.manifest_sha256, incoming.manifest_sha256), CASE WHEN current.manifest_sha256 IS NULL THEN NULL ELSE incoming.manifest_sha256 END FROM {source} incoming JOIN slots current ON current.month=incoming.month AND current.domain=incoming.domain AND current.arm_id=incoming.arm_id WHERE current.manifest_sha256 IS NOT incoming.manifest_sha256", (source,))
    db.execute(f"UPDATE slots SET manifest_sha256=(SELECT incoming.manifest_sha256 FROM {source} incoming WHERE incoming.month=slots.month AND incoming.domain=slots.domain AND incoming.arm_id=slots.arm_id) WHERE manifest_sha256 IS NULL AND EXISTS (SELECT 1 FROM {source} incoming WHERE incoming.month=slots.month AND incoming.domain=slots.domain AND incoming.arm_id=slots.arm_id AND incoming.manifest_sha256 IS NOT NULL)")


def migration_warnings(root):
    with sqlite3.connect(Path(root) / 'learning' / 'registrations.sqlite') as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='migration_warnings'").fetchone():
            return []
        return db.execute('SELECT source, month, domain, arm_id, kept_sha256, discarded_sha256 FROM migration_warnings').fetchall()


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

    if obj.get('domain') == 'nba' and 'version' in obj:
        if type(obj['version']) is not int or obj['version'] != 2 or obj.get('sample_unit') != 'leg' or manifest.get('sample_unit') != 'leg':
            raise ValueError('invalid NBA version or sample unit; re-sign the proposal')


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
            key = (month, domain, arm, sha)
            if key in evidence:
                db.execute("UPDATE slots SET status='committed' WHERE month=? AND domain=? AND arm_id=? AND manifest_sha256=? AND status='pending'", key)
            else:
                # Scope to this arm/SHA: a same-month committed slot of another
                # arm must never be cleared along with an orphan pending row.
                db.execute("DELETE FROM slots WHERE month=? AND domain=? AND arm_id=? AND manifest_sha256=? AND status='pending'", key)

def commit(root, month, domain, arm, sha):
    with connect(root) as db:
        db.execute('BEGIN IMMEDIATE')
        cursor = db.execute("UPDATE slots SET status='committed' WHERE month=? AND domain=? AND arm_id=? AND manifest_sha256=? AND status='pending'", (month, domain, arm, sha))
        if cursor.rowcount != 1: raise ValueError('pending quota missing')
