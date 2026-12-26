# ruff: noqa: F811 — pytest 共用夾具要同名參數
import json

from test_result_consensus import db  # noqa: F401 — 共用夾具


def test_tml_direction_uses_pair_match():
    from tennis_wc.sources.ingest_tennismylife import _score_payload
    match = {'player_a_name': 'Alex Wong', 'player_b_name': 'Alan Wong'}
    score = _score_payload({'winner_name': 'Alan Wong', 'loser_name': 'Alex Wong', 'score': '6-1 6-1'}, match)
    assert score['player_b_sets'] == 2


def test_espn_retirement_is_flagged():
    from tennis_wc.settle.results import _score_from_espn_raw
    raw = {'status': {'type': {'name': 'STATUS_RETIRED', 'completed': True}}, 'competitors': [
        {'athlete': {'displayName': 'Alice'}, 'linescores': [{'value': 6}, {'value': 2}]},
        {'athlete': {'displayName': 'Beth'}, 'linescores': [{'value': 2}, {'value': 0}]},
    ]}
    assert _score_from_espn_raw(raw, {'player_a_name': 'Alice', 'player_b_name': 'Beth'})['retired']


def test_corrected_settlement_is_regraded(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    settle_props(db, today='2026-06-02')
    db.execute("UPDATE match_results SET winner_player_id=2, score_json=?", (json.dumps({'player_a_games': 5, 'player_b_games': 12, 'player_a_sets': 0, 'player_b_sets': 2}),))
    settle_props(db, today='2026-06-02')
    assert db.execute('SELECT result_status FROM prop_tracker').fetchone()[0] == 'LOST'


def test_disputed_previously_settled_is_held(db):
    from tennis_wc.settle.props import settle_props
    db.execute("UPDATE prop_tracker SET result_status='WON',actual_value=12,profit_loss_units=0.9")
    first = settle_props(db, today='2026-06-02')
    assert db.execute('SELECT result_status FROM prop_tracker').fetchone()[0] == 'PENDING'
    prop_id = db.execute('SELECT id FROM prop_tracker').fetchone()[0]
    assert first['needs_review_prop_ids'] == [prop_id]
    assert settle_props(db, today='2026-06-02')['needs_review_prop_ids'] == [prop_id]
    db.execute("UPDATE match_results SET winner_player_id=1 WHERE source_provider='b'")
    assert settle_props(db, today='2026-06-02')['needs_review_prop_ids'] == []


def _sportsbet_halle_fixture(db, monkeypatch):
    """Fixture as ingest_odds writes it: Sportsbet label 'ATP Halle', real names, TML-style round."""
    from tennis_wc.sources import ingest_tennismylife as tml
    db.execute("INSERT INTO tournaments (id,name,tour,external_id,source_provider,created_at,updated_at) "
               "VALUES (1,'ATP Halle','ATP','competition-atp-halle','sportsbet','now','now')")
    db.execute("UPDATE players SET name='Alexander Zverev' WHERE id=1")
    db.execute("UPDATE players SET name='Daniil Medvedev' WHERE id=2")
    db.execute("UPDATE matches SET round='R32'")
    db.execute('DELETE FROM match_results')
    monkeypatch.setattr(tml, 'get_connection', lambda: db)
    return tml


# TennisMyLife CSV layout: plain city name, tournament START date, winner/loser columns.
TML_HALLE = {'tourney_id': '2026-500', 'tourney_name': 'Halle', 'tourney_date': '20260525', 'round': 'R32',
             'winner_name': 'Alexander Zverev', 'loser_name': 'Daniil Medvedev',
             'score': '7-6(4) 6-3', 'w_ace': '9', 'l_ace': '4'}


def test_tml_sportsbet_label_differs_from_tml_name_and_still_imports(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    report = {}
    assert tml._store_rows([TML_HALLE], {'2026-06-01'}, report)[0] == 1
    assert tml._store_rows([TML_HALLE], {'2026-06-01'})[0] == 1
    assert db.execute('SELECT COUNT(*) FROM match_results').fetchone()[0] == 1
    assert report['tournament_name_warnings'] == [] and report['conflicts'] == []
    stored = db.execute('SELECT winner_player_id, score_json FROM match_results').fetchone()
    assert stored[0] == 1 and json.loads(stored[1])['player_a_aces'] == 9


def test_tml_unrecognised_tournament_name_only_warns(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    report = {}
    row = TML_HALLE | {'tourney_name': 'Boss Open'}
    assert tml._store_rows([row], {'2026-06-01'}, report)[0] == 1
    assert report['tournament_name_warnings'][0]['source_tournament'] == 'Boss Open'


def test_tml_wrong_round_or_outside_window_is_not_imported(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    for changes in ({'round': 'R16'}, {'tourney_date': '20260511'}):
        assert tml._store_rows([TML_HALLE | changes], {'2026-06-01'})[0] == 0


def test_tml_rematch_inside_window_is_held_unless_alias_identifies_event(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    earlier = TML_HALLE | {'tourney_id': '2026-440', 'tourney_name': "'s-Hertogenbosch", 'tourney_date': '20260518',
                           'winner_name': 'Daniil Medvedev', 'loser_name': 'Alexander Zverev', 'score': '6-2 6-4'}
    other = TML_HALLE | {'tourney_id': '2026-321', 'tourney_name': 'Stuttgart'}
    report = {}
    assert tml._store_rows([earlier, other], {'2026-06-01'}, report)[0] == 0
    assert len(report['conflicts']) == 1
    assert db.execute('SELECT COUNT(*) FROM match_results').fetchone()[0] == 0
    # The confirmed alias table places "Halle" at "ATP Halle": that row is the one.
    assert tml._store_rows([earlier, TML_HALLE], {'2026-06-01'})[0] == 1
    assert db.execute('SELECT winner_player_id FROM match_results').fetchone()[0] == 1


def test_tml_rematch_split_across_files_is_still_held(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    earlier = TML_HALLE | {'tourney_name': "'s-Hertogenbosch", 'tourney_date': '20260518',
                           'winner_name': 'Daniil Medvedev', 'loser_name': 'Alexander Zverev', 'score': '6-2 6-4'}
    other = TML_HALLE | {'tourney_name': 'Stuttgart'}
    files = {'files': [{'name': 'ongoing_tourneys.csv', 'url': 'u1'}, {'name': '2026.csv', 'url': 'u2'}]}
    monkeypatch.setattr(tml, '_download_json', lambda url: files)
    monkeypatch.setattr(tml, '_download_csv', lambda url: [other] if url == 'u1' else [earlier])
    summary = tml.ingest_tennismylife_results('2026-06-01')
    assert summary['results_imported'] == 0 and len(summary['conflicting_fixtures']) == 1
    # The same match listed in both files is one claim, not a conflict.
    monkeypatch.setattr(tml, '_download_csv', lambda url: [dict(TML_HALLE)])
    assert tml.ingest_tennismylife_results('2026-06-01')['results_imported'] == 1


def test_correction_audit_records_old_and_new_and_is_idempotent(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    settle_props(db, today='2026-06-02')
    db.execute("UPDATE match_results SET winner_player_id=2, score_json=?", (json.dumps({'player_a_games': 5, 'player_b_games': 12, 'player_a_sets': 0, 'player_b_sets': 2}),))
    settle_props(db, today='2026-06-02')
    settle_props(db, today='2026-06-02')
    audit = db.execute('SELECT * FROM prop_settlement_audit ORDER BY id').fetchall()
    assert len(audit) == 2
    assert json.loads(audit[0]['results_json'])[0]['score_json'] != json.loads(audit[1]['results_json'])[0]['score_json']
    assert audit[1]['old_status'] == 'WON' and audit[1]['new_status'] == 'LOST' and audit[1]['changed_at']


def test_espn_pair_direction_and_normal_final():
    from tennis_wc.settle.results import _score_from_espn_raw
    raw = {'status': {'type': {'name': 'STATUS_FINAL', 'completed': True}}, 'competitors': [
        {'athlete': {'displayName': 'Alan Wong'}, 'linescores': [{'value': 6}, {'value': 6}]},
        {'athlete': {'displayName': 'Alex Wong'}, 'linescores': [{'value': 1}, {'value': 1}]},
    ]}
    score = _score_from_espn_raw(raw, {'player_a_name': 'Alex Wong', 'player_b_name': 'Alan Wong'})
    assert score['player_b_sets'] == 2 and not score.get('retired')


def test_espn_retirement_voids_pending_prop(db):
    from tennis_wc.settle.results import _score_from_espn_raw
    from tennis_wc.settle.props import settle_props
    raw = {'status': {'type': {'name': 'STATUS_RETIRED', 'completed': True}}, 'competitors': [
        {'athlete': {'displayName': 'P1'}, 'linescores': [{'value': 6}, {'value': 2}]},
        {'athlete': {'displayName': 'P2'}, 'linescores': [{'value': 2}, {'value': 0}]},
    ]}
    score = _score_from_espn_raw(raw, {'player_a_name': 'P1', 'player_b_name': 'P2'})
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    db.execute('UPDATE match_results SET score_json=?', (json.dumps(score),))
    settle_props(db, today='2026-06-02')
    assert db.execute('SELECT result_status FROM prop_tracker').fetchone()[0] == 'VOID'
