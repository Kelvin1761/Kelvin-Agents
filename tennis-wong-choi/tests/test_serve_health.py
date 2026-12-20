import sqlite3

from tennis_wc.monitor import stale_serve_history


def _db():
    db = sqlite3.connect(':memory:')
    db.execute('''CREATE TABLE player_match_history (
        tour TEXT, match_date TEXT, ace_count REAL, hold_rate,
        history_status TEXT, player_id INTEGER, opponent_id INTEGER, created_at TEXT)''')
    return db


def _insert(db, day, hold, aces, *, status='ACTIVE', player=1, opponent=2, tour='WTA', created='2026-11-01T00:00:00Z'):
    db.execute('INSERT INTO player_match_history VALUES (?,?,?,?,?,?,?,?)',
               (tour, day, aces, hold, status, player, opponent, created))


def test_ace_count_without_usable_hold_does_not_mask_stale_history():
    db = _db()
    _insert(db, '2026-05-01', .8, 2)
    _insert(db, '2026-11-30', None, 4)
    _insert(db, '2026-11-29', 1.1, 4)
    _insert(db, '2026-11-28', 'bad', 4)
    alert = stale_serve_history(db, '2026-12-01')[0]
    assert alert['model_serve_latest'] == '2026-05-01'


def test_usable_hold_without_ace_is_fresh_like_model_reader():
    db = _db()
    _insert(db, '2026-11-30', .8, None)
    assert stale_serve_history(db, '2026-12-01') == []


def test_future_superseded_and_self_match_do_not_count():
    db = _db()
    _insert(db, '2026-12-01', .8, 2)
    _insert(db, '2026-11-30', .8, 2, status='SUPERSEDED')
    _insert(db, '2026-11-29', .8, 2, player=3, opponent=3)
    _insert(db, '2026-11-28', .8, 2, tour='ATP')
    alert = stale_serve_history(db, '2026-12-01')[0]
    assert alert['model_serve_latest'] is None
    assert alert['model_serve_age_days'] is None


def test_late_ingestion_cannot_claim_retroactive_freshness():
    db = _db()
    _insert(db, '2026-11-30', .8, 2, created='2026-12-02T00:00:00Z')
    alert = stale_serve_history(db, '2026-12-01')[0]
    assert alert['model_serve_latest'] is None


def test_diagnostic_breakdown_keeps_samples_and_totals_distinct_and_respects_cutoff():
    from tennis_wc.monitor import diagnostic_breakdown
    db = sqlite3.connect(':memory:')
    db.executescript('''CREATE TABLE player_match_history(tour TEXT, source_provider TEXT, hold_rate, match_date TEXT,
        created_at TEXT, history_status TEXT, player_id INTEGER, opponent_id INTEGER);
      CREATE TABLE matches(tour TEXT, round TEXT, match_date TEXT, created_at TEXT, fixture_status TEXT);
      CREATE TABLE prop_tracker(market_key TEXT, match_date TEXT, recorded_at TEXT);''')
    db.executemany('INSERT INTO player_match_history VALUES (?,?,?,?,?,?,?,?)', [
        ('WTA', 'x', None, '2026-11-29', '2026-11-29', 'ACTIVE', 1, 2),
        ('WTA', 'x', .8, '2026-12-01', '2026-11-29', 'ACTIVE', 1, 2),
        ('WTA', 'x', .8, '2026-11-29', '2026-12-01', 'ACTIVE', 1, 2)])
    db.executemany('INSERT INTO matches VALUES (?,?,?,?,?)', [
        ('WTA', 'UNKNOWN', '2026-11-29', '2026-11-29', 'ACTIVE'),
        ('WTA', 'R1', '2026-11-30', '2026-11-30', 'ACTIVE'),
        ('WTA', 'R1', '2026-12-01', '2026-11-30', 'ACTIVE')])
    db.executemany('INSERT INTO prop_tracker VALUES (?,?,?)', [
        ('player_total_games_2.5', '2026-11-29', '2026-11-29'),
        ('player_total_games_2.5', '2026-12-01', '2026-11-30')])
    report = diagnostic_breakdown(db, '2026-12-01', [
        {'warning': 'identity_conflict_held'}, {'warning': 'identity_conflicts_summary', 'held_identity_conflicts': 21},
        {'warning': 'other'}])
    assert report['warning_counts'] == {'identity_conflict_examples': 1, 'other_warnings': 1}
    assert report['held_identity_conflicts_total'] == 21
    assert report['history_by_tour_source'][0]['usable_hold_rows'] == 0
    assert report['rounds_by_tour'][0]['missing_round'] == 1
    assert report['rounds_by_tour'][0]['active_fixtures'] == 2
    assert report['player_total_games']['latest_date'] == '2026-11-29'
    assert report['interpretation']['season_state'] == 'unknown_without_schedule_evidence'


def test_warning_missing_is_unknown_not_zero():
    from tennis_wc.monitor import diagnostic_warning_counts
    result = diagnostic_warning_counts()
    assert result['warning_sample_available'] is False
    assert result['held_identity_conflicts_total'] is None
    assert diagnostic_warning_counts([])['held_identity_conflicts_total'] == 0


def test_diagnostic_rejects_invalid_window_and_does_not_write(tmp_path):
    import pytest
    from tennis_wc.monitor import diagnostic_breakdown
    path = tmp_path / 'fixture.db'
    db = sqlite3.connect(path)
    db.executescript('''CREATE TABLE player_match_history(tour TEXT, source_provider TEXT, hold_rate, match_date TEXT,
        created_at TEXT, history_status TEXT, player_id INTEGER, opponent_id INTEGER);
      CREATE TABLE matches(tour TEXT, round TEXT, match_date TEXT, created_at TEXT, fixture_status TEXT);
      CREATE TABLE prop_tracker(market_key TEXT, match_date TEXT, recorded_at TEXT);''')
    db.close()
    before = path.read_bytes()
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    db.execute('PRAGMA query_only=ON')
    with pytest.raises(ValueError):
        diagnostic_breakdown(db, '2026-12-01', lookback_days=0)
    report = diagnostic_breakdown(db, '2026-12-01')
    db.close()
    assert path.read_bytes() == before
    assert report['warning_sample_available'] is False
    assert report['rounds_by_tour'] == []
    assert report['player_total_games']['latest_date'] is None


def test_priced_freshness_counts_match_sides_once_and_excludes_unrelated_history():
    import json
    from tennis_wc.monitor import priced_serve_freshness

    db = sqlite3.connect(':memory:')
    db.execute('''CREATE TABLE player_match_history
        (id INTEGER, player_id INTEGER, match_date TEXT, created_at TEXT,
         history_status TEXT, opponent_id INTEGER, hold_rate REAL)''')
    db.executemany('INSERT INTO player_match_history VALUES (?,?,?,?,?,?,?)', [
        (1, 11, '2026-05-01', '2026-05-02T00:00:00Z', 'ACTIVE', 20, .8),
        (2, 99, '2026-11-30', '2026-11-30T00:00:00Z', 'ACTIVE', 20, .8),
    ])
    fixture = {'id': 7, 'match_date': '2026-12-01', 'tour': 'WTA',
               'player_a_id': 11, 'player_b_id': 12}
    profile = lambda player, ids: {'player_id': player, 'as_of_date': '2026-12-01',
                                    'matches': len(ids), 'history_ids': ids}
    evidence = {'version': 1, 'fixture': fixture, 'priced_at': '2026-11-30T12:00:00Z',
                'profiles': {'serve_return': {'11': profile(11, [1]), '12': profile(12, [])}}}
    rows = [{'match_id': 7, 'pricing_evidence_json': json.dumps({**evidence, 'quote': i})}
            for i in range(3)]
    result = priced_serve_freshness(db, rows, '2026-12-01')
    assert (result['wta_matches'], result['match_sides'], result['stale'],
            result['no_history'], result['fresh'], result['unknown']) == (1, 2, 1, 1, 0, 0)
    assert '11' not in json.dumps(result)
    evidence['profiles']['serve_return']['11']['history_ids'] = [2]
    result = priced_serve_freshness(db, [dict(match_id=7, pricing_evidence_json=json.dumps(evidence))], '2026-12-01')
    assert result['unknown'] == 1 and result['fresh'] == 0


def test_priced_freshness_missing_evidence_and_late_history_are_unknown():
    import json
    from tennis_wc.monitor import priced_serve_freshness
    db = sqlite3.connect(':memory:')
    db.execute('''CREATE TABLE player_match_history
        (id INTEGER, player_id INTEGER, match_date TEXT, created_at TEXT,
         history_status TEXT, opponent_id INTEGER, hold_rate REAL)''')
    db.execute("INSERT INTO player_match_history VALUES (1,11,'2026-11-29','2026-12-02T00:00:00Z','ACTIVE',12,.8)")
    fixture = {'id': 7, 'match_date': '2026-12-01', 'tour': 'WTA', 'player_a_id': 11, 'player_b_id': 12}
    profile = {'player_id': 11, 'as_of_date': '2026-12-01', 'matches': 1, 'history_ids': [1]}
    evidence = {'version': 1, 'fixture': fixture, 'priced_at': '2026-11-30T12:00:00Z',
                'profiles': {'serve_return': {'11': profile}}}
    row = {'match_id': 7, 'pricing_evidence_json': json.dumps(evidence)}
    result = priced_serve_freshness(db, [row], '2026-12-01')
    assert result['unknown'] == 2 and result['fresh'] == 0
    db.execute("UPDATE player_match_history SET created_at='2026-11-29T01:00:00Z' WHERE id=1")
    result = priced_serve_freshness(db, [row], '2026-12-01')
    assert result['fresh'] == 1 and result['unknown'] == 1
    conflict = json.loads(row['pricing_evidence_json'])
    conflict['profiles']['serve_return']['11']['history_ids'] = []
    result = priced_serve_freshness(db, [row, {'match_id': 7, 'pricing_evidence_json': json.dumps(conflict)}], '2026-12-01')
    assert result['unknown_tour_matches'] == 1 and result['fresh'] == 0
    evidence['profiles'] = {}
    result = priced_serve_freshness(db, [{'match_id': 7, 'pricing_evidence_json': json.dumps(evidence)}], '2026-12-01')
    assert result['match_sides'] == 2 and result['unknown'] == 2
    assert priced_serve_freshness(db, [], '2026-12-01')['match_sides'] == 0


def test_invalid_latest_serve_date_is_diagnostic():
    db = _db()
    from tennis_wc.monitor import stale_serve_history
    _insert(db, '2026-11-99', .7, 1)
    warnings = stale_serve_history(db, '2026-12-20')
    assert warnings[0]['warning'] == 'wta_serve_date_invalid'
