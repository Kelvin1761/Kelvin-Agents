"""Result fetching and the settlement backlog."""
from __future__ import annotations


def test_result_name_matching_requires_confident_pair_match(tmp_path, monkeypatch):
    from conftest import configure_test_db

    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.settle.results import _match_by_names

    init_db()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO players (id, name, tour, source_provider, created_at, updated_at)
            VALUES
                (1, 'Ben Shelton', 'ATP', 'sportsbet', 'now', 'now'),
                (2, 'Nick Kyrgios', 'ATP', 'sportsbet', 'now', 'now')
            """
        )
        conn.execute(
            """
            INSERT INTO tournaments (id, name, tour, external_id, source_provider, created_at, updated_at)
            VALUES (1, 'Halle', 'ATP', 'halle', 'sportsbet', 'now', 'now')
            """
        )
        conn.execute(
            """
            INSERT INTO matches (
                id, provider_match_id, tour, match_date, tournament_id,
                player_a_id, player_b_id, round, source_provider, created_at, updated_at
            )
            VALUES (1, 'm1', 'ATP', '2026-06-16', 1, 1, 2, 'R32', 'sportsbet', 'now', 'now')
            """
        )
        conn.commit()  # _match_by_names opens its own connection; commit so it sees the rows

        assert _match_by_names(conn, "2026-06-16", "Taylor Fritz", "Zizou Bergs") is None
        assert _match_by_names(conn, "2026-06-16", "B. Shelton", "N. Kyrgios")["id"] == 1




def test_local_history_resolver_backfills_pending_match_result(tmp_path, monkeypatch):
    from conftest import configure_test_db

    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.settle.results import _resolve_pending_from_player_history

    init_db()
    with get_connection() as conn:
        conn.execute(
            """
            INSERT INTO players (
                id, name, tour, source_provider, raw_response_id, created_at, updated_at
            )
            VALUES
                (1, 'Anna Example', 'WTA', 'sportsbet', NULL, 'now', 'now'),
                (2, 'Beth Sample', 'WTA', 'sportsbet', NULL, 'now', 'now')
            """
        )
        conn.execute(
            """
            INSERT INTO tournaments (
                id, name, tour, external_id, source_provider, raw_response_id, created_at, updated_at
            )
            VALUES (1, 'Nottingham', 'WTA', 'nottingham', 'sportsbet', NULL, 'now', 'now')
            """
        )
        conn.execute(
            """
            INSERT INTO matches (
                id, provider_match_id, market_event_id, tour, match_date, tournament_id,
                player_a_id, player_b_id, round, source_provider, raw_response_id,
                created_at, updated_at
            )
            VALUES (1, 'sportsbet-evt-1', 'evt-1', 'WTA', '2026-06-16', 1,
                    1, 2, 'R32', 'sportsbet', NULL, 'now', 'now')
            """
        )
        conn.execute(
            """INSERT INTO prop_tracker (prop_key, match_id, match_date, match_label, market_key, line,
                   selection, decimal_odds, stake_units, is_value, result_status, recorded_at, updated_at)
               VALUES ('k', 1, '2026-06-16', 'A vs B', 'player_win_a_set_2', 0.5, 'Yes', 2.1, 1, 1,
                       'PENDING', 'now', 'now')"""
        )
        conn.execute(
            """
            INSERT INTO player_match_history (
                provider_match_id, player_id, opponent_id, tour, match_date,
                surface, tournament_external_id, tournament_level, round, format,
                won, source_provider, raw_response_id, created_at
            )
            VALUES ('hist-1', 2, 1, 'WTA', '2026-06-16',
                    'Grass', 'nottingham', 'WTA_250', 'R32', 'BO3',
                    1, 'local_fixture', 1, 'now')
            """
        )
        conn.commit()  # resolver opens its own connection; commit so setup is visible

    assert _resolve_pending_from_player_history("2026-06-16") == 1
    with get_connection() as conn:
        result = conn.execute(
            "SELECT winner_player_id, source_provider FROM match_results WHERE match_id = 1"
        ).fetchone()

    assert result["winner_player_id"] == 2
    assert result["source_provider"] == "local_history_resolver"




def test_the_settlement_backlog_sweeps_the_newest_dates_first(tmp_path, monkeypatch):
    """The cap drops the oldest dates, never the freshest (2026-08-10 it did the opposite)."""
    from conftest import configure_test_db

    configure_test_db(tmp_path, monkeypatch)
    from tennis_wc import run
    from tennis_wc.store.db import get_connection
    from tennis_wc.store.migrations import init_db
    from tennis_wc.settle import results

    init_db()
    with get_connection() as conn:
        for match_date in ("2026-07-20", "2026-08-07", "2026-08-08", "2026-08-09"):
            conn.execute(
                """INSERT INTO prop_tracker (prop_key, match_id, match_date, match_label, market_key, line,
                       selection, decimal_odds, stake_units, is_value, result_status, recorded_at, updated_at)
                   VALUES (?, 1, ?, 'A vs B', 'player_win_a_set_1', 0.5, 'Yes', 2.0, 1.0, 1, 'PENDING',
                           'now', 'now')""", (f"k-{match_date}", match_date))
    seen = []
    monkeypatch.setattr(results, "fetch_results_for_date", lambda day: seen.append(day) or {})
    summary = run.settle_backlog("2026-08-11", max_dates=3)
    assert seen == ["2026-08-09", "2026-08-08", "2026-08-07"]
    assert summary["skipped_dates"] == ["2026-07-20"]


def test_composite_date_audit_keeps_partial_fetch_out_of_settlement(monkeypatch):
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer

    class Provider:
        provider_name = 'synthetic'
        def fetch_historical_matches(self, start, end):
            if start == '2026-01-01':
                raise RuntimeError('synthetic private details')
            return [{'won': True}]

    seen = []
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: Provider())
    monkeypatch.setattr(results, '_store_result_rows', lambda date, rows, provider: seen.append(list(rows)) or 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *args: {})
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', lambda day: {})
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results', lambda day: {})
    out = results.fetch_results_for_date('2026-01-02')
    assert out['lookup_audit'] == [
        {'date': '2026-01-02', 'state': 'ok', 'rows': 1},
        {'date': '2026-01-01', 'state': 'error', 'rows': None, 'error': 'RuntimeError'},
        {'date': '2026-01-03', 'state': 'ok', 'rows': 1}]
    assert len(seen[0]) == 2 and out['lookup_rows_seen'] == 2
    assert 'private details' not in repr(out['lookup_audit'])
    observations = out['source_observations']
    assert [x['state'] for x in observations[:3]] == ['nonempty', 'failed', 'nonempty']
    assert [x['discarded_rows'] for x in observations[:3]] == [0, None, 0]
    assert 'private details' not in repr(observations)


def test_fetch_diagnostic_distinguishes_errors_empty_and_unknown():
    from tennis_wc.run import _result_fetch_diagnostic
    assert _result_fetch_diagnostic(None)['state'] == 'unknown'
    assert _result_fetch_diagnostic({})['state'] == 'unknown'
    assert _result_fetch_diagnostic({'rows_seen': 0})['state'] == 'no_rows_observed'
    assert _result_fetch_diagnostic({'rows_seen': 1})['state'] == 'data_seen'
    out = _result_fetch_diagnostic({'rows_seen': 1, 'error': 'secret',
        'tennismylife': {'error': 'secret'}, 'tennisexplorer': {'errors': [{'error': 'secret'}, {'error': 'secret'}]}})
    assert out['state'] == 'source_error' and out['source_errors'] == 4
    assert out['errors_by_source'] == {'composite': 1, 'tennismylife': 1, 'tennisexplorer': 2}
    assert 'secret' not in repr(out)


def test_composite_empty_days_recorded_without_guessing_fallback(monkeypatch):
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer
    class Provider:
        provider_name = 'synthetic'
        def fetch_historical_matches(self, start, end): return []
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: Provider())
    monkeypatch.setattr(results, '_store_result_rows', lambda *a: 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *a: {})
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', lambda day: {})
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results', lambda day: {})
    out = results.fetch_results_for_date('2026-01-02')
    assert [x['state'] for x in out['lookup_audit']] == ['empty'] * 3
    assert results._result_lookup_dates('2026-01-02') == [x['date'] for x in out['lookup_audit']]
    assert [x['state'] for x in out['source_observations'][:3]] == ['empty'] * 3
    assert [x['discarded_rows'] for x in out['source_observations'][:3]] == [0] * 3


def test_source_observations_are_per_attempt_fixed_and_do_not_copy_private_content():
    from tennis_wc.settle.results import _source_observations
    result = {'provider': 'composite', 'error': 'PRIVATE', 'lookup_audit': [
        {'date': '2026-01-02', 'state': 'ok', 'rows': 3},
        {'date': '2026-01-01', 'state': 'empty', 'rows': 0},
        {'date': '2026-01-03', 'state': 'error', 'rows': None}],
        'tennismylife': {'files': 1, 'rows_seen': 5, 'results_imported': 2, 'errors': ['PRIVATE']},
        'tennisexplorer': {'rows_parsed': 0, 'imported': 0, 'errors': []}}
    first = _source_observations('2026-01-02', result, '2026-01-03T00:00:00Z')
    second = _source_observations('2026-01-02', result, '2026-01-03T00:01:00Z')
    assert [o['state'] for o in first] == ['nonempty', 'empty', 'failed', 'partial', 'empty']
    assert [o['discarded_rows'] for o in first[:3]] == [0, 0, None]
    assert first[0]['rows'] == second[0]['rows'] == 3
    assert all(set(o) == {'source', 'date', 'target_date', 'date_role', 'observed_at',
                          'state', 'rows', 'discarded_rows', 'imported_rows'} for o in first)
    assert 'PRIVATE' not in repr(first)
    result['tennismylife'] = {'files': 0, 'rows_seen': 0, 'results_imported': 0, 'errors': []}
    assert _source_observations('2026-01-02', result, '2026-01-03T00:00:00Z')[3]['state'] == 'unknown'


def test_observation_errors_do_not_change_fetch_or_settlement(monkeypatch):
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer
    class Provider:
        provider_name = 'composite'
        def fetch_historical_matches(self, start, end): return []
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: Provider())
    monkeypatch.setattr(results, '_store_result_rows', lambda *a: 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *a: {})
    monkeypatch.setattr(results, '_source_observations', lambda *a, **kw: (_ for _ in ()).throw(ValueError('private')))
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', lambda day: {})
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results', lambda day: {})
    out = results.fetch_results_for_date('2026-01-02')
    assert out['source_observations'] == [] and out['error'] is None and out['lookup_rows_seen'] == 0
    assert out['source_observations_error'] == 'ValueError'


def test_each_fetch_failure_position_keeps_partial_rows_out(monkeypatch):
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer
    days = ['2026-01-02', '2026-01-01', '2026-01-03']
    seen = []
    class Provider:
        provider_name = 'composite'
        fail_day = None
        def fetch_historical_matches(self, start, end):
            if start == self.fail_day:
                raise RuntimeError('hidden')
            return [{'won': True}]
    provider = Provider()
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: provider)
    monkeypatch.setattr(results, '_store_result_rows', lambda day, rows, source: seen.append(list(rows)) or 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *a: {})
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', lambda day: {})
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results', lambda day: {})
    for i, day in enumerate(days):
        provider.fail_day = day
        obs = results.fetch_results_for_date('2026-01-02')['source_observations'][:3]
        assert [x['state'] for x in obs] == ['nonempty'] * i + ['failed'] + ['nonempty'] * (2 - i)
        assert [x['discarded_rows'] for x in obs] == [0] * i + [None] + [0] * (2 - i)
    assert [len(rows) for rows in seen] == [2, 2, 2]


def test_empty_message_exception_records_discarded_and_date_error_stays_safe(monkeypatch):
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer
    class Provider:
        provider_name = 'composite'
        def fetch_historical_matches(self, start, end):
            if start == '2026-01-01':
                raise TimeoutError()
            return [{'won': True}]
    received = []
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: Provider())
    monkeypatch.setattr(results, '_store_result_rows', lambda day, rows, source: received.append(list(rows)) or 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *a: {})
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', lambda day: {})
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results', lambda day: {})
    out = results.fetch_results_for_date('2026-01-02')
    assert out['error'] == 'TimeoutError' and out['source_observations'][0]['discarded_rows'] == 0
    assert out['source_observations'][1]['state'] == 'failed'
    monkeypatch.setattr(results, '_result_lookup_dates', lambda day: (_ for _ in ()).throw(ValueError()))
    out = results.fetch_results_for_date('2026-01-02')
    assert out['lookup_dates'] == ['2026-01-02'] and out['source_observations'] == []
    assert [len(rows) for rows in received] == [2, 0]


def test_fetch_diagnostic_rejects_malformed_metadata_and_keeps_fallback_signal():
    from tennis_wc.run import _result_fetch_diagnostic
    assert _result_fetch_diagnostic({'rows_seen': 0, 'tennisexplorer': {'imported': 1}})['state'] == 'data_seen'
    assert _result_fetch_diagnostic({'rows_seen': 0, 'lookup_audit': None})['state'] == 'no_rows_observed'
    out = _result_fetch_diagnostic({'rows_seen': 0, 'lookup_audit': [{'date': 'private details', 'state': 'ok', 'rows': 1}]})
    assert out['lookup_audit'] == [] and 'private details' not in repr(out)


def test_invalid_provider_shapes_are_failed_attempts_and_keep_fallbacks(monkeypatch):
    from tennis_wc.run import _result_fetch_diagnostic
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer
    calls = []
    class Provider:
        provider_name = 'composite'
        def fetch_historical_matches(self, start, end):
            return [{'won': True}] if start == '2026-01-02' else self.response
    p = Provider()
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: p)
    monkeypatch.setattr(results, '_store_result_rows', lambda d, rows, provider: calls.append(rows) or 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *a: {})
    def raises(day):
        raise TimeoutError()
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', raises)
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results',
                        lambda day: {'imported': 2, 'rows_parsed': 2})
    for invalid in ({}, '', 'private', {'bad': True}, None, [None], (3,), iter([{'won': True}])):
        p.response = invalid
        out = results.fetch_results_for_date('2026-01-02')
        assert calls[-1] == [{'won': True}] and out['error'] == 'TypeError'
        assert out['tennismylife']['error'] == 'TimeoutError' and 'tennisexplorer' not in out
        assert [o['state'] for o in out['source_observations']] == [
            'nonempty','failed','failed','failed']
        assert out['source_observations'][0]['discarded_rows'] == 0
        evidence = _result_fetch_diagnostic(out)
        assert evidence['source_errors'] == 5 and evidence['state'] == 'source_error'
        assert 'private' not in repr(evidence)
    p.response = ()
    out = results.fetch_results_for_date('2026-01-02')
    assert calls[-1] == [{'won': True}] and out['error'] is None


def test_empty_exception_and_malformed_counts_audit_stay_unverified():
    from tennis_wc.run import _result_fetch_diagnostic as diagnostic
    from tennis_wc.settle.results import _source_observations
    day = '2026-01-02'
    for error in ('', 'private'):
        result = diagnostic({'error': error, 'tennismylife': {'error': error}, 'rows_seen': 4})
        assert result['source_errors'] == 2 and result['errors_by_source']['composite'] == 1
        assert result['state'] == 'source_error' and 'private' not in repr(result)
    for bad in (True, 0.5, -1, float('nan'), float('inf'), 10_000_001, '1'):
        assert diagnostic({'rows_seen': bad})['state'] == 'unknown'
        assert diagnostic({'tennisexplorer': {'imported': bad}})['state'] == 'unknown'
    def event(state,rows=None):
        return {'date': day, 'state': state, 'rows': rows}
    for state in ([], {}, 1, None, 'PRIVATE'):
        obj = {'rows_seen': 2,'lookup_audit':[event(state)]}
        result = diagnostic(obj)
        assert result['lookup_audit'] == [] and result['state'] == 'unknown'
        assert 'PRIVATE' not in repr(result)
    assert diagnostic({'lookup_audit':[event('error')], 'rows_seen':1})['source_errors'] == 1
    assert diagnostic({'error':'', 'lookup_audit':[event('error')]})['source_errors'] == 1
    assert diagnostic({'lookup_audit':[event('not_attempted')],'rows_seen': 0})['state'] == 'unknown'
    assert diagnostic({'tennisexplorer':{'rows_skipped': 2,'rows_parsed': 1}})['state'] == 'partial'
    obs = _source_observations(day, {'tennisexplorer': {'rows_parsed': 0, 'error': ''},
                                     'lookup_audit': [{'date': [], 'state': 'ok', 'rows': 1}]}, 'test')
    assert obs[-1]['state'] == 'failed' and obs[0]['state'] == 'unknown'


def test_composite_cannot_imply_full_coverage_without_dated_audit():
    from tennis_wc.run import _result_fetch_diagnostic as check
    days = ['2026-01-02', '2026-01-01','2026-01-03']
    good = dict(provider='composite',rows_seen=1,lookup_dates=days,
                lookup_audit=[dict(date=d,state='ok',rows=1) for d in days])
    assert check(good)['state'] == 'data_seen'
    assert check(dict(good,lookup_dates=days[::-1]))['state'] == 'unknown'
    assert check(dict(good,lookup_audit=None))['state'] == 'unknown'
    assert check(dict(good,lookup_audit=good['lookup_audit'][:2]))['state'] == 'unknown'


def test_espn_settlement_reports_scoreboard_timeout(monkeypatch):
    from tennis_wc.sources.providers import espn_provider
    from tennis_wc.settle import results
    from types import SimpleNamespace
    provider = espn_provider.EspnTennisProvider()
    monkeypatch.setattr(espn_provider, 'get_json', lambda *a, **k: (_ for _ in ()).throw(TimeoutError()))
    provider.fetch_historical_matches_strict = lambda a, b: provider.fetch_historical_matches(a, b, strict=True)
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: provider)
    monkeypatch.setattr(results, '_store_result_rows', lambda *a: 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *a: {})
    import tennis_wc.sources.ingest_tennismylife as tml
    import tennis_wc.sources.ingest_tennisexplorer as te
    monkeypatch.setattr(tml, 'ingest_tennismylife_results', lambda *a: {})
    monkeypatch.setattr(te, 'ingest_tennisexplorer_results', lambda *a: {})
    output = results.fetch_results_for_date('2026-12-20')
    assert output['error'] == 'TimeoutError'
    assert output['lookup_audit'][0]['state'] == 'error'
    assert output['source_observations'][0]['state'] == 'failed'


def test_unmatched_counts_only_target_day_imports(monkeypatch):
    from contextlib import nullcontext
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer

    class Provider:
        provider_name = 'synthetic'
        def fetch_historical_matches(self, start, end):
            return [{'won': True, 'player_name': 'Missing' if start == '2026-01-02' else 'Found', 'opponent_name': 'Other'}] if start != '2026-01-03' else []
    class Conn:
        def execute(self, *args):
            pass
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: Provider())
    monkeypatch.setattr(results, 'get_connection', lambda: nullcontext(Conn()))
    monkeypatch.setattr(results, '_match_by_names', lambda c, d, p, o: None if p == 'Missing' else {'id': 1, 'player_a_id': 1, 'player_b_id': 2, 'player_a_name': 'Found'})
    monkeypatch.setattr(results, '_result_score_json', lambda *args: None)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *args: {})
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', lambda day: {})
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results', lambda day: {})
    for _ in range(2):
        out = results.fetch_results_for_date('2026-01-02')
        assert out['imported'] == 1
        assert out['unmatched'] == 1


def test_retired_tennisexplorer_not_fetched_for_result_retries(monkeypatch):
    from tennis_wc.settle import results
    from tennis_wc.sources import ingest_tennismylife, ingest_tennisexplorer

    class Provider:
        provider_name = 'composite'
        def fetch_historical_matches(self, start, end):
            return []

    calls = []
    monkeypatch.setattr(results, 'get_tennis_provider', lambda: Provider())
    monkeypatch.setattr(results, '_store_result_rows', lambda *args: 0)
    monkeypatch.setattr(results, '_resolve_pending_match_results', lambda *args: {})
    monkeypatch.setattr(ingest_tennismylife, 'ingest_tennismylife_results', lambda day: {})
    monkeypatch.setattr(ingest_tennisexplorer, 'ingest_tennisexplorer_results', lambda day: calls.append(day) or {})
    for day in ('2026-12-16', '2026-12-16', '2026-12-17'):
        results.fetch_results_for_date(day)
    assert calls == []
