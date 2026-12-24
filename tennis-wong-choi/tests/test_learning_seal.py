import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from tennis_wc.select.learning_seal import seal_run


NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def publication_clock(monkeypatch):
    from tennis_wc.select import learning_seal
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 31, tzinfo=timezone.utc)
    monkeypatch.setattr(learning_seal, 'datetime', Clock)


@pytest.fixture
def conn():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE featured_picks (match_id, prop_id, selection, odds, match_label, run_id, match_date)')
    db.execute('CREATE TABLE featured_shadow_picks (match_id, prop_id, selection, odds, match_label, run_id, match_date, arm)')
    db.execute('CREATE TABLE fixture_observations (id INTEGER PRIMARY KEY, match_id, fixture_json, observed_at)')
    db.execute("INSERT INTO featured_picks VALUES (1, 10, 'A', 2.0, 'A v B', 'run1', '2026-12-09')")
    db.execute("INSERT INTO featured_shadow_picks VALUES (1, 11, 'B', 3.0, 'A v B', 'run1', '2026-12-09', 'cap3')")
    yield db
    db.close()


def observe(conn, oid, timestamp, start):
    conn.execute('INSERT INTO fixture_observations VALUES (?, 1, ?, ?)',
                 (oid, json.dumps({'start_time_utc': start}), timestamp))


def read_seal(conn, root):
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW, root=root, sealed_at=NOW, published_clock=lambda: NOW)
    data = (path / 'learning_seal.json').read_bytes()
    manifest = json.loads((path / 'manifest.json').read_text())
    assert manifest['files'][0]['sha256'] == hashlib.sha256(data).hexdigest()
    assert path.is_relative_to(root / '2026-12-09' / 'Learning_Snapshots' / 'run1')
    return json.loads(data)


def test_normal_and_late_observation(conn, tmp_path):
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    observe(conn, 2, '2026-12-09T12:00:01Z', '2026-12-09T16:00:00Z')
    data = read_seal(conn, tmp_path)
    assert data['events'][0]['start_utc'] == '2026-12-09T15:00:00Z'
    assert data['events'][0]['source_observation_id'] == 1
    assert {p['arm'] for p in data['picks']} == {'live', 'cap3'}
    assert data['events'][0]['status'] == 'ok'


def test_conflicting_same_second(conn, tmp_path):
    observe(conn, 1, '2026-12-09T11:00:00.100Z', '2026-12-09T15:00:00Z')
    observe(conn, 2, '2026-12-09T11:00:00.200Z', '2026-12-09T16:00:00Z')
    event = read_seal(conn, tmp_path)['events'][0]
    assert event['status'] == 'ok' and event['start_utc'] == '2026-12-09T16:00:00Z'


@pytest.mark.parametrize('future', [False, True])
def test_missing_and_future_only(conn, tmp_path, future):
    if future:
        observe(conn, 1, '2026-12-09T12:00:01Z', '2026-12-09T16:00:00Z')
    event = read_seal(conn, tmp_path)['events'][0]
    assert event['status'] == 'missing' and event['start_utc'] is None


def test_seal_failure_does_not_change_publish(monkeypatch, caplog):
    from tennis_wc.publish import telegram
    from tennis_wc.select import featured, featured_shadow, learning_seal
    from tennis_wc.store import db

    connection = sqlite3.connect(':memory:')
    monkeypatch.setattr(db, 'get_connection', lambda: connection)
    added = [{'prop_id': 1}]
    monkeypatch.setattr(featured, 'record', lambda *a, **k: added)
    monkeypatch.setattr(featured, 'candidates', lambda *a, **k: [])
    monkeypatch.setattr(featured_shadow, 'record', lambda *a, **k: {})
    monkeypatch.setattr(learning_seal, 'seal_run', lambda *a, **k: (_ for _ in ()).throw(RuntimeError('broken')))
    monkeypatch.setattr(featured, 'picks_with_results', lambda *a, **k: [])
    monkeypatch.setattr(featured_shadow, 'old_rule_series', lambda *a: [])
    monkeypatch.setattr(featured_shadow, 'gated_live_series', lambda *a: [])
    assert telegram.publish_featured('2026-12-09', '23:00', main=True, send=False) == added
    assert 'learning seal skipped' in caplog.text
    connection.close()


def test_zero_pick_round_seals_rescheduled_prior_event(conn, tmp_path):
    from datetime import timedelta
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    read_seal(conn, tmp_path)
    observe(conn, 2, '2026-12-09T12:05:00Z', '2026-12-09T12:30:00Z')
    path = seal_run(conn, '2026-12-09', 'later', 'run2', NOW + timedelta(minutes=10), root=tmp_path, sealed_at=NOW + timedelta(minutes=10))
    data = json.loads((path / 'learning_seal.json').read_text())
    assert data['picks'] == []
    assert data['events'][0]['start_utc'] == '2026-12-09T12:30:00Z'


def test_real_seal_is_observed_and_price_sealed(conn, tmp_path, monkeypatch):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '.agents/skills/shared_wong_choi'))
    import learning_snapshot_observer as observer
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path / 'witness')
    for name in ('Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing',
                 'Wong Choi NBA Analysis', 'Wong Choi Tennis Analysis'):
        (tmp_path / name).mkdir(parents=True)
    conn.execute('ALTER TABLE featured_picks ADD COLUMN frozen_evidence_json TEXT')
    conn.execute('UPDATE featured_picks SET frozen_evidence_json=?', (json.dumps({'prop': {'decimal_odds': 2.0, 'priced_at': '2026-12-09T11:59:59.500Z', 'pricing_evidence_json': json.dumps({'quote': {'odds': 2.0, 'created_at': '2026-12-09T12:00:01Z'}})}}),))
    conn.execute('CREATE TABLE prop_tracker (id, priced_at)')
    conn.execute("INSERT INTO prop_tracker VALUES (10, '2026-12-09T12:00:01Z')")
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    root = tmp_path / 'Wong Choi Tennis Analysis'
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW, root=root, sealed_at=NOW, published_clock=lambda: NOW)
    assert json.loads((path / 'learning_seal.json').read_text())['picks'][0]['priced_at'] == '2026-12-09T11:59:59.500Z'
    assert json.loads((path / 'learning_seal.json').read_text())['picks'][0]['quote_at'] == '2026-12-09T12:00:01Z'
    assert observer.observe(data_root=tmp_path, now=NOW) > 0


def test_settled_event_still_seals_correction(conn, tmp_path):
    from datetime import timedelta
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    read_seal(conn, tmp_path)
    observe(conn, 2, '2026-12-09T12:05:00Z', '2026-12-09T12:30:00Z')
    conn.execute('CREATE TABLE prop_tracker (id, result_status, settled_at)')
    conn.executemany("INSERT INTO prop_tracker VALUES (?, 'WON', '2026-12-09T14:30:00Z')", [(10,), (11,), (99,)])
    path = seal_run(conn, '2026-12-09', 'later', 'run2', NOW + timedelta(hours=4), root=tmp_path, sealed_at=NOW + timedelta(hours=4))
    assert json.loads((path / 'learning_seal.json').read_text())['events'][0]['start_utc'] == '2026-12-09T12:30:00Z'
    conn.execute("UPDATE prop_tracker SET result_status='WON', settled_at='2026-12-09T16:10:00Z' WHERE id IN (10, 11)")
    path = seal_run(conn, '2026-12-09', 'later', 'run3', NOW + timedelta(hours=5), root=tmp_path, sealed_at=NOW + timedelta(hours=5))
    # The previous correction was published after start and cannot suppress another.
    assert json.loads((path / 'learning_seal.json').read_text())['events'][0]['start_utc'] == '2026-12-09T12:30:00Z'


def test_first_fixture_later_in_decision_second_is_missing(conn, tmp_path):
    observe(conn, 1, '2026-12-09T12:00:00.500Z', '2026-12-09T15:00:00Z')
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW.replace(microsecond=100000), root=tmp_path, sealed_at=NOW.replace(microsecond=100000))
    assert json.loads((path / 'learning_seal.json').read_text())['events'][0]['status'] == 'missing'


def test_fixture_same_second_excluded_even_with_prior(conn, tmp_path):
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    observe(conn, 2, '2026-12-09T12:00:00.500Z', '2026-12-09T12:30:00Z')
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW.replace(microsecond=100000), root=tmp_path, sealed_at=NOW.replace(microsecond=100000))
    assert json.loads((path / 'learning_seal.json').read_text())['events'][0]['status'] == 'conflict'


@pytest.mark.parametrize('elapsed,tracked', [(timedelta(days=14), True), (timedelta(days=14, microseconds=1), False)])
def test_tracking_window_boundary(conn, tmp_path, elapsed, tracked):
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    read_seal(conn, tmp_path)
    observe(conn, 2, '2026-12-09T12:05:00Z', '2026-12-09T12:30:00Z')
    path = seal_run(conn, '2026-12-23', 'later', 'boundary', NOW + elapsed, root=tmp_path, sealed_at=NOW + elapsed)
    events = json.loads((path / 'learning_seal.json').read_text())['events']
    assert bool(events) is tracked


def test_v2_freezes_raw_probability_and_quote_from_pick(conn, tmp_path):
    conn.execute('ALTER TABLE featured_picks ADD COLUMN frozen_evidence_json TEXT')
    conn.execute('ALTER TABLE featured_picks ADD COLUMN model_prob REAL')
    prop = {'model_prob_raw': 0.6, 'decimal_odds': 2.0, 'priced_at': '2026-12-09T11:50:00Z',
            'is_point_in_time': 1, 'pricing_evidence_json': json.dumps({
                'fixture': {'market_event_id': 'event-1', 'player_a_id': 3, 'player_b_id': 4},
                'quote': {'event_id': 'event-1', 'odds': 2.0, 'created_at': '2026-12-09T11:49:00Z'}})}
    frozen = json.dumps({'prop': prop, 'match': {'player_a_id': 3, 'player_b_id': 4}})
    conn.execute('UPDATE featured_picks SET model_prob=?, frozen_evidence_json=?', (0.6, frozen))
    conn.execute('CREATE TABLE prop_tracker (id, model_prob_raw, decimal_odds)')
    conn.execute('INSERT INTO prop_tracker VALUES (10, 0.2, 4.0)')
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    data = read_seal(conn, tmp_path)
    pick = next(p for p in data['picks'] if p['arm'] == 'live')
    assert data['schema_version'] == 3 and pick['model_prob_raw'] == 0.6
    assert pick['quote']['odds'] == 2.0 and pick['sportsbet_event_id'] == 'event-1'
    conn.execute('UPDATE featured_picks SET model_prob=0.7')
    assert read_seal(conn, tmp_path / 'other')['picks'][0]['model_prob_raw'] is None


def test_receipt_event_id_is_recovered_only_from_matching_immutable_row(conn, tmp_path):
    conn.execute('ALTER TABLE featured_picks ADD COLUMN frozen_evidence_json TEXT')
    conn.execute('ALTER TABLE featured_picks ADD COLUMN model_prob REAL')
    conn.execute('CREATE TABLE market_odds_snapshots (id, event_id, match_id, market_key, market_name, selection_name, line, odds, fetched_at, created_at)')
    quote = dict(id=7, match_id=1, market_key='m', market_name='total', selection_name='Over 20', line=20, odds=2.0, fetched_at='2026-12-09T11:40:00Z', created_at='2026-12-09T11:41:00Z')
    conn.execute('INSERT INTO market_odds_snapshots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                 (7, 'event-1', *[quote[k] for k in ('match_id', 'market_key', 'market_name', 'selection_name', 'line', 'odds', 'fetched_at', 'created_at')]))
    prop = dict(model_prob_raw=0.6, decimal_odds=2.0, pricing_evidence_json=json.dumps({'quote': quote}))
    conn.execute('UPDATE featured_picks SET model_prob=?, frozen_evidence_json=?', (0.6, json.dumps({'prop': prop})))
    pick = read_seal(conn, tmp_path)['picks'][0]
    assert pick['quote']['event_id'] == 'event-1' and pick['model_prob_raw'] == 0.6
    conn.execute('UPDATE market_odds_snapshots SET odds=3.0')
    pick = read_seal(conn, tmp_path / 'other')['picks'][0]
    assert pick['quote']['event_id'] is None and pick['model_prob_raw'] == 0.6
    conn.execute('DELETE FROM market_odds_snapshots')
    assert read_seal(conn, tmp_path / 'missing')['picks'][0]['quote']['event_id'] is None


def test_match_prediction_clock_is_latest_row_before_pricing(conn, tmp_path):
    conn.execute('ALTER TABLE featured_picks ADD COLUMN frozen_evidence_json TEXT')
    conn.execute('ALTER TABLE featured_picks ADD COLUMN model_prob REAL')
    conn.execute('CREATE TABLE predictions (id INTEGER PRIMARY KEY, match_id, feature_set_version, created_at)')
    conn.executemany('INSERT INTO predictions VALUES (?, 1, ?, ?)',
                     [(1, 'v1', '2026-12-09T11:00:00Z'), (2, 'v2', '2026-12-09T11:40:00Z'),
                      (3, 'v3', '2026-12-09T11:55:00Z')])  # row 3 written after pricing: not the one used
    prop = {'model_prob_raw': 0.6, 'decimal_odds': 2.0,
            'pricing_evidence_json': json.dumps({'priced_at': '2026-12-09T11:50:00Z', 'quote': {}})}
    conn.execute('UPDATE featured_picks SET model_prob=?, frozen_evidence_json=?', (0.6, json.dumps({'prop': prop})))
    pick = read_seal(conn, tmp_path)['picks'][0]
    assert (pick['match_prediction_id'], pick['match_prediction_at'], pick['match_feature_set_version']) == \
        (2, '2026-12-09T11:40:00Z', 'v2')
    sealed = dict(prop, pricing_evidence_json=json.dumps({'priced_at': '2026-12-09T11:50:00Z', 'quote': {}, 'match_prediction_id': 1}))
    conn.execute('UPDATE featured_picks SET frozen_evidence_json=?', (json.dumps({'prop': sealed}),))
    assert read_seal(conn, tmp_path / 'sealed')['picks'][0]['match_prediction_id'] == 1        # 封印咗就唔用時間估
    conn.execute('UPDATE featured_picks SET frozen_evidence_json=?', (json.dumps({'prop': prop}),))
    conn.execute('DELETE FROM predictions WHERE id < 3')
    assert read_seal(conn, tmp_path / 'none')['picks'][0]['match_prediction_id'] is None


def _frozen_db(frozen_ids=(1, 2)):
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE featured_picks (match_id, prop_id, selection, odds, match_label, run_id, match_date, '
               'frozen_evidence_json, model_prob)')
    db.execute('CREATE TABLE featured_shadow_picks (match_id, prop_id, selection, odds, match_label, run_id, '
               'match_date, arm)')
    db.execute('CREATE TABLE fixture_observations (id INTEGER PRIMARY KEY, match_id, fixture_json, observed_at)')
    db.execute('CREATE TABLE players (id INTEGER PRIMARY KEY, name)')
    db.execute('CREATE TABLE matches (id INTEGER PRIMARY KEY, player_a_id, player_b_id)')
    db.execute("INSERT INTO players VALUES (1, 'Ann Lee'), (2, 'Bea Kim')")
    db.execute('INSERT INTO matches VALUES (1, 1, 2)')
    frozen = {'prop': {'model_prob_raw': 0.6, 'decimal_odds': 2.0, 'market_key': 'player_game_handicap_2.5',
                       'line': 2.5, 'side': 'under', 'selection': 'Bea Kim (+2.5)',
                       'prop_scope': 'player_game_margin', 'subject_player_id': 1,
                       'pricing_evidence_json': json.dumps({'priced_at': '2026-12-09T11:00:00Z'})},
              'match': {'player_a_id': frozen_ids[0], 'player_b_id': frozen_ids[1]}}
    db.execute("INSERT INTO featured_picks VALUES (1, 10, 'Bea Kim (+2.5)', 2.0, 'A v B', 'run1', '2026-12-09', ?, 0.6)",
               (json.dumps(frozen),))
    return db


def test_pick_projection_carries_pricing_time_player_names(tmp_path):
    data = read_seal(_frozen_db(), tmp_path)
    pick = data['picks'][0]
    assert (pick['player_a_name'], pick['player_b_name']) == ('Ann Lee', 'Bea Kim')
    assert pick['direction'] == 'under' and pick['subject_player_id'] == 1  # B-side spread keeps A as subject


def test_names_are_not_guessed_when_ids_disagree_with_the_frozen_match(tmp_path):
    pick = read_seal(_frozen_db(frozen_ids=(1, 3)), tmp_path)['picks'][0]
    assert pick['player_a_name'] is None and pick['player_b_name'] is None


@pytest.mark.parametrize('sealed,start', [
    ('2026-12-09T12:30:00Z', '2026-12-09T12:30:00Z'),
    ('2026-12-09T12:31:00Z', '2026-12-09T12:30:00Z'),
])
def test_backfill_after_earliest_known_start_is_invalid(conn, tmp_path, sealed, start):
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    observe(conn, 2, '2026-12-09T12:10:00Z', start)
    observe(conn, 3, '2026-12-09T12:20:00Z', '2026-12-09T16:00:00Z')
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW, root=tmp_path,
                    sealed_at=datetime.fromisoformat(sealed.replace('Z', '+00:00')))
    event = json.loads((path / 'learning_seal.json').read_text())['events'][0]
    assert event['status'] != 'ok'


def test_seal_before_start_ignores_later_schedule_observation(conn, tmp_path):
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    observe(conn, 2, '2026-12-09T12:00:01Z', '2026-12-09T12:30:00Z')
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW, root=tmp_path, sealed_at=NOW)
    event = json.loads((path / 'learning_seal.json').read_text())['events'][0]
    assert event['status'] == 'ok'
    assert event['source_observation_id'] == 1
    assert event['earliest_start_at_seal'] == '2026-12-09T15:00:00+00:00'


def test_observation_arriving_during_seal_invalidates_receipt(conn, tmp_path, monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / '.agents' / 'skills'))
    from shared_wong_choi import immutable_snapshot
    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    original = immutable_snapshot.create_immutable_snapshot
    def publish(*args, **kwargs):
        result = original(*args, **kwargs)
        if kwargs['patterns'] == ['learning_seal.json']:
            observe(conn, 2, '2026-12-09T12:00:01Z', '2026-12-09T23:00:02+11:00')
        return result
    monkeypatch.setattr(immutable_snapshot, 'create_immutable_snapshot', publish)
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW, root=tmp_path,
                    sealed_at=NOW, published_clock=lambda: NOW + timedelta(seconds=2))
    assert json.loads((path / 'learning_seal.json').read_text())['events'][0]['status'] == 'ok'
    receipts = list((tmp_path / '2026-12-09' / 'Learning_Seal_Receipt' / 'run1').glob('*/learning_seal_receipt.json'))
    receipt = json.loads(receipts[0].read_text())
    assert receipt['seal_manifest_sha256'] == hashlib.sha256((path / 'manifest.json').read_bytes()).hexdigest()
    assert receipt['events']['1']['status'] == 'invalid'
    assert receipt['events']['1']['reason'] == 'started_before_seal'


def test_receipt_lookup_ignores_unpublished_temporary_directory(conn, tmp_path):
    from shared_wong_choi.tennis_learning_receipt import receipt_for_path

    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    path = seal_run(conn, '2026-12-09', '23:00', 'run1', NOW, root=tmp_path,
                    sealed_at=NOW, published_clock=lambda: NOW)
    seal = json.loads((path / 'learning_seal.json').read_text())
    receipt_dir = next((tmp_path / '2026-12-09' / 'Learning_Seal_Receipt' / 'run1').iterdir())
    receipt_dir.rename(receipt_dir.with_name('.' + receipt_dir.name + '.tmp'))
    assert receipt_for_path(path / 'learning_seal.json', seal) == (None, None)


def test_missing_receipt_does_not_lose_reschedule_tracking(conn, tmp_path):
    import shutil

    observe(conn, 1, '2026-12-09T11:00:00Z', '2026-12-09T15:00:00Z')
    read_seal(conn, tmp_path)
    shutil.rmtree(tmp_path / '2026-12-09' / 'Learning_Seal_Receipt' / 'run1')
    observe(conn, 2, '2026-12-09T12:05:00Z', '2026-12-09T12:30:00Z')
    later = NOW + timedelta(minutes=10)
    path = seal_run(conn, '2026-12-09', 'later', 'run2', later, root=tmp_path,
                    sealed_at=later, published_clock=lambda: later)
    assert json.loads((path / 'learning_seal.json').read_text())['events'][0]['start_utc'] == '2026-12-09T12:30:00Z'


def test_featured_seal_preserves_pricing_evidence_and_marks_unverified(conn, tmp_path):
    conn.execute('ALTER TABLE featured_picks ADD COLUMN frozen_evidence_json TEXT')
    evidence = {'profiles': {'serve_return': {'1': {'matches': 5}}},
                'features': [{'created_at': '2026-12-09T11:00:00Z', 'value': 0.5}],
                'fallback': {'used': True, 'reason': 'thin history'},
                'quote': {'id': 1}, 'pricing_quotes': [{'id': 1}, {'id': 2}]}
    conn.execute('UPDATE featured_picks SET frozen_evidence_json=?',
                 (json.dumps({'prop': {'decimal_odds': 2.0, 'pricing_evidence_json': json.dumps(evidence)}}),))
    pick = next(p for p in read_seal(conn, tmp_path)['picks'] if p['arm'] == 'live')
    frozen = pick['pricing_evidence']
    assert frozen['profiles'] == evidence['profiles']
    assert frozen['features'] == evidence['features']
    assert frozen['fallback'] == evidence['fallback']
    assert frozen['pricing_quotes'] is None and frozen['two_sided_unverified'] is True
