"""Resolver tolerance of corrupt result evidence, using synthetic SQLite only."""
from contextlib import contextmanager
import sqlite3

import pytest

from tennis_wc.settle import results
from tennis_wc.store.results import conflicting_result_matches


@pytest.mark.parametrize('bad_score', ['{"player_a_games":', sqlite3.Binary(b'\xff\x00\xfe')])
def test_malformed_result_does_not_block_pending_fixture_lookup(monkeypatch, bad_score):
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript('''
        CREATE TABLE players(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE matches(id INTEGER PRIMARY KEY, market_event_id TEXT,
                             player_a_id INTEGER, player_b_id INTEGER, match_date TEXT);
        CREATE TABLE match_results(match_id INTEGER, winner_player_id INTEGER, score_json);
        CREATE TABLE prop_tracker(match_id INTEGER, result_status TEXT);
    ''')
    conn.executemany('INSERT INTO players VALUES (?,?)', [(1, 'Synthetic A'), (2, 'Synthetic B')])
    conn.executemany('INSERT INTO matches VALUES (?,?,?,?,?)', [
        (1, 'event-1', 1, 2, '2026-12-18'),
        (2, 'event-2', 1, 2, '2026-12-18'),
        (3, 'event-3', 1, 2, '2026-12-18'),
        (4, 'event-4', 1, 2, '2026-12-19'),
        (5, 'event-5', 1, 2, '2026-12-18'),
    ])
    conn.executemany('INSERT INTO prop_tracker VALUES (?,?)', [
        (1, 'PENDING'), (2, 'PENDING'), (3, 'PENDING'),
        (4, 'PENDING'), (5, 'WON'),
    ])
    conn.executemany('INSERT INTO match_results VALUES (?,?,?)', [
        (1, 1, bad_score),
        (2, 1, None),
        (3, 1, '{"player_a_games":12,"player_b_games":8}'),
        (4, 1, None),
        (5, 1, None),
    ])
    conn.commit()
    before = conn.total_changes
    conn.execute('PRAGMA query_only=ON')

    @contextmanager
    def connection():
        yield conn

    monkeypatch.setattr(results, 'get_connection', connection)
    try:
        # Corruption stays disputed; the lookup must not mistake it for score
        # evidence or hide the independent winner-only fixture.
        assert 1 in conflicting_result_matches(conn)
        selected = results._pending_result_matches('2026-12-18')
        assert {row['id'] for row in selected} == {1, 2}
        assert conn.total_changes == before
    finally:
        conn.close()
