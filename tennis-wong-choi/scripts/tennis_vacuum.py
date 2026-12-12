#!/usr/bin/env python3
"""Offline tennis SQLite compaction with an external, verified rollback copy.

Run manually during a maintenance window. Jobs using the scheduler and tick
locks skip while this holds them; SQLite's exclusive lock also blocks other
writers. The backup and report are retained on the external disk.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys

from tennis_daily_schedule import LOCK_NAME, PROJECT_DIR

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '.agents/scripts'))
from offload_prediction_snapshots import mount_point  # noqa: E402

LOCKS = (LOCK_NAME, 'tennis_preclose_refresh.lock', 'tennis_betfair_tick.lock')
DEFAULT_BACKUP = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/tennis-vacuum')


def mounted(path: Path) -> bool:
    return mount_point(path) not in (Path('/'), Path('/System/Volumes/Data'))


def fingerprint(conn: sqlite3.Connection) -> dict:
    integrity = [r[0] for r in conn.execute('PRAGMA integrity_check')]
    tables = {}
    for name, sql in conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table' ORDER BY name"):
        quoted = '"' + name.replace('"', '""') + '"'
        count = conn.execute(f'SELECT count(*) FROM {quoted}').fetchone()[0]
        # WITHOUT ROWID tables have no rowid by design.
        if sql and 'WITHOUT ROWID' in sql.upper():
            maximum = None
        else:
            maximum = conn.execute(f'SELECT max(rowid) FROM {quoted}').fetchone()[0]
        tables[name] = {'rows': count, 'max_rowid': maximum}
    return {'integrity_check': integrity, 'tables': tables}


def run(db: Path, backup_dir: Path, log_dir: Path, dry_run: bool = False) -> dict:
    if not db.is_file():
        raise RuntimeError(f'database missing: {db}')
    with ExitStack() as stack:
        if not dry_run:
            if not mounted(backup_dir):
                raise RuntimeError(f'external disk not mounted: {backup_dir}')
            log_dir.mkdir(parents=True, exist_ok=True)
            for name in LOCKS:
                handle = stack.enter_context((log_dir / name).open('a+'))
                try:
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    raise RuntimeError(f'tennis job lock busy: {name}') from exc
        conn = sqlite3.connect(f'{db.resolve().as_uri()}?mode=rw', uri=True, timeout=0)
        stack.callback(conn.close)
        if not dry_run:
            conn.execute('PRAGMA locking_mode=EXCLUSIVE')
            conn.execute('BEGIN EXCLUSIVE')
            conn.commit()
        free_pages = conn.execute('PRAGMA freelist_count').fetchone()[0]
        page_size = conn.execute('PRAGMA page_size').fetchone()[0]
        report = {'free_pages': free_pages, 'page_size': page_size,
                  'reclaimable_bytes': free_pages * page_size}
        if dry_run:
            return report
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S.%fZ')
        backup = backup_dir / f'tennis-{stamp}.sqlite3'
        report_path = backup.with_suffix('.json')
        before = fingerprint(conn)
        if before['integrity_check'] != ['ok']:
            raise RuntimeError('integrity_check failed before backup')
        with sqlite3.connect(backup) as copy:
            conn.backup(copy)
            if fingerprint(copy) != before:
                raise RuntimeError(f'backup verification failed: {backup}')
        report.update(backup=str(backup), before=before)
        try:
            conn.execute('VACUUM')
            report['after'] = fingerprint(conn)
            if report['after'] != before:
                raise RuntimeError('post-VACUUM integrity or table fingerprint differs')
            report['status'] = 'ok'
        except Exception as exc:
            report['status'] = 'failed'
            report['error'] = str(exc)
            try:
                conn.rollback()
                with sqlite3.connect(f'{backup.resolve().as_uri()}?mode=ro', uri=True) as copy:
                    copy.backup(conn)
                report['restored'] = fingerprint(conn) == before
                if not report['restored']:
                    raise RuntimeError('restored database verification failed')
            except Exception as restore_exc:
                report['restore_error'] = str(restore_exc)
            report_path.write_text(json.dumps(report, indent=2) + '\n')
            raise RuntimeError(f'VACUUM failed; report: {report_path}; restore verified: {report.get("restored", False)}') from exc
        report_path.write_text(json.dumps(report, indent=2) + '\n')
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=PROJECT_DIR / 'tennis_wc.db')
    parser.add_argument('--backup-dir', type=Path, default=DEFAULT_BACKUP)
    parser.add_argument('--dry-run', action='store_true')
    args = parser.parse_args()
    try:
        log_dir = Path(os.environ.get('TENNIS_LOG_DIR') or (args.db.resolve().parent / 'data' / 'logs'))
        print(json.dumps(run(args.db, args.backup_dir, log_dir, args.dry_run), indent=2))
        return 0
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
