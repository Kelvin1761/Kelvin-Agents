"""Bounded aggregate explanation for Tennis pending rows; never a health gate.

The caller supplies its existing read-only, query-only transaction. Identifiers
are used only for in-memory joins and never returned; scores and prices are not
read. Current fixture/start metadata is not historical proof of maturity.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import sqlite3
import time

MAX_MATCHES = 2000
MAX_RESULT_ROWS = 10000
BATCH = 300
DEADLINE_SECONDS = 2.0


def _aware(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if dt.tzinfo is None or dt.utcoffset() is None:
            return None
        return dt.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return None


def diagnose(conn: sqlite3.Connection, target_date: str, now: datetime) -> dict:
    """Return mutually exclusive pending row counts and a separate future subset.

    Raised schema/time/budget errors are intentionally handled by the caller;
    no truncated diagnostic can be interpreted as a complete count.
    """
    if not conn.in_transaction or conn.execute('PRAGMA query_only').fetchone()[0] != 1:
        raise ValueError('read-only snapshot transaction required')
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('aware current time required')
    # Validate exact target date without reading any adjacent date or outcome.
    if datetime.strptime(target_date, '%Y-%m-%d').date().isoformat() != target_date:
        raise ValueError('invalid target date')
    deadline = time.monotonic() + DEADLINE_SECONDS
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    groups = conn.execute('''SELECT match_id,COUNT(*) FROM prop_tracker
        WHERE match_date=? AND result_status='PENDING' GROUP BY match_id LIMIT ?''',
        (target_date, MAX_MATCHES + 1)).fetchall()
    if len(groups) > MAX_MATCHES:
        raise ValueError('pending match limit exceeded')
    ids = [row[0] for row in groups if type(row[0]) is int and row[0] > 0]
    fixtures = {}
    winners = defaultdict(set)
    result_rows = 0
    for offset in range(0, len(ids), BATCH):
        batch = ids[offset:offset+BATCH]
        placeholders = ','.join('?' for _ in batch)
        rows = conn.execute(f'''SELECT id,player_a_id,player_b_id,start_time_utc
            FROM matches WHERE id IN ({placeholders})''', batch).fetchall()
        for mid, first, second, start in rows:
            if mid in fixtures:
                raise ValueError('duplicate fixture identity')
            fixtures[mid] = (first, second, start)
        remaining = MAX_RESULT_ROWS - result_rows
        rows = conn.execute(f'''SELECT match_id,winner_player_id FROM match_results
            WHERE match_id IN ({placeholders}) AND winner_player_id IS NOT NULL LIMIT ?''',
            (*batch, remaining + 1)).fetchall()
        if len(rows) > remaining:
            raise ValueError('result row limit exceeded')
        result_rows += len(rows)
        for mid, winner in rows:
            winners[mid].add(winner)
    counts = {'pending': 0, 'no_winner': 0, 'winner_present': 0,
              'fixture_or_identity_unverified': 0, 'current_start_future': 0, 'current_start_unverified': 0}
    utc_now = now.astimezone(timezone.utc)
    for mid, n in groups:
        counts['pending'] += n
        fixture = fixtures.get(mid)
        if fixture is None:
            counts['current_start_unverified'] += n
            counts['fixture_or_identity_unverified'] += n
            continue
        first, second, start = fixture
        start_time = _aware(start)
        if start_time is None:
            counts['current_start_unverified'] += n
        elif start_time > utc_now:
            counts['current_start_future'] += n
        if (type(first) is not int or type(second) is not int or first <= 0 or second <= 0 or first == second):
            counts['fixture_or_identity_unverified'] += n
        elif not winners[mid]:
            counts['no_winner'] += n
        elif len(winners[mid]) == 1 and winners[mid] <= {first, second}:
            counts['winner_present'] += n
        else:
            counts['fixture_or_identity_unverified'] += n
    return counts


def explain(counts: dict) -> str:
    return (f"待結算 {counts['pending']}：同場無勝方資料 {counts['no_winner']}；"
            f"已有同場勝方但盤種仍待處理 {counts['winner_present']}；"
            f"場次或身份未能核實 {counts['fixture_or_identity_unverified']}；"
            f"當前開賽時間仍未到 {counts['current_start_future']}、時間未可核實 {counts['current_start_unverified']}"
            "（與前項可重疊；時間屬現存紀錄）")
