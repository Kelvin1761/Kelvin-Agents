import sqlite3

from tennis_wc.sources.round_backfill import backfill_rounds


def test_same_day_pair_backfill_and_ambiguity():
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE players(id INTEGER, name TEXT);
        CREATE TABLE matches(id INTEGER, source_provider TEXT, tour TEXT, round TEXT,
            player_a_id INTEGER, player_b_id INTEGER, match_date TEXT, fixture_status TEXT);
        INSERT INTO players VALUES(1,'Jane Smith'),(2,'Alice Jones'),(3,'Mary Brown'),(4,'Ann White');
        INSERT INTO matches VALUES
          (1,'espn','WTA','Qualifying Round 1',1,2,'2026-12-17','ACTIVE'),
          (2,'sportsbet','WTA','',2,1,'2026-12-17','ACTIVE'),
          (3,'sportsbet','WTA','F',1,2,'2026-12-17','ACTIVE'),
          (4,'sportsbet','WTA','UNKNOWN',1,2,'2026-12-18','ACTIVE'),
          (5,'composite','WTA','Round 2',3,4,'2026-12-17','ACTIVE'),
          (6,'espn','WTA','Round 2',3,4,'2026-12-17','ACTIVE'),
          (7,'sportsbet','WTA','UNKNOWN',3,4,'2026-12-17','ACTIVE');
    """)
    assert backfill_rounds(conn, '2026-12-17') == [(2, 'Q1')]
    assert backfill_rounds(conn, '2026-12-17') == []
    assert [r[0] for r in conn.execute('SELECT round FROM matches ORDER BY id')] == [
        'Qualifying Round 1', 'Q1', 'F', 'UNKNOWN', 'Round 2', 'Round 2', 'UNKNOWN']
