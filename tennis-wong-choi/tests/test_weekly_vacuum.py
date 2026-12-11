from datetime import date
import sqlite3

from scripts import tennis_daily_schedule as scheduler
from scripts import tennis_betfair_tick as tick


def database(path):
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE sample (body BLOB)')
    conn.executemany('INSERT INTO sample VALUES (zeroblob(4096))', [()] * 300)
    conn.commit()
    conn.execute('DELETE FROM sample')
    conn.commit()
    return conn


def test_vacuum_reclaims_pages(tmp_path, monkeypatch):
    path = tmp_path / 'test.db'
    database(path).close()
    before = path.stat().st_size
    monkeypatch.setattr(scheduler, '_vacuum_headroom_ok', lambda path: True)
    monkeypatch.setattr(scheduler, 'log', lambda message: None)
    result = scheduler.weekly_vacuum(date(2026, 12, 13), db_path=path, min_free_bytes=1)
    assert result['status'] == 'completed'
    assert result['freelist_before_bytes'] > 0 and result['freelist_after_bytes'] == 0
    assert path.stat().st_size < before


def test_vacuum_busy_is_skipped(tmp_path, monkeypatch):
    path = tmp_path / 'test.db'
    conn = database(path)
    conn.execute('BEGIN IMMEDIATE')
    monkeypatch.setattr(scheduler, '_vacuum_headroom_ok', lambda path: True)
    monkeypatch.setattr(scheduler, 'log', lambda message: None)
    monkeypatch.setattr(scheduler.time, 'sleep', lambda _: None)
    result = scheduler.weekly_vacuum(date(2026, 12, 13), db_path=path, min_free_bytes=1)
    conn.rollback()
    conn.close()
    assert result['status'] == 'skipped'
    assert result['reason'] == 'busy'


def test_weekday_skips_without_opening_db(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, 'log', lambda message: None)
    path = tmp_path / 'missing.db'
    assert scheduler.weekly_vacuum(date(2026, 12, 12), db_path=path)['reason'] == 'weekday'
    assert not path.exists()


def test_tick_rolls_back_busy_transaction(tmp_path):
    path = tmp_path / 'test.db'
    conn = database(path)
    def snapshot(c):
        c.execute('INSERT INTO sample VALUES (zeroblob(1))')
        raise sqlite3.connect(path, timeout=0).execute('BEGIN IMMEDIATE')  # locked
    result = tick.run_tick(conn, snapshot=snapshot)
    assert result['betfair_skipped'] == 'database_busy'
    assert conn.execute('SELECT count(*) FROM sample').fetchone()[0] == 0
    conn.close()


def test_vacuum_headroom_requires_twice_db_plus_2gib(tmp_path, monkeypatch):
    import collections
    db = tmp_path / 'x.db'
    db.write_bytes(b'0' * 1000)
    Usage = collections.namedtuple('Usage', 'total used free')
    monkeypatch.setattr(scheduler.Path, 'stat', lambda self: type('S', (), {'st_size': int(3.35 * 1024 ** 3)})())
    monkeypatch.setattr(scheduler.shutil, 'disk_usage', lambda p: Usage(0, 0, 8 * 1024 ** 3))
    assert scheduler._vacuum_headroom_ok(db) is False          # 8GiB < 2×3.35+2 = 8.7GiB（Sol 12-12）
    monkeypatch.setattr(scheduler.shutil, 'disk_usage', lambda p: Usage(0, 0, 9 * 1024 ** 3))
    assert scheduler._vacuum_headroom_ok(db) is True
