import hashlib
import json
import sys
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_sealed_extract as extract
import learning_snapshot_observer as observer


@pytest.fixture(autouse=True)
def fixture_history(tmp_path, monkeypatch):
    import learning_split
    db = tmp_path / 'fixtures.db'
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind DEFAULT 'REFRESH')")
        conn.execute('INSERT INTO fixture_observations (match_id, fixture_json, observed_at) VALUES (?, ?, ?)',
                     (1, json.dumps({'start_time_utc': '2026-12-09T15:00:00Z'}), '2026-12-09T11:00:00Z'))
    monkeypatch.setattr(learning_split, '_tennis_db', lambda: db)


def snapshot(start='2026-12-09T15:00:00Z', decision='2026-12-09T12:00:00Z', status='ok', comparison=False):
    key = {'match_id': 1, 'prop_id': 10}
    data = {'match_date': '2026-12-09', 'decided_at': decision,
            'events': [{'event_id': 1, 'status': status, 'start_utc': start, 'observed_at': '2026-12-09T11:00:00Z'}],
            'picks': [{'event_id': 1, 'prop_id': 10, 'arm': 'live', 'priced_at': '2026-12-09T11:59:59Z', 'quote_at': '2026-12-09T11:59:58Z'}]}
    raw = json.dumps(data).encode()
    manifest = {'domain': 'tennis', 'event_id': data['match_date'], 'created_at': decision,
                'append_only': True, 'files': [{'name': 'learning_seal.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}
    return {'entity_key': key, 'manifest_bytes': json.dumps(manifest).encode(),
            'sources': {'learning_seal.json': raw}, 'comparison_only': comparison}


def run(items):
    return extract.extract_tennis_samples('featured:精選', items, registered_at='2026-12-09T10:00:00Z')


def test_normal_and_late_witness(monkeypatch):
    def witness(domain, sha, start, **kwargs):
        at = datetime(2026, 12, 9, 13, tzinfo=timezone.utc)
        return at if at < start else None
    monkeypatch.setattr(observer, 'first_observation', witness)
    assert len(run([snapshot()])['samples']) == 1
    result = run([snapshot(start='2026-12-09T12:30:00Z')])
    assert not result['samples'] and result['excluded']['no_witness'] == 1


def test_earlier_reschedule_excludes_old_version(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    result = run([snapshot(), snapshot(start='2026-12-09T12:30:00Z', comparison=True)])
    assert not result['samples'] and result['excluded']['order'] == 1


@pytest.mark.parametrize('status', ['conflict', 'missing'])
def test_unavailable_status_never_admitted_and_time_affects_cutoff(monkeypatch, status):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    result = run([snapshot(), snapshot(start='2026-12-09T12:30:00Z', status=status)])
    assert not result['samples']
    assert result['excluded']['order'] == 1 and result['excluded']['unavailable'] == 1
    assert not run([snapshot(start=None, status=status)])['samples']


def test_observer_discovers_tennis_manifest(tmp_path):
    for name in ('Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing',
                 'Wong Choi NBA Analysis', 'Wong Choi Tennis Analysis'):
        (tmp_path / name).mkdir(parents=True)
    manifest = tmp_path / 'Wong Choi Tennis Analysis/2026-12-09/Learning_Snapshots/run/version/manifest.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{}')
    assert list(observer.manifests(tmp_path)) == [('tennis', manifest, manifest.relative_to(tmp_path).as_posix())]


def test_observer_records_first_tennis_witness(tmp_path, monkeypatch):
    from datetime import timedelta
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path / 'witness')
    for name in ('Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing',
                 'Wong Choi NBA Analysis', 'Wong Choi Tennis Analysis'):
        (tmp_path / name).mkdir(parents=True)
    manifest = tmp_path / 'Wong Choi Tennis Analysis/2026-12-09/Learning_Snapshots/run/version/manifest.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{}')
    now = datetime.now(timezone.utc)
    assert observer.observe(data_root=tmp_path, now=now) == 1
    assert observer.observe(data_root=tmp_path, now=now) == 0
    sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert observer.first_observation('tennis', sha, now + timedelta(hours=1), decision_at=now) == now


def test_zero_pick_correction_and_conflict_candidates_set_cutoff(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    correction = snapshot(comparison=True, status='conflict', start=None)
    data = json.loads(correction['sources']['learning_seal.json'])
    data['picks'] = []
    data['events'][0]['candidate_starts'] = ['2026-12-09T12:30:00Z', '2026-12-09T15:00:00Z']
    raw = json.dumps(data).encode()
    manifest = json.loads(correction['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    correction.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    assert run([snapshot(), correction])['excluded']['order'] == 1


def test_future_or_missing_price_excluded(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    for price in ('2026-12-09T12:00:01Z', None):
        item = snapshot()
        data = json.loads(item['sources']['learning_seal.json'])
        data['picks'][0]['priced_at'] = price
        raw = json.dumps(data).encode()
        manifest = json.loads(item['manifest_bytes'])
        manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
        item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
        assert not run([item])['samples']


@pytest.mark.parametrize('price', ['2026-12-09T12:00:00.050Z', '2026-12-09T12:00:00.500Z'])
def test_price_same_second_as_decision_is_excluded(monkeypatch, price):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    item = snapshot(decision='2026-12-09T12:00:00.100Z')
    data = json.loads(item['sources']['learning_seal.json'])
    data['picks'][0]['priced_at'] = price
    raw = json.dumps(data).encode()
    manifest = json.loads(item['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    assert not run([item])['samples']

@pytest.mark.parametrize('observed', ['2026-12-09T12:00:00.000Z', '2026-12-09T12:00:00.500Z', None])
def test_legacy_same_second_or_missing_fixture_time_is_excluded(monkeypatch, observed):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    item = snapshot(decision='2026-12-09T12:00:00.100Z')
    data = json.loads(item['sources']['learning_seal.json'])
    data['events'][0]['observed_at'] = observed
    raw = json.dumps(data).encode()
    manifest = json.loads(item['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    assert not run([item])['samples']


def test_unsealed_past_start_excluded_and_db_unavailable_marked(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'tennis.db'
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind DEFAULT 'REFRESH')")
        conn.execute('INSERT INTO fixture_observations (match_id, fixture_json, observed_at) VALUES (?, ?, ?)', (1, json.dumps({'start_time_utc': '2026-12-09T12:30:00Z'}), '2026-12-09T12:05:00Z'))
    kwargs = {'registered_at': '2026-12-09T10:00:00Z'}
    result = extract.extract_tennis_samples('featured:精選', [snapshot()], tennis_db=db, **kwargs)
    assert result['excluded']['unverifiable'] == 1 and not result['samples']
    result = extract.extract_tennis_samples('featured:精選', [snapshot()], tennis_db=tmp_path / 'absent', **kwargs)
    assert result['excluded']['unverifiable'] == 1 and not result['samples']


def test_null_fixture_does_not_hide_earlier_correction(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'null.db'
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind DEFAULT 'REFRESH')")
        conn.executemany('INSERT INTO fixture_observations (match_id, fixture_json, observed_at) VALUES (1, ?, ?)', [
            (json.dumps({'start_time_utc': None}), '2026-12-09T11:00:00Z'),
            (json.dumps({'start_time_utc': '2026-12-09T12:30:00Z'}), '2026-12-09T12:05:00Z')])
    result = extract.extract_tennis_samples('featured:精選', [snapshot()], tennis_db=db, registered_at='2026-12-09T10:00:00Z')
    assert result['excluded']['unverifiable'] == 1 and not result['samples']


@pytest.mark.parametrize('quote_at', ['2026-12-09T12:00:01Z', '2026-12-09T12:00:00Z', None])
def test_quote_time_must_precede_decision(monkeypatch, quote_at):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    item = snapshot()
    data = json.loads(item['sources']['learning_seal.json'])
    data['picks'][0]['quote_at'] = quote_at
    raw = json.dumps(data).encode()
    manifest = json.loads(item['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    assert not run([item])['samples']


def v2_snapshot(**changes):
    item = snapshot()
    data = json.loads(item['sources']['learning_seal.json'])
    data['schema_version'] = 2
    pick = data['picks'][0]
    pick.update(side='Over 20', selection='Over 20', price=2.0, model_prob_raw=0.6,
                model_version='test', is_point_in_time=1, sportsbet_event_id='event-1',
                market_key='m', line=20, direction='over', prediction_at='2026-12-09T11:58:00Z',
                player_a_id=3, player_b_id=4, fixture_player_a_id=3, fixture_player_b_id=4,
                feed_market_key='m', feed_market_name='Market', feed_selection_name='Over 20', feed_line=20,
                dependency_times=['2026-12-09T11:30:00Z'],
                match_prediction_id=7, match_prediction_at='2026-12-09T11:40:00Z',
                quote={'event_id': 'event-1', 'match_id': 1, 'source_provider': 'sportsbet_scrape',
                       'market_key': 'm', 'market_name': 'Market', 'selection_name': 'Over 20',
                       'line': 20, 'odds': 2.0, 'fetched_at': '2026-12-09T11:55:00Z',
                       'created_at': '2026-12-09T11:55:00Z'})
    pick.update(changes)
    raw = json.dumps(data).encode()
    manifest = json.loads(item['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    return item


def test_v2_probability_and_v1_missing_a(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    assert run([v2_snapshot()])['samples'][0]['model_prob_raw'] == 0.6
    assert run([snapshot()])['samples'][0]['model_prob_raw'] is None
    assert run([v2_snapshot(model_prob_raw=None)])['samples'][0]['model_prob_raw'] is None


@pytest.mark.parametrize('field,value', [('quote_at', '2026-12-09T12:00:00Z'),
                                         ('fixture_player_b_id', 9), ('sportsbet_event_id', 'other')])
def test_v2_rejects_ambiguous_quote_and_identity(monkeypatch, field, value):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    assert not run([v2_snapshot(**{field: value})])['samples']


def test_v2_fixture_opponent_change_quarantines(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'changed.db'
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind DEFAULT 'REFRESH')")
        conn.execute('INSERT INTO fixture_observations (match_id, fixture_json, observed_at) VALUES (1, ?, ?)',
                     (json.dumps({'start_time_utc': '2026-12-09T15:00:00Z', 'player_a_id': 3, 'player_b_id': 9}), '2026-12-09T14:00:00Z'))
    result = extract.extract_tennis_samples('featured:精選', [v2_snapshot()], tennis_db=db,
                                           registered_at='2026-12-09T10:00:00Z')
    assert not result['samples'] and result['excluded']['unverifiable'] == 1


def test_two_events_with_same_players_stay_separate(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    first, second = v2_snapshot(), v2_snapshot()
    data = json.loads(second['sources']['learning_seal.json'])
    data['events'][0]['event_id'] = 2
    data['picks'][0].update(event_id=2, prop_id=20, sportsbet_event_id='event-2')
    data['picks'][0]['quote'].update(event_id='event-2', match_id=2)
    raw = json.dumps(data).encode()
    manifest = json.loads(second['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    second.update(entity_key={'match_id': 2, 'prop_id': 20}, manifest_bytes=json.dumps(manifest).encode(),
                  sources={'learning_seal.json': raw})
    db = tmp_path / 'two.db'
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind DEFAULT 'REFRESH')")
        for mid in (1, 2):
            conn.execute('INSERT INTO fixture_observations (match_id, fixture_json, observed_at) VALUES (?, ?, ?)',
                         (mid, json.dumps({'start_time_utc': '2026-12-09T15:00:00Z',
                                          'player_a_id': 3, 'player_b_id': 4,
                                          'market_event_id': f'event-{mid}'}), '2026-12-09T11:00:00Z'))
    result = extract.extract_tennis_samples('featured:精選', [first, second], tennis_db=db,
                                           registered_at='2026-12-09T10:00:00Z')
    assert {s['entity_key']['match_id'] for s in result['samples']} == {1, 2}


@pytest.mark.parametrize('kind,status', [('SUPERSEDED', 'ACTIVE'), ('EVENT_PAIR_CONFLICT', 'ACTIVE'), ('REFRESH', 'DISPUTED'), ('REFRESH', 'NOT_LISTED')])

def test_transition_or_nonactive_quarantines_whole_match(tmp_path, monkeypatch, kind, status):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'transition.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind)')
        conn.execute('INSERT INTO fixture_observations VALUES (1, ?, ?, ?)',
                     (json.dumps({'start_time_utc': '2026-12-09T15:00:00Z', 'fixture_status': status}), '2026-12-09T11:30:00Z', kind))
    result = extract.extract_tennis_samples('featured:精選', [v2_snapshot()], tennis_db=db, registered_at='2026-12-09T10:00:00Z')
    assert not result['samples'] and result['excluded']['unverifiable'] == 1


@pytest.mark.parametrize('changes', [dict(direction='under'), dict(line=21), dict(feed_market_key='wrong'),
                                      dict(dependency_times=[]), dict(prediction_at=None),
                                      dict(prediction_at='2026-12-09T12:00:01Z'),
                                      dict(prediction_at='2026-12-09T12:00:00Z'), dict(quote={})])
def test_v2_rejects_bad_dependencies_and_mismatched_receipt(monkeypatch, changes):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    assert not run([v2_snapshot(**changes)])['samples']


@pytest.mark.parametrize('changes', [
    {'selection': 'Over 21', 'side': 'Over 21'},                                   # text line != numeric line
    {'prediction_at': '2026-12-09T11:50:00Z'},                                     # quote 11:55 after pricing
    {'dependency_times': ['2026-12-09T11:59:00Z']},                                # feature after pricing
    {'match_prediction_at': '2026-12-09T11:59:00Z'},                               # match prediction after pricing
    {'match_prediction_id': None},                                                 # prediction clock unknown
    {'subject_player_id': 3, 'prop_scope': 'player_total_games',                   # player prop, names unknown
     'player_a_name': None, 'player_b_name': None},
    {'subject_player_id': 3, 'prop_scope': 'player_total_games',                   # receipt names the other player
     'player_a_name': 'Ann Lee', 'player_b_name': 'Bea Kim',
     'quote': {'event_id': 'event-1', 'match_id': 1, 'source_provider': 'sportsbet_scrape', 'market_key': 'm',
               'market_name': 'Bea Kim Total Games', 'selection_name': 'Over 20', 'line': 20, 'odds': 2.0,
               'fetched_at': '2026-12-09T11:55:00Z', 'created_at': '2026-12-09T11:55:00Z'}},
])
def test_v2_rejects_wrong_market_player_line_or_clock(monkeypatch, changes):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    assert not run([v2_snapshot(**changes)])['samples']


def test_v2_accepts_subject_player_receipt(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    quote = {'event_id': 'event-1', 'match_id': 1, 'source_provider': 'sportsbet_scrape', 'market_key': 'm',
             'market_name': 'Ann Lee Total Games', 'selection_name': 'Over 20', 'line': 20, 'odds': 2.0,
             'fetched_at': '2026-12-09T11:55:00Z', 'created_at': '2026-12-09T11:55:00Z'}
    out = run([v2_snapshot(subject_player_id=3, prop_scope='player_total_games', player_a_name='Ann Lee',
                           player_b_name='Bea Kim', feed_market_name='Ann Lee Total Games', quote=quote)])
    assert out['samples'] and out['samples'][0]['model_prob_raw'] == 0.6


@pytest.mark.parametrize('kind,status', [('NOT_LISTED', 'ACTIVE'), ('REFRESH', 'NOT_LISTED'), ('NOT_LISTED', 'NOT_LISTED')])
def test_delisting_seen_only_after_the_seal_does_not_drop_the_sample(tmp_path, monkeypatch, kind, status):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'delist.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind)')
        conn.execute('INSERT INTO fixture_observations VALUES (1, ?, ?, ?)',
                     (json.dumps({'start_time_utc': '2026-12-09T15:00:00Z', 'fixture_status': 'ACTIVE'}),
                      '2026-12-09T11:00:00Z', 'CREATED'))
        conn.execute('INSERT INTO fixture_observations VALUES (1, ?, ?, ?)',  # after the 12:00 decision
                     (json.dumps({'start_time_utc': '2026-12-09T15:00:00Z', 'fixture_status': status}),
                      '2026-12-09T14:00:00Z', kind))
    result = extract.extract_tennis_samples('featured:精選', [v2_snapshot()], tennis_db=db,
                                            registered_at='2026-12-09T10:00:00Z')
    assert len(result['samples']) == 1 and not result['excluded']['unverifiable']


def test_delisting_known_before_the_seal_still_quarantines(tmp_path, monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'delist2.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind)')
        conn.execute('INSERT INTO fixture_observations VALUES (1, ?, ?, ?)',
                     (json.dumps({'start_time_utc': '2026-12-09T15:00:00Z'}), '2026-12-09T11:30:00Z', 'NOT_LISTED'))
    result = extract.extract_tennis_samples('featured:精選', [v2_snapshot()], tennis_db=db,
                                            registered_at='2026-12-09T10:00:00Z')
    assert not result['samples'] and result['excluded']['unverifiable'] == 1


NAMES = dict(player_a_name='Ann Lee', player_b_name='Bea Kim')


def _quote(market, selection, line=None):
    return {'event_id': 'event-1', 'match_id': 1, 'source_provider': 'sportsbet_scrape', 'market_key': 'm',
            'market_name': market, 'selection_name': selection, 'line': line, 'odds': 2.0,
            'fetched_at': '2026-12-09T11:55:00Z', 'created_at': '2026-12-09T11:55:00Z'}


def _formal(market, selection, *, scope, subject, direction, line, feed_line, pick_selection=None,
            feed_line_for_quote=None):
    quote = _quote(market, selection, feed_line)
    return v2_snapshot(
        prop_scope=scope, subject_player_id=subject, direction=direction, line=line, feed_line=feed_line,
        feed_market_name=market, feed_selection_name=selection, selection=pick_selection or selection,
        side=pick_selection or selection, quote=quote, **NAMES)


CASES = {
    'total_games': dict(market='Ann Lee Total Games', selection='Over 20', scope='player_games', subject=3,
                        direction='over', line=20, feed_line=20),
    'win_a_set': dict(market='Ann Lee To Win At Least One Set', selection='Ann Lee Yes',
                      scope='player_win_set', subject=3, direction='over', line=0.5, feed_line=None,
                      pick_selection='Yes'),
    'first_set_winner_a': dict(market='Set 1 Winner', selection='Ann Lee', scope='player_first_set', subject=3,
                               direction='over', line=0.5, feed_line=None),
    'first_set_winner_b': dict(market='Set 1 Winner', selection='Bea Kim', scope='player_first_set', subject=4,
                               direction='over', line=0.5, feed_line=None),
}
for _scope in ('player_game_margin', 'player_first_set_game_margin', 'player_set_margin'):
    # A gives games: A row over, B row under, line = -a_h on both rows (pricing._spread_rows).
    CASES[_scope + '_A_lays_A'] = dict(market='Game Handicap', selection='Ann Lee (-2.5)', scope=_scope,
                                       subject=3, direction='over', line=2.5, feed_line=-2.5)
    CASES[_scope + '_A_lays_B'] = dict(market='Game Handicap', selection='Bea Kim (+2.5)', scope=_scope,
                                       subject=3, direction='under', line=2.5, feed_line=2.5)
    # B gives games.
    CASES[_scope + '_B_lays_A'] = dict(market='Game Handicap', selection='Ann Lee (+2.5)', scope=_scope,
                                       subject=3, direction='over', line=-2.5, feed_line=2.5)
    CASES[_scope + '_B_lays_B'] = dict(market='Game Handicap', selection='Bea Kim (-2.5)', scope=_scope,
                                       subject=3, direction='under', line=-2.5, feed_line=-2.5)


@pytest.mark.parametrize('case', sorted(CASES))
def test_every_formal_family_and_spread_direction_is_accepted(monkeypatch, case):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    assert run([_formal(**CASES[case])])['samples']


def test_spread_receipt_for_the_wrong_player_is_rejected(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    wrong = dict(CASES['player_game_margin_A_lays_B'], selection='Ann Lee (+2.5)')  # under row but A's receipt
    assert not run([_formal(**wrong)])['samples']


@pytest.mark.parametrize('scope', ['player_game_margin', 'player_first_set_game_margin', 'player_set_margin'])
def test_real_priced_spread_rows_match_sealed_receipts(monkeypatch, scope):
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'tennis-wong-choi' / 'src'))
    from tennis_wc.pricing.props import _spread_rows
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    meta = {'id': 1, 'player_a_id': 3, 'player_b_id': 4, 'a_name': 'Ann Lee', 'b_name': 'Bea Kim'}
    quote = {'a': {'odds': 2.0, 'handicap': -1.5}, 'b': {'odds': 2.0, 'handicap': 1.5},
             'a_name': 'Ann Lee -1.5', 'b_name': 'Bea Kim +1.5',
             'market_key': 'm', 'market_name': 'Game Handicap'}
    rows = _spread_rows(meta, 'Ann Lee vs Bea Kim', '2026-12-09', 'm', scope, quote, 0.3, -1.2, 0.1, strip=False)
    assert len(rows) == 2
    for row in rows:
        item = _formal('Game Handicap', row['feed_selection_name'], scope=scope, subject=3,
                       direction=row['side'], line=row['line'], feed_line=row['feed_line'],
                       pick_selection=row['selection'])
        assert run([item])['samples']


@pytest.mark.parametrize('kind', ['EVENT_PAIR_CONFLICT', 'SUPERSEDED'])
@pytest.mark.parametrize('observed', ['2026-12-09T11:30:00Z', '2026-12-09T14:00:00Z'])
def test_conflict_with_not_listed_status_always_quarantines(tmp_path, monkeypatch, kind, observed):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'conflict.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE fixture_observations (match_id, fixture_json, observed_at, observation_kind)')
        conn.execute('INSERT INTO fixture_observations VALUES (1, ?, ?, ?)',
                     (json.dumps({'start_time_utc': '2026-12-09T15:00:00Z', 'fixture_status': 'NOT_LISTED'}), observed, kind))
    result = extract.extract_tennis_samples('featured:精選', [v2_snapshot()], tennis_db=db,
                                            registered_at='2026-12-09T10:00:00Z')
    assert not result['samples'] and result['excluded']['unverifiable'] == 1


def v3_snapshot(published='2026-12-09T12:01:00Z', include_receipt=True):
    item = v2_snapshot()
    seal = json.loads(item['sources']['learning_seal.json'])
    seal.update(schema_version=3, run_id='run', sealed_at='2026-12-09T12:00:01Z')
    raw = json.dumps(seal).encode()
    manifest = json.loads(item['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw}, seal_dir='version')
    if include_receipt:
        receipt = {'run_id': 'run', 'match_date': seal['match_date'], 'seal_dir': 'version',
                   'seal_manifest_sha256': hashlib.sha256(item['manifest_bytes']).hexdigest(),
                   'published_at': published, 'events': {'1': {'status': 'ok', 'reason': None,
                                                               'earliest_start_utc': '2026-12-09T15:00:00Z'}}}
        receipt_raw = json.dumps(receipt).encode()
        item['receipt_bytes'] = receipt_raw
        item['receipt_manifest_bytes'] = json.dumps({'domain': 'tennis', 'event_id': seal['match_date'],
            'append_only': True, 'created_at': published, 'files': [{'name': 'learning_seal_receipt.json',
            'sha256': hashlib.sha256(receipt_raw).hexdigest()}]}).encode()
    return item


def test_v3_receipt_required_and_before_start(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    assert len(run([v3_snapshot()])['samples']) == 1
    assert run([v3_snapshot(include_receipt=False)])['excluded']['missing_receipt'] == 1
    assert run([v3_snapshot(published='2026-12-09T15:00:00Z')])['excluded']['late_receipt'] == 1
    assert len(run([v2_snapshot()])['samples']) == 1
