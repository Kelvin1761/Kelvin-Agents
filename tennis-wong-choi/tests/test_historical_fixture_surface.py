from conftest import configure_test_db


def test_fixture_surface_backfill_and_missing(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources import confirmed_metadata as metadata
    from tennis_wc.pricing.props import _match_meta

    init_db()
    monkeypatch.setattr(metadata, 'utc_now', lambda: '2026-12-01T00:00:00Z')
    with get_connection() as conn:
        for pid in (1, 2):
            conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','test','2025','2025')", (pid, str(pid)))
        for tid, name, provider, ext in [(1, 'ATP Soma Bay Challenger', 'sportsbet', 'fixture'), (2, 'Soma Bay', 'jeff_sackmann', '2025-3039'), (3, 'ATP Unknown Challenger', 'sportsbet', 'other')]:
            conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (?,?,'ATP',?,?,'2025-01-01','2025-01-01')", (tid, name, provider, ext))
        conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at) VALUES (2,'ATP','CHALLENGER','clay','jeff_sackmann',0,'2025-01-01','2025-01-01')")
        for mid, tid in ((1, 1), (2, 3)):
            conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at) VALUES (?,?,'ATP','2026-12-01',?,1,2,'R32','sportsbet','2026','2026')", (mid, str(mid), tid))
    metadata.backfill_confirmed_metadata_for_date('2026-12-01')
    with get_connection() as conn:
        assert _match_meta(conn, 1)['surface'] == 'clay'
        assert _match_meta(conn, 2)['surface'] is None
        row = conn.execute("SELECT * FROM tournament_levels WHERE tournament_id=1 AND source_provider=?", (metadata.HISTORICAL_SURFACE_PROVIDER,)).fetchone()
        assert row['raw_response_id'] == 0
        assert metadata.historical_challenger_surface(conn, 'ATP Soma Bay Challenger', 'ATP', '2025-12-01') is None
        conn.execute("UPDATE tournament_levels SET updated_at='2026-12-02T00:00:00Z' WHERE id=?", (row['id'],))
        assert _match_meta(conn, 1)['surface'] is None


def test_conflicting_latest_history_is_unknown(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources.confirmed_metadata import historical_challenger_surface
    init_db()
    with get_connection() as conn:
        for tid, surface in ((1, 'clay'), (2, 'hard')):
            conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (?,'Soma Bay','ATP','jeff_sackmann',?,'2025-01-01','2025-01-01')", (tid, f'2025-{tid}'))
            conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at) VALUES (?,'ATP','CHALLENGER',?,'jeff_sackmann',0,'2025-01-01','2025-01-01')", (tid, surface))
        assert historical_challenger_surface(conn, 'ATP Soma Bay Challenger', 'ATP', '2026-12-01') is None


def test_city_aliases_and_conflicts(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources.confirmed_metadata import historical_challenger_surface

    init_db()
    with get_connection() as conn:
        for tid, name, surface in ((1, 'Florianópolis 1', 'clay'), (2, 'Florianopolis 2', 'clay')):
            conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (?,?,'ATP','tennismylife_history',?,'2025','2025')", (tid, name, f'2025-{tid}'))
            conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at) VALUES (?,'ATP','CHALLENGER',?,'tennismylife_history',0,'2025-01-01','2025-01-01')", (tid, surface))
        resolve = lambda name: historical_challenger_surface(conn, name, 'ATP', '2026-11-20')
        assert resolve('ATP Challenger 75 Florianopolis Quals')['surface'] == 'clay'
        assert resolve('ATP Challenger 75 Florianopolis Beach') is None
        conn.execute("UPDATE tournament_levels SET surface='hard' WHERE tournament_id=2")
        assert resolve('ATP Challenger 75 Florianopolis') is None
