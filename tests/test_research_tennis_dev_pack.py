import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '.agents/skills'))
from shared_wong_choi import research_tennis_dev_pack as m


def test_seal_rejects_wrong_census(monkeypatch):
    monkeypatch.setattr(m, 'read_split', lambda *_: {'keys': ['1'], 'keys_sha256': m.KEYS_HASH,
                        'source_summary': {'settlement_cutoff': m.CUTOFF}})
    with pytest.raises(ValueError, match='seal or cutoff'):
        m._keys(Path('/unused'))


def test_aggregate_scope_and_read_only(tmp_path, monkeypatch):
    db = tmp_path / 'test.db'
    con = sqlite3.connect(db)
    con.executescript('''
        CREATE TABLE featured_picks(id INTEGER, match_id INTEGER, match_date TEXT, start_time_utc TEXT, featured_at TEXT);
        CREATE TABLE fixture_observations(id INTEGER, match_id INTEGER, fixture_json TEXT, observed_at TEXT);
        CREATE TABLE market_odds_snapshots(id INTEGER, event_id TEXT, match_id INTEGER, bookmaker TEXT, market_key TEXT, market_name TEXT, selection_name TEXT, selection_side TEXT, line REAL, odds REAL, source_provider TEXT, raw_response_id INTEGER, fetched_at TEXT, created_at TEXT);
        CREATE TABLE feature_snapshots(id INTEGER, match_id INTEGER, player_id INTEGER, feature_set_version TEXT, features_json TEXT, provenance_json TEXT, data_quality_score INTEGER, created_at TEXT);
    ''')
    con.executemany('INSERT INTO featured_picks VALUES (?,?,?,?,?)', [
        (1, 10, '2026-11-01', '2026-11-01T12:00:00Z', '2026-11-01T11:00:00Z'),
        (2, 20, '2026-12-10', '2026-12-10T12:00:00Z', '2026-12-10T11:00:00Z')])
    fixture = {'start_time_utc': '2026-11-01T12:00:00Z', 'player_a_id': 1, 'player_b_id': 2,
               'player_a_name': 'private name', 'player_b_name': 'other private name', 'market_event_id': 'secret'}
    con.execute('INSERT INTO fixture_observations VALUES (?,?,?,?)', (1, 10, json.dumps(fixture), '2026-11-01T10:00:00Z'))
    con.commit(); con.close()
    before = db.read_bytes()
    monkeypatch.setattr(m, '_keys', lambda _: [1])
    result = m.inspect(tmp_path, db)
    assert result['counts']['fixture_timing_exists'] == 1
    assert result['counts']['fixture_identity_consistent'] == 1
    assert result['pit_dataset_ready'] is result['screen_authorized'] is False
    assert 'private name' not in json.dumps(result) and 'secret' not in json.dumps(result)
    assert db.read_bytes() == before


def test_timestamp_and_fixture_fail_closed(tmp_path, monkeypatch):
    db = tmp_path / 'test.db'
    con = sqlite3.connect(db)
    con.executescript('''CREATE TABLE featured_picks(id INTEGER, match_id INTEGER, match_date TEXT, start_time_utc TEXT, featured_at TEXT);
       CREATE TABLE fixture_observations(id INTEGER, match_id INTEGER, fixture_json TEXT, observed_at TEXT);''')
    con.executemany('INSERT INTO featured_picks VALUES (?,?,?,?,?)', [
        (1, 10, '2026-11-01', '2026-11-01T12:00:00Z', '2026-11-01T12:00:00Z'),
        (2, 20, '2026-11-01', '2026-11-01T12:00:00Z', '2026-11-01T11:00:00Z')])
    con.execute('INSERT INTO fixture_observations VALUES (?,?,?,?)', (1, 20, '{}', '2026-11-01T10:00:00Z'))
    con.commit(); con.close()
    monkeypatch.setattr(m, '_keys', lambda _: [1, 2])
    result = m.inspect(tmp_path, db)
    assert result['counts']['invalid_pick_time'] == 1
    assert result['counts']['fixture_timing_missing'] == 1


def test_bad_fixture_duplicate_players_and_late_observation(tmp_path, monkeypatch):
    db = tmp_path / 'test.db'
    con = sqlite3.connect(db)
    con.executescript('''CREATE TABLE featured_picks(id INTEGER, match_id INTEGER, match_date TEXT, start_time_utc TEXT, featured_at TEXT);
       CREATE TABLE fixture_observations(id INTEGER, match_id INTEGER, fixture_json TEXT, observed_at TEXT);''')
    con.execute('INSERT INTO featured_picks VALUES (1, 10, ?, ?, ?)',
                ('2026-11-01', '2026-11-01T12:00:00Z', '2026-11-01T11:00:00Z'))
    data = {'start_time_utc': '2026-11-01T12:00:00Z', 'player_a_id': 1, 'player_b_id': 1}
    con.executemany('INSERT INTO fixture_observations VALUES (?,?,?,?)', [
        (1, 10, json.dumps(data), '2026-11-01T10:00:00Z'),
        (2, 10, '{malformed', '2026-11-01T10:00:00Z'),
        (3, 10, json.dumps(data), '2026-11-01T11:00:00Z')])
    con.commit(); con.close()
    monkeypatch.setattr(m, '_keys', lambda _: [1])
    counts = m.inspect(tmp_path, db)['counts']
    assert counts['fixture_timing_missing'] == 1
    assert counts['fixture_gap_duplicate_player'] == 1
    assert counts['fixture_gap_malformed_or_incomplete'] == 1
    assert counts['fixture_gap_not_before_decision'] == 1


def test_schema_corruption_fails_closed(tmp_path, monkeypatch):
    db = tmp_path / 'empty.db'
    sqlite3.connect(db).close()
    monkeypatch.setattr(m, '_keys', lambda _: [1])
    with pytest.raises(sqlite3.DatabaseError):
        m.inspect(tmp_path, db)


def test_quote_rejects_wrong_event_and_late_raw():
    from shared_wong_choi.research_tennis_source import _Reader, TennisSourcePolicy, SourceExcluded, _time
    policy = TennisSourcePolicy('2020-01-01', '2026-11-30', m.CUTOFF, ('overall_elo',), 100, 100)
    reader = _Reader(None, policy, lambda: None)
    quote = {'line': None, 'odds': 2.0, 'raw_response_id': 1, 'selection_name': 'A', 'fetched_at': '2026-11-01T10:00:00Z', 'created_at': '2026-11-01T10:00:00Z', 'id': 1}
    raw = {'provider_name': 'sportsbet', 'response_json': json.dumps({'event_id': 'wrong'}), 'fetched_at': '2026-11-01T10:00:00Z', 'created_at': '2026-11-01T10:00:00Z'}
    reader.raw = lambda _: raw
    with pytest.raises(SourceExcluded, match='raw_event_identity_mismatch'):
        reader.quote(quote, {'market_event_id': 'right'}, ['a', 'b'], _time('2026-11-01T12:00:00Z'))


def test_sql_query_uses_bound_parameter(tmp_path):
    db = tmp_path / 'bind.db'
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    con.execute('CREATE TABLE records(id TEXT)')
    con.execute('INSERT INTO records VALUES (?)', ('1',))
    assert m._rows(con, 'SELECT id FROM records WHERE id=?', ("1' OR 1=1 --",)) == []
    assert m._rows(con, 'SELECT id FROM records WHERE id=?', ('1',)) == [{'id': '1'}]
    con.close()


def test_feature_provenance_after_decision_rejected():
    from shared_wong_choi.research_tennis_source import _Reader, TennisSourcePolicy, SourceExcluded, _time
    policy = TennisSourcePolicy('2020-01-01', '2026-11-30', m.CUTOFF, ('overall_elo',), 86400, 86400)
    reader = _Reader(None, policy, lambda: None)
    reader.raw = lambda _: {'provider_name': 'sportsbet', 'endpoint': 'x', 'response_json': '{}',
                            'fetched_at': '2026-11-01T11:01:00Z', 'created_at': '2026-11-01T11:01:00Z'}
    provenance = {'warnings': [], 'raw_response_id': 1, 'source_provider': 'sportsbet', 'source_endpoint': 'x',
                  'source_timestamp': '2026-11-01T11:01:00Z', 'calculated_at': '2026-11-01T11:02:00Z'}
    snapshot = {'player_id': 1, 'features_json': json.dumps({'id': {'value': 1}, 'name': 'a',
                'overall_elo': {'value': 1500, 'provenance': provenance}})}
    with pytest.raises(SourceExcluded, match='future_or_mismatched_feature_source'):
        reader.features(snapshot, 'a', _time('2026-11-01T11:00:00Z'))


def test_raw_quote_after_start_rejected():
    from shared_wong_choi.research_tennis_source import _Reader, TennisSourcePolicy, SourceExcluded, _time
    policy = TennisSourcePolicy('2020-01-01', '2026-11-30', m.CUTOFF, ('overall_elo',), 100, 100)
    reader = _Reader(None, policy, lambda: None)
    event = {'event_id': 'x', 'bookmaker': 'Sportsbet', 'player_a_name': 'a', 'player_b_name': 'b',
             'start_time_utc': '2026-11-01T12:00:00Z', 'markets': [{'market_key': 'match_winner',
             'selections': [{'selection_name': 'a', 'odds': 2}, {'selection_name': 'b', 'odds': 2}]}]}
    reader.raw = lambda _: {'provider_name': 'sportsbet', 'response_json': json.dumps(event),
                            'fetched_at': '2026-11-01T10:00:00Z', 'created_at': '2026-11-01T12:00:00Z'}
    quote = {'line': None, 'odds': 2, 'raw_response_id': 1, 'selection_name': 'a',
             'fetched_at': '2026-11-01T10:00:00Z', 'created_at': '2026-11-01T10:00:00Z', 'id': 1}
    with pytest.raises(SourceExcluded, match='price_not_verifiably_pre_start'):
        reader.quote(quote, {'market_event_id': 'x'}, ['a', 'b'], _time('2026-11-01T12:00:00Z'))
