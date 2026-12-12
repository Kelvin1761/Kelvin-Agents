"""Sol r2 必修：孤立 pending 清理要按 arm／SHA；遷移要原子＋可復原。"""
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_quota as quota

A, B = 'a' * 64, 'b' * 64


def _db(root):
    return root / 'learning' / 'registrations.sqlite'


def test_orphan_pending_cleanup_keeps_same_month_committed_slot(tmp_path):
    db = quota.connect(tmp_path)
    with db:
        db.execute("INSERT INTO slots VALUES ('2026-12','hkjc','arm-ok',?, '2026-12-01T00:00:00+08:00','committed')", (A,))
        db.execute("INSERT INTO slots VALUES ('2026-12','hkjc','arm-orphan',?, '2026-12-02T00:00:00+08:00','pending')", (B,))
    db.close()
    quota.reconcile(tmp_path, [])
    rows = {(r['arm_id'], r['status']) for r in quota.slots(tmp_path)}
    assert rows == {('arm-ok', 'committed')}


def _legacy_db(root):
    path = _db(root)
    path.parent.mkdir(parents=True)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT, status TEXT NOT NULL DEFAULT 'committed', PRIMARY KEY(month, domain))")
    db.execute("INSERT INTO slots VALUES ('2026-11','au','arm-au',?, '2026-11-03T00:00:00+11:00','committed')", (A,))
    db.commit()
    return db


def test_interrupted_rename_is_recovered_on_next_connect(tmp_path):
    db = _legacy_db(tmp_path)
    db.execute('ALTER TABLE slots RENAME TO slots_legacy')  # crash right after rename (old code)
    db.commit()
    db.close()
    quota.connect(tmp_path).close()
    rows = quota.slots(tmp_path)
    assert [(r['arm_id'], r['status']) for r in rows] == [('arm-au', 'committed')]
    tables = {r[0] for r in sqlite3.connect(_db(tmp_path)).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert 'slots_legacy' not in tables


def test_recovery_when_old_shape_table_was_recreated(tmp_path):
    db = _legacy_db(tmp_path)
    db.execute('ALTER TABLE slots RENAME TO slots_legacy')
    db.execute("CREATE TABLE slots (month TEXT, domain TEXT, arm_id TEXT, manifest_sha256 TEXT, registered_at TEXT, status TEXT NOT NULL DEFAULT 'committed', PRIMARY KEY(month, domain))")
    db.commit()
    db.close()
    conn = quota.connect(tmp_path)
    pk = [r[1] for r in sorted((r for r in conn.execute('PRAGMA table_info(slots)') if r[5]), key=lambda r: r[5])]
    conn.close()
    assert pk == ['month', 'domain', 'arm_id']
    assert [r['arm_id'] for r in quota.slots(tmp_path)] == ['arm-au']


def test_migration_failure_rolls_back(tmp_path, monkeypatch):
    _legacy_db(tmp_path).close()
    monkeypatch.setattr(quota, '_NEW_SLOTS_DDL', 'CREATE TABLE slots (broken')
    with pytest.raises(sqlite3.OperationalError):
        quota.connect(tmp_path)
    tables = {r[0] for r in sqlite3.connect(_db(tmp_path)).execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert tables == {'slots'}


def test_recovery_records_conflicting_sha_without_overwriting(tmp_path, caplog):
    import learning_proposer
    db = _legacy_db(tmp_path)
    db.execute('ALTER TABLE slots RENAME TO slots_legacy')
    db.execute(quota._NEW_SLOTS_DDL)
    db.execute("INSERT INTO slots VALUES ('2026-11','au','arm-au',?, '2026-11-03','committed')", (B,))
    db.commit()
    db.close()
    with pytest.warns(RuntimeWarning, match='migration conflicts'):
        quota.connect(tmp_path).close()
    assert quota.slots(tmp_path)[0]['manifest_sha256'] == B
    assert quota.migration_warnings(tmp_path) == [('slots_legacy', '2026-11', 'au', 'arm-au', B, A)]
    assert 'quota migration conflicts recorded' in caplog.text
    assert learning_proposer.status(tmp_path)['quota']['migration_conflicts'] == quota.migration_warnings(tmp_path)

@pytest.mark.parametrize('current,legacy', [(None, A), (A, None)])
def test_migration_null_sha_conflict_preserves_sha(tmp_path, current, legacy):
    db = _legacy_db(tmp_path)
    db.execute('UPDATE slots SET manifest_sha256=?', (legacy,))
    db.execute('ALTER TABLE slots RENAME TO slots_legacy')
    db.execute(quota._NEW_SLOTS_DDL)
    db.execute("INSERT INTO slots VALUES ('2026-11','au','arm-au',?, '2026-11-03','committed')", (current,))
    db.commit(); db.close()
    with pytest.warns(RuntimeWarning, match='migration conflicts'):
        quota.connect(tmp_path).close()
    assert quota.slots(tmp_path)[0]['manifest_sha256'] == A
    assert quota.migration_warnings(tmp_path)[0][-2:] == (A, None)
