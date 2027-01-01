import sqlite3

from coverage_i514 import live_inventory, price_inventory


def test_dates_sources_and_rerun():
    c = sqlite3.connect(":memory:")
    c.executescript("""
        CREATE TABLE odds_snapshots (bookmaker, market, fetched_at);
        INSERT INTO odds_snapshots VALUES
          ('Sportsbet','match_winner','2025-12-31T23:00:00Z'),
          ('Sportsbet','match_winner','2026-11-30T23:00:00Z'),
          ('Sportsbet','match_winner','2026-12-01T00:00:00Z'),
          ('other','match_winner','2025-01-01'), ('Sportsbet','prop','2025-01-01');
        CREATE TABLE matches(id INTEGER PRIMARY KEY, match_date, start_time_utc);
        INSERT INTO matches VALUES (1,'2026-11-30','2026-11-30T12:00:00Z'),
            (2,'2026-12-01','2026-12-01T12:00:00Z');
        CREATE TABLE predictions(match_id, created_at, pricing_json);
    """)
    assert price_inventory(c) == ('2025-12-31', 2, 1)
    assert live_inventory(c) == (0, 0, 0)
    for row in [(1,'2026-11-30T21:59:00+10:00','{"pricing":{"model":{"ml_alone":{"used":true}}}}'),
                (1,'2026-11-30T12:00:00Z','{"pricing":{"model":{"ml_alone":{"used":true}}}}'),
                (1,'2026-11-30T11:00:00Z','{"pricing":{"model":{"ml_alone":{"used":false}}}}'),
                (2,'2026-11-30T11:00:00Z','{"feature_snapshot":{"ml_alone_inputs":{"x":1}}}'),
                (1,None,'{}'),
                (1,'2026-11-30T11:00:00Z','{"feature_snapshot":{"ml_alone_inputs":{"x":1}}}')]:
        c.execute("insert into predictions values(?,?,?)", row)
    assert live_inventory(c) == live_inventory(c) == (3, 1, 1)
