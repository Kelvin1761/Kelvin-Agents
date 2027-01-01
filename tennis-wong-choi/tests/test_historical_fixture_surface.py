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


def test_ml_surface_uses_same_version_as_props_without_changing_snapshot(tmp_path, monkeypatch):
    from tennis_wc.model import ml_alone
    from tennis_wc.model.features import feature_builder, ml_inputs
    from tennis_wc.pricing.props import _match_meta
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db

    configure_test_db(tmp_path, monkeypatch)
    init_db()
    with get_connection() as conn:
        conn.executescript("""
            INSERT INTO players (id,name,tour,source_provider,created_at,updated_at)
            VALUES (1,'A','ATP','test','2025','2025'), (2,'B','ATP','test','2025','2025');
            INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at)
            VALUES (1,'ATP Test Challenger','ATP','sportsbet','x','2025','2025');
            INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at)
            VALUES (1,'ATP','CHALLENGER',NULL,'competition_name_heuristic',0,'2025','2025');
            INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at,start_time_utc)
            VALUES (1,'1','ATP','2026-12-01',1,1,2,'R32','sportsbet','2025','2025','2026-12-01T12:00:00Z');
            INSERT INTO historical_fixture_surfaces (tournament_id,tour,season,match_date,competition_name,surface,raw_response_id,created_at)
            VALUES (1,'ATP','2026','2026-12-01','atptestchallenger','clay',0,'2026-12-01T08:00:00Z'),
                   (1,'ATP','2026','2026-12-01','atptestchallenger','',0,'2026-12-01T09:00:00Z'),
                   (1,'ATP','2026','2026-12-01','atptestchallenger','hard',0,'2026-12-01T12:00:00Z');
            """)
    monkeypatch.setattr(ml_alone, 'active', lambda: True)
    monkeypatch.setattr(ml_inputs, 'v2_probabilities', lambda *_: (.65, .6))
    for clock, expected in [('08:00', None), ('08:01', 'clay'), ('09:00', 'clay'),
                            ('09:01', None), ('12:00', None), ('12:01', None), ('08:01', 'clay')]:
        as_of = f'2026-12-01T{clock}:00Z'
        snapshot, _ = feature_builder.assemble_match_feature_snapshot(1, as_of=as_of)
        assert snapshot['match_context']['surface']['value'] is None
        assert snapshot['ml_alone_inputs'].get('surface') == expected
        if expected:
            assert snapshot['ml_alone_inputs']['surface_source'] == 'historical_fixture_surfaces'
        else:
            assert snapshot['ml_alone_inputs'] == {'missing': '缺場地'}
        if clock <= '12:00':
            with get_connection() as conn:
                assert _match_meta(conn, 1, as_of)['surface'] == expected

    with get_connection() as conn:
        conn.execute("UPDATE tournament_levels SET surface='Hard'")
    snapshot, _ = feature_builder.assemble_match_feature_snapshot(1, as_of='2026-12-01T08:01:00Z')
    assert snapshot['match_context']['surface']['value'] == 'Hard'
    assert snapshot['ml_alone_inputs']['surface'] == 'hard'
    assert snapshot['ml_alone_inputs']['surface_source'] == 'match_context'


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
        conn.executemany("INSERT INTO historical_fixture_surfaces (tournament_id,tour,season,match_date,competition_name,surface,raw_response_id,created_at) VALUES (1,'ATP',?,?,'atptestchallenger',?,0,?)", [('2026','2026-12-01','clay','2026-12-01T20:00:00Z'), ('2027','2027-12-01','hard','2027-12-01T09:00:00Z')])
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


def test_challenger_fallback_requires_same_name_and_meta_changes_are_versioned(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.pricing.props import _match_meta

    init_db()
    with get_connection() as conn:
        for pid in (1, 2):
            conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'ATP','test','2025','2025')", (pid, str(pid)))
        conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (1,'ATP Soma Bay Challenger','ATP','sportsbet','x','2025','2025')")
        conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at) VALUES (1,'1','ATP','2026-12-01',1,1,2,'R32','test','2025','2025')")
        conn.execute("INSERT INTO historical_fixture_surfaces (tournament_id,tour,season,match_date,competition_name,surface,raw_response_id,created_at) VALUES (1,'ATP','2026','2026-12-01','atpsomabaychallenger','clay',0,'2026-12-01T01:00:00Z')")
        assert _match_meta(conn, 1, '2026-12-01T02:00:00Z')['surface'] == 'clay'
        # Same ID, same day, renamed to another event: the old name's surface is not read.
        conn.execute("UPDATE tournaments SET name='ITF Antalya' WHERE id=1")
        assert _match_meta(conn, 1, '2026-12-01T02:00:00Z')['surface'] is None
        # Legacy row without a recorded name is ignored.
        conn.execute("UPDATE tournaments SET name='ATP Soma Bay Challenger' WHERE id=1")
        conn.execute("UPDATE historical_fixture_surfaces SET competition_name=NULL")
        assert _match_meta(conn, 1, '2026-12-01T02:00:00Z')['surface'] is None


def test_in_place_backfill_surface_change_is_invisible_to_earlier_as_of(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources import confirmed_metadata as cm
    from tennis_wc.pricing.props import _match_meta

    init_db()
    with get_connection() as conn:
        for pid in (1, 2):
            conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'WTA','test','2025','2025')", (pid, str(pid)))
        conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (1,'867-2026','WTA','x','x','2025','2025')")
        conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at) VALUES (1,'1','WTA','2026-11-23',1,1,2,'R32','test','2025','2025')")
        conn.execute("INSERT INTO tournament_levels (tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at,meta_changed_at) VALUES (1,'WTA','125',NULL,'curated_tournament_metadata',0,'2026-11-21T00:00:00Z','2026-11-21T00:00:00Z','2026-11-21T00:00:00Z')")
        # Row exists with no surface; entry says Clay so the pair does not match yet.
        assert _match_meta(conn, 1, '2026-11-22T00:00:00Z')['surface'] is None
        # Backfill in place: surface appears at 11-23T05:00 (created_at stays old).
        conn.execute("UPDATE tournament_levels SET surface='Clay', updated_at='2026-11-23T05:00:00Z', meta_changed_at='2026-11-23T05:00:00Z'")
        assert _match_meta(conn, 1, '2026-11-22T00:00:00Z')['surface'] is None
        assert _match_meta(conn, 1, '2026-11-23T04:00:00Z')['surface'] is None
        assert _match_meta(conn, 1, '2026-11-23T06:00:00Z')['surface'] == 'Clay'


def test_backfill_upsert_only_moves_meta_changed_at_when_values_change(tmp_path, monkeypatch):
    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.sources import confirmed_metadata as cm

    init_db()
    with get_connection() as conn:
        conn.execute("INSERT INTO tournaments (id,name,tour,source_provider,external_id,created_at,updated_at) VALUES (1,'867-2026','WTA','x','x','2025','2025')")
        for pid in (1, 2):
            conn.execute("INSERT INTO players (id,name,tour,source_provider,created_at,updated_at) VALUES (?,?,'WTA','test','2025','2025')", (pid, str(pid)))
        conn.execute("INSERT INTO matches (id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,round,source_provider,created_at,updated_at) VALUES (1,'1','WTA','2026-11-23',1,1,2,'R32','test','2025','2025')")
    monkeypatch.setattr(cm, 'utc_now', lambda: '2026-11-23T01:00:00Z')
    cm.backfill_confirmed_metadata_for_date('2026-11-23')
    monkeypatch.setattr(cm, 'utc_now', lambda: '2026-11-23T09:00:00Z')
    cm.backfill_confirmed_metadata_for_date('2026-11-23')
    with get_connection() as conn:
        r = conn.execute("SELECT * FROM tournament_levels WHERE source_provider='curated_tournament_metadata'").fetchone()
        assert r['created_at'] == '2026-11-23T01:00:00Z' and r['updated_at'] == '2026-11-23T09:00:00Z'
        assert r['meta_changed_at'] == '2026-11-23T01:00:00Z'
        conn.execute("UPDATE tournament_levels SET surface='Hard' WHERE id=?", (r['id'],))
    monkeypatch.setattr(cm, 'utc_now', lambda: '2026-11-23T12:00:00Z')
    cm.backfill_confirmed_metadata_for_date('2026-11-23')
    with get_connection() as conn:
        r = conn.execute("SELECT * FROM tournament_levels WHERE source_provider='curated_tournament_metadata'").fetchone()
        assert r['surface'] == 'Clay' and r['meta_changed_at'] == '2026-11-23T12:00:00Z'


def test_explicit_decision_does_not_take_live_positional_fallback(tmp_path, monkeypatch):
    import json
    from tennis_wc.model.features.feature_builder import assemble_match_feature_snapshot
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    configure_test_db(tmp_path, monkeypatch)
    init_db()
    with get_connection() as c:
        c.executescript("""
            INSERT INTO players(id,name,tour,source_provider,created_at,updated_at) VALUES
              (1,'Ann Smith','ATP','t','2025','2025'),(2,'Ben Chan','ATP','t','2025','2025');
            INSERT INTO tournaments(id,name,tour,source_provider,external_id,created_at,updated_at)
              VALUES (1,'ATP Test','ATP','t','x','2025','2025');
            INSERT INTO tournament_levels(tournament_id,tour,level,surface,source_provider,raw_response_id,created_at,updated_at)
              VALUES (1,'ATP','CHALLENGER','hard','t',0,'2025','2025');
            INSERT INTO matches(id,provider_match_id,tour,match_date,tournament_id,player_a_id,player_b_id,
              round,source_provider,created_at,updated_at,start_time_utc)
              VALUES (1,'1','ATP','2026-12-01',1,1,2,'R32','t','2025','2025','2026-12-01T10:00:00Z');
        """)
        for rid, hour, a, b in [(1, '07', 1.5, 2.6), (2, '09', 4.0, 1.3), (3, '11', 8.0, 1.1)]:
            stamp = f'2026-12-01T{hour}:00:00Z'
            raw = dict(event_id='1',player_a_name='Ann Smith',player_b_name='Ben Chan',player_a_odds=a,player_b_odds=b)
            c.execute("""INSERT INTO raw_api_responses(id,provider_name,endpoint,request_url_hash,request_params_json,
                      response_json,status_code,fetched_at,created_at) VALUES (?,'sportsbet','/odds','x','{}',?,200,?,?)""",
                      (rid,json.dumps(raw),stamp,stamp))
            c.execute("""INSERT INTO odds_snapshots(event_id,match_id,bookmaker,market,player_a_odds,player_b_odds,
                      source_provider,raw_response_id,fetched_at,created_at) VALUES ('1',1,'Sportsbet','match_winner',?,?,'sportsbet',?,?,?)""",
                      (a,b,rid,stamp,stamp))
    for _ in range(2):
        snapshot, _ = assemble_match_feature_snapshot(1, as_of='2026-12-01T08:00:00Z')
        assert snapshot['market']['player_a_odds']['value'] == 1.5
    assert assemble_match_feature_snapshot(1)[0]['market']['player_a_odds']['value'] == 8.0
    from tennis_wc.store.markets import record_market_capture
    with get_connection() as c:
        record_market_capture(c, 1, {"event_id":"1", "bookmaker":"Sportsbet", "listed":False},
                              "sportsbet", 4, "2026-12-01T08:30:00Z", "market_odds_snapshots")
    assert assemble_match_feature_snapshot(1, as_of='2026-12-01T08:00:00Z')[0]['market']['player_a_odds']['value'] == 1.5
    assert assemble_match_feature_snapshot(1, as_of='2026-12-01T08:31:00Z')[0]['market']['errors']
    with get_connection() as c:
        c.execute("UPDATE matches SET fixture_status='NOT_LISTED' WHERE id=1")
    assert assemble_match_feature_snapshot(1, as_of='2026-12-01T08:00:00Z')[0]['market']['errors']
