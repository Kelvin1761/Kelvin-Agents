#!/usr/bin/env python3
"""Report SQLite object sizes from a consistent, already-created DB copy only."""
import argparse
import sqlite3
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('copy', type=Path, help='path to an offline, consistent DB copy')
    args = parser.parse_args()
    path = args.copy.resolve(strict=True)
    if not path.is_file():
        parser.error('copy must be a file')
    with sqlite3.connect(path.as_uri() + '?mode=ro&immutable=1', uri=True) as conn:
        conn.execute('PRAGMA query_only=ON')
        try:
            rows = conn.execute('SELECT name, SUM(pgsize) AS bytes FROM dbstat GROUP BY name ORDER BY bytes DESC').fetchall()
        except sqlite3.OperationalError as exc:
            parser.exit(1, f'dbstat unavailable: {exc}; use sqlite3_analyzer on the copy instead\n')
        print('object\tbytes')
        for name, size in rows:
            print(f'{name}\t{size}')
        print(f"# page_size={conn.execute('PRAGMA page_size').fetchone()[0]} page_count={conn.execute('PRAGMA page_count').fetchone()[0]} freelist={conn.execute('PRAGMA freelist_count').fetchone()[0]}")


if __name__ == '__main__':
    main()
