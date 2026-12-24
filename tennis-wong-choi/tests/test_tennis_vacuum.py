import fcntl
import importlib.util
from pathlib import Path
import sqlite3
import sys
from unittest import mock

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('tennis_vacuum', SCRIPTS / 'tennis_vacuum.py')
vac = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vac)


@pytest.fixture
def database(tmp_path):
    db = tmp_path / 'test.db'
    with sqlite3.connect(db) as conn:
        conn.execute('create table items (id integer primary key, value text)')
        conn.executemany('insert into items(value) values (?)', [('a',), ('b',)])
    return db


def test_dry_run(database, tmp_path):
    assert vac.run(database, tmp_path / 'backup', tmp_path / 'logs', True)['reclaimable_bytes'] >= 0
    assert not (tmp_path / 'backup').exists()


def test_roundtrip_and_backup(database, tmp_path):
    with mock.patch.object(vac, 'mounted', return_value=True):
        result = vac.run(database, tmp_path / 'backup', tmp_path / 'logs')
    assert result['before'] == result['after']
    with sqlite3.connect(result['backup']) as conn:
        assert conn.execute('select count(*) from items').fetchone()[0] == 2


def test_diff_restores_backup(database, tmp_path):
    original = vac.fingerprint
    calls = 0
    def changed(conn):
        nonlocal calls
        calls += 1
        value = original(conn)
        if calls == 3:
            value['tables']['items']['rows'] += 1
        return value
    with mock.patch.object(vac, 'mounted', return_value=True), mock.patch.object(vac, 'fingerprint', side_effect=changed):
        with pytest.raises(RuntimeError, match='restore verified: True'):
            vac.run(database, tmp_path / 'backup', tmp_path / 'logs')
    with sqlite3.connect(database) as conn:
        assert conn.execute('select count(*) from items').fetchone()[0] == 2


def test_busy_and_offline_refuse(database, tmp_path):
    with mock.patch.object(vac, 'mounted', return_value=False), pytest.raises(RuntimeError, match='not mounted'):
        vac.run(database, tmp_path / 'backup', tmp_path / 'logs')
    logs = tmp_path / 'logs'
    logs.mkdir()
    with (logs / vac.LOCK_NAME).open('a+') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with mock.patch.object(vac, 'mounted', return_value=True), pytest.raises(RuntimeError, match='lock busy'):
            vac.run(database, tmp_path / 'backup', logs)


@pytest.mark.parametrize('dotenv', [False, True])
def test_cli_uses_database_runtime_locks(database, tmp_path, monkeypatch, dotenv):
    logs = tmp_path / 'custom-logs' if dotenv else database.parent / 'data' / 'logs'
    logs.mkdir(parents=True)
    monkeypatch.delenv('TENNIS_LOG_DIR', raising=False)
    monkeypatch.setenv('DATABASE_URL', 'sqlite:////nowhere/other.db')      # --db 行先
    env_file = tmp_path / 'test.env'
    env_file.write_text(f'TENNIS_LOG_DIR="{logs}"\n' if dotenv else '')
    monkeypatch.setenv('TENNIS_ENV_FILE', str(env_file))
    monkeypatch.setattr(sys, 'argv', ['tennis_vacuum', '--db', str(database), '--backup-dir', str(tmp_path / 'backup')])
    with (logs / vac.LOCK_NAME).open('a+') as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with mock.patch.object(vac, 'mounted', return_value=True):
            assert vac.main() == 1
    assert not (tmp_path / 'backup').exists()
