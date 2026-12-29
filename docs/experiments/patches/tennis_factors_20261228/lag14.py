#!/usr/bin/env python3
"""EXP-20261229-01 預先登記嘅敏感度：fatigue 四欄只用今仗前 14 日或更早開始嘅其他賽事。
其他欄照抄原表。用法：lag14.py <正式 DB（只讀）> <原 phase2 表> <輸出夾> <k/N>"""
import csv
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import build_extra_table as B

LAG = 14


def facts(recent, surface, day, lag):
    cut = (date.fromisoformat(day) - timedelta(days=lag)).isoformat()
    return B.extra_facts([], [r for r in recent if r['match_date'] <= cut], surface, day, None)


def main(db, src, out, part):
    k, n = map(int, part.split('/'))
    conn = B.TO.Conn(db)
    B.TO.patch(conn)
    began, done, moved = time.time(), 0, 0
    rows = [r for f in sorted(Path(src).glob('tennis_ext.*.csv')) for r in csv.DictReader(f.open(encoding='utf-8'))]
    lo, hi = len(rows) * k // n, len(rows) * (k + 1) // n
    dest = Path(out) / f'part.{k}.csv'
    with dest.with_suffix('.tmp').open('w', newline='', encoding='utf-8') as h:
        w = csv.DictWriter(h, B.OUT_COLUMNS)
        w.writeheader()
        for i, row in enumerate(rows[lo:hi]):
            p, q = B.find_pair(conn, row['match_id'])
            if p['match_date'] != row['date']:
                raise ValueError(f"match_id={row['match_id']} 日期唔夾")
            surface = (p.get('surface') or '').strip().lower() or None
            hist = [B.fetch_player_rows(conn, s['player_id'], s['tournament_external_id'], row['date'])[1] for s in (p, q)]
            if i % 50 == 0:                 # 抽樣證明同原表同一個來源、同一個方向
                same = [facts(x, surface, row['date'], 0) for x in hist]
                for c in B.FATIGUE_COLS:
                    a, b = same[0][c], same[1][c]
                    want = a - b if a is not None and b is not None else None
                    if (row[c] == '') != (want is None) or want is not None and abs(float(row[c]) - want) > 1e-9:
                        moved += 1
            new = [facts(x, surface, row['date'], LAG) for x in hist]
            for c in B.FATIGUE_COLS:
                a, b = new[0][c], new[1][c]
                row[c] = a - b if a is not None and b is not None else ''
            w.writerow(row)
            done += 1
    dest.with_suffix('.tmp').replace(dest)
    print(part, done, '行', '抽樣對唔返原表', moved, f'{time.time() - began:.0f}s', flush=True)


if __name__ == '__main__':
    main(*sys.argv[1:])
