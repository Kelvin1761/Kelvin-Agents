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
        assert _match_meta(conn, 1, '2026-12-01T10:00:00Z')['surface'] == 'clay'
        assert _match_meta(conn, 2, '2026-12-01T10:00:00Z')['surface'] is None
        row = conn.execute("SELECT * FROM historical_fixture_surfaces WHERE tournament_id=1", ()).fetchone()
        assert row['raw_response_id'] == 0
        assert metadata.historical_challenger_surface(conn, 'ATP Soma Bay Challenger', 'ATP', '2025-12-01', '2025-12-01T10:00:00Z') is None
        conn.execute("UPDATE historical_fixture_surfaces SET created_at='2026-12-01T20:00:00Z' WHERE id=?", (row['id'],))
        assert _match_meta(conn, 1, '2026-12-01T10:00:00Z')['surface'] is None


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
        assert historical_challenger_surface(conn, 'ATP Soma Bay Challenger', 'ATP', '2026-12-01', '2026-12-01T10:00:00Z') is None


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
        resolve = lambda name: historical_challenger_surface(conn, name, 'ATP', '2026-11-20', '2026-11-20T10:00:00Z')
        assert resolve('ATP Challenger 75 Florianopolis Quals') is None
        assert resolve('ATP Challenger 75 Florianopolis 2')['surface'] == 'clay'
        assert resolve('ATP Challenger 75 Florianopolis Beach') is None
        conn.execute("UPDATE tournament_levels SET surface='hard' WHERE tournament_id=2")
        assert resolve('ATP Challenger 75 Florianopolis') is None


def test_versions_preserve_pit_and_level(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.pricing.props import _match_meta
    init_db()
    with get_connection() as conn:
        for pid in (1, 2):
            conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','test','2025','2025')", (pid, str(pid)))
        conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (1,'ATP Test Challenger','ATP','sportsbet','x','2025','2025')")
        conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at) VALUES (1,'ATP','ITF',NULL,'test',0,'2025','2025')")
        for mid, day in ((1, '2026-12-01'), (2, '2027-12-01')):
            conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at) VALUES (?,?,'ATP',?,1,1,2,'R32','test','2025','2025')", (mid, str(mid), day))
        conn.executemany("INSERT INTO historical_fixture_surfaces (tournament_id,tour,season,match_date,surface,raw_response_id,created_at) VALUES (1,'ATP',?,?,?,0,?)", [('2026','2026-12-01','clay','2026-12-01T20:00:00Z'), ('2027','2027-12-01','hard','2027-12-01T09:00:00Z')])
        assert _match_meta(conn, 1, '2026-12-01T10:00:00Z')['surface'] is None
        assert _match_meta(conn, 1, '2026-12-01T21:00:00Z')['surface'] == 'clay'
        assert _match_meta(conn, 2, '2027-12-01T10:00:00Z')['surface'] == 'hard'
        conn.execute("UPDATE matches SET match_date='2027-12-08' WHERE id=2")
        assert _match_meta(conn, 2, '2027-12-08T10:00:00Z')['surface'] is None
        conn.execute("UPDATE matches SET match_date='2027-12-01' WHERE id=2")
        assert _match_meta(conn, 2, '2027-12-01T10:00:00Z')['tournament_level'] == 'ITF'
        assert _match_meta(conn, 1, '2026-12-01T21:00:00Z')['surface'] == 'clay'
        conn.execute("UPDATE tournament_levels SET surface='grass' WHERE tournament_id=1")
        assert _match_meta(conn, 2, '2027-12-01T10:00:00Z')['surface'] == 'grass'


def test_latest_season_must_contain_same_numbered_event(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources.confirmed_metadata import historical_challenger_surface
    init_db()
    with get_connection() as conn:
        for tid, name, year, surface in ((1, 'City 1', '2025', 'clay'), (2, 'City 2', '2024', 'hard')):
            conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (?,?,'ATP','jeff_sackmann',?,'2024','2024')", (tid, name, year + '-id'))
            conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at) VALUES (?,'ATP','CHALLENGER',?,'jeff_sackmann',0,'2025-01-01','2025-01-01')", (tid, surface))
        assert historical_challenger_surface(conn, 'ATP City 2 Challenger', 'ATP', '2026-01-01', '2026-01-01T10:00:00Z') is None


def test_backfill_preserves_confirmed_level_updates_tour_and_invalidates_conflict(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources import confirmed_metadata as metadata
    from tennis_wc.pricing.props import _match_meta

    init_db()
    now = ['2026-12-01T09:00:00Z']
    monkeypatch.setattr(metadata, 'utc_now', lambda: now[0])
    with get_connection() as conn:
        for pid in (1, 2):
            conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','test','2025','2025')", (pid, str(pid)))
        for tid, name, provider, ext in ((1, 'ATP Soma Bay Challenger', 'sportsbet', 'fixture'), (2, 'Soma Bay', 'jeff_sackmann', '2025-1')):
            conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (?,?,'ATP',?,?,'2025','2025')", (tid, name, provider, ext))
        for tid, level, surface, provider in ((1, 'ATP_250', None, 'verified'), (2, 'CHALLENGER', 'clay', 'jeff_sackmann')):
            conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at) VALUES (?,'ATP',?,?,?,0,'2025-01-01','2025-01-01')", (tid, level, surface, provider))
        conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at) VALUES (1,'1','UNKNOWN','2026-12-01',1,1,2,'R32','sportsbet','2025','2025')")
    metadata.backfill_confirmed_metadata_for_date('2026-12-01')
    with get_connection() as conn:
        meta = _match_meta(conn, 1, '2026-12-01T10:00:00Z')
        assert (meta['tour'], meta['tournament_level'], meta['surface']) == ('ATP', 'ATP_250', 'clay')
        conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (3,'Soma Bay','ATP','jeff_sackmann','2025-2','2025','2025')")
        conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at) VALUES (3,'ATP','CHALLENGER','hard','jeff_sackmann',0,'2026-12-01T10:30:00Z','2026-12-01T10:30:00Z')")
    now[0] = '2026-12-01T11:00:00Z'
    metadata.backfill_confirmed_metadata_for_date('2026-12-01')
    with get_connection() as conn:
        assert _match_meta(conn, 1, '2026-12-01T10:00:00Z')['surface'] == 'clay'
        assert _match_meta(conn, 1, '2026-12-01T12:00:00Z')['surface'] is None
        assert _match_meta(conn, 1, '2026-12-01T12:00:00Z')['tournament_level'] == 'ATP_250'


def test_cli_price_migrates_old_database_before_backfill(tmp_path, monkeypatch, capsys):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources import confirmed_metadata
    from tennis_wc import cli, run, monitor
    from tennis_wc.sources import slate_audit
    from tennis_wc.model.features import feature_builder
    from tennis_wc.publish import report

    init_db()
    with get_connection() as conn:
        conn.execute('DROP TABLE historical_fixture_surfaces')
        conn.execute("INSERT INTO tournaments (id,name,tour,external_id,source_provider,created_at,updated_at) VALUES (1,'ATP Soma Bay Challenger','ATP','x','test','2026','2026')")
        conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at) VALUES (1,'x','ATP','2026-12-01',1,1,2,'R32','test','2026','2026')")
    monkeypatch.setattr(run, 'refresh_sources', lambda day, stages: stages.run('metadata_backfill', lambda: confirmed_metadata.backfill_confirmed_metadata_for_date(day)))
    monkeypatch.setattr(run, 'settle_backlog', lambda *_: None)
    monkeypatch.setattr(run, 'merge_identities', lambda: None)
    monkeypatch.setattr(run, 'predict_matches', lambda *_: {})
    monkeypatch.setattr(run, 'price_props', lambda *_: 0)
    monkeypatch.setattr(run, '_record_run', lambda *_: None)
    monkeypatch.setattr(run, 'readiness', lambda *a, **k: {})
    monkeypatch.setattr(slate_audit, 'audit_current_slate', lambda *a, **k: {'held': 0})
    monkeypatch.setattr(feature_builder, 'odds_coverage_for_date', lambda *_: {})
    monkeypatch.setattr(report, 'write_report', lambda *_: 'test')
    for name in ('silent_prop_families', 'market_group_coverage', 'stale_serve_history'):
        monkeypatch.setattr(monitor, name, lambda *_: [])
    cli.main(['price', '--date', '2026-12-01'])
    import json
    assert json.loads(capsys.readouterr().out)['source_errors'] == []
    with get_connection() as conn:
        assert conn.execute('SELECT count(*) FROM historical_fixture_surfaces').fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM tournament_levels WHERE source_provider='competition_name_heuristic'").fetchone()[0] == 1
