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
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    settle_props(db, today='2026-06-02')
    db.execute("INSERT INTO match_results (match_id, winner_player_id, score_json, source_provider, created_at) VALUES (1, 2, '{}', 'b', 'now')")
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
    assert db.execute('SELECT COUNT(*) FROM match_results').fetchone()[0] == 1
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
    # Independent clean fixture: duplicate rows in two files are one claim.
    db.execute("DELETE FROM match_results")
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


def test_rematch_conflict_quarantines_previously_imported_result(db, monkeypatch):
    from tennis_wc.store.results import conflicting_result_matches
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    old = TML_HALLE | {'tourney_name': 'Stuttgart'}
    other = TML_HALLE | {'tourney_name': "'s-Hertogenbosch", 'tourney_date': '20260518'}
    assert tml._store_rows([old], {'2026-06-01'})[0] == 1
    assert tml._store_rows([old, other], {'2026-06-01'})[0] == 0
    assert 1 in conflicting_result_matches(db)
    assert tml._store_rows([old], {'2026-06-01'})[0] == 0
    assert 1 in conflicting_result_matches(db)


def test_legacy_settlement_does_not_change_on_first_run(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    db.execute("UPDATE prop_tracker SET result_status='LOST', actual_value=1, profit_loss_units=-1")
    settle_props(db, today='2026-06-02')
    assert tuple(db.execute('SELECT result_status, actual_value, profit_loss_units FROM prop_tracker').fetchone()) == ('LOST', 1, -1)


def test_qualifying_round_general_matches_specific(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE matches SET round='QUALIFYING'")
    assert tml._store_rows([TML_HALLE | {'round': 'Q1'}], {'2026-06-01'})[0] == 1
    db.execute("UPDATE matches SET round='Q2'")
    assert tml._store_rows([TML_HALLE | {'round': 'Q1'}], {'2026-06-01'})[0] == 0
    assert tml._store_rows([TML_HALLE | {'round': 'QUALIFYING'}], {'2026-06-01'})[0] == 1


def test_tml_separate_imports_different_events_are_quarantined(db, monkeypatch):
    from tennis_wc.store.results import conflicting_result_matches
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    first = TML_HALLE | {'tourney_name': 'Blumenau', 'tourney_id': '2026-27243'}
    old = first | {'tourney_name': 'Rio', 'tourney_id': '2026-26416', 'tourney_date': '20260518', 'score': '6-2 6-2'}
    assert tml._store_rows([first], {'2026-06-01'})[0] == 1
    assert tml._store_rows([old], {'2026-06-01'})[0] == 0
    assert 1 in conflicting_result_matches(db)


def test_clv_disputed_result_has_no_winner(db):
    from tennis_wc.select.betfair_clv import _winner_a
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    db.execute("UPDATE match_results SET score_json=?", (json.dumps({'source_conflict': True}),))
    assert _winner_a(db, 1, 1) is None


def test_tml_same_event_score_correction_and_rerun(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    assert tml._store_rows([TML_HALLE], {'2026-06-01'})[0] == 1
    corrected = TML_HALLE | {'score': '6-4 6-3'}
    assert tml._store_rows([corrected], {'2026-06-01'})[0] == 1
    assert tml._store_rows([corrected], {'2026-06-01'})[0] == 1
    payload = json.loads(db.execute('SELECT score_json FROM match_results').fetchone()[0])
    assert payload['player_a_games'] == 12 and payload['source_match']['score'] == '6-4 6-3'


def test_tml_cross_batch_qualifying_and_main_rounds_conflict(db, monkeypatch):
    from tennis_wc.store.results import conflicting_result_matches
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE matches SET round=''")
    main = TML_HALLE | {'round': 'R32'}
    qualifying = TML_HALLE | {'round': 'Q2', 'winner_name': 'Daniil Medvedev', 'loser_name': 'Alexander Zverev'}
    assert tml._store_rows([main], {'2026-06-01'})[0] == 1
    assert tml._store_rows([qualifying], {'2026-06-01'})[0] == 0
    assert 1 in conflicting_result_matches(db)


def test_tml_alias_selection_remains_stable_across_reruns(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    earlier = TML_HALLE | {'tourney_id': '2026-440', 'tourney_name': "'s-Hertogenbosch", 'tourney_date': '20260518'}
    for _ in range(5):
        assert tml._store_rows([earlier, TML_HALLE], {'2026-06-01'})[0] == 1
        assert not json.loads(db.execute('SELECT score_json FROM match_results').fetchone()[0]).get('source_conflict')


def test_fixture_qualifying_final_rejects_main_draw(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE matches SET round='Qualifying Final'")
    assert tml._store_rows([TML_HALLE], {'2026-06-01'})[0] == 0
    assert tml._store_rows([TML_HALLE | {'round': 'Q2'}], {'2026-06-01'})[0] == 1


def test_fixture_round_one_accepts_main_draw_but_rejects_qualifying(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE matches SET round='Round 1'")
    assert tml._store_rows([TML_HALLE | {'round': 'Q2'}], {'2026-06-01'})[0] == 0
    assert tml._store_rows([TML_HALLE], {'2026-06-01'})[0] == 1


def test_tml_same_identified_match_date_update(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    first = TML_HALLE | {'match_num': '12'}
    updated = first | {'tourney_date': '20260601', 'tourney_name': 'ATP Halle'}
    assert tml._store_rows([first], {'2026-06-01'})[0] == 1
    for _ in range(2):
        assert tml._store_rows([updated], {'2026-06-01'})[0] == 1
    assert not json.loads(db.execute('SELECT score_json FROM match_results').fetchone()[0]).get('source_conflict')


def test_tml_group_round_does_not_conflict_with_final(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE players SET name='Darwin Blanch' WHERE id=1")
    db.execute("UPDATE players SET name='Rafael Jodar' WHERE id=2")
    db.execute("UPDATE matches SET round='Final'")
    final = TML_HALLE | {'round': 'F', 'winner_name': 'Rafael Jodar', 'loser_name': 'Darwin Blanch', 'score': '6-4 6-4 4-6 6-3'}
    group = final | {'round': 'RR', 'score': '6-4 6-4 6-4'}
    assert tml._store_rows([group, final], {'2026-06-01'})[0] == 1
    assert db.execute('SELECT winner_player_id FROM match_results').fetchone()[0] == 2
    assert tml._rounds_conflict('Group Stage', 'F')


def test_tml_conflict_preserves_previous_winner(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    first = TML_HALLE | {'winner_name': 'Daniil Medvedev', 'loser_name': 'Alexander Zverev'}
    other = first | {'tourney_id': '2026-440', 'tourney_name': 'Stuttgart'}
    assert tml._store_rows([first], {'2026-06-01'})[0] == 1
    assert tml._store_rows([other], {'2026-06-01'})[0] == 0
    assert db.execute('SELECT winner_player_id FROM match_results').fetchone()[0] == 2


def test_settlement_locks_before_reading_conflicts(db, monkeypatch):
    import sqlite3
    import pytest
    from tennis_wc.settle import props
    path = db.execute('PRAGMA database_list').fetchone()[2]
    original = props.conflicting_result_matches

    def check_lock(conn):
        other = sqlite3.connect(path, timeout=0)
        try:
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                other.execute("INSERT INTO match_results (match_id, winner_player_id, source_provider, score_json, created_at) VALUES (1, 2, 'racer', '{}', 'now')")
        finally:
            other.close()
        return original(conn)

    monkeypatch.setattr(props, 'conflicting_result_matches', check_lock)
    assert props.settle_props(db, today='2026-06-02')['held_conflicting_results'] == 1


def test_tml_completed_refresh_resolves_corrected_date_but_partial_does_not(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    old = TML_HALLE | {'tourney_name': 'Stuttgart', 'tourney_id': '2026-321', 'match_num': '1'}
    other = TML_HALLE | {'tourney_name': "'s-Hertogenbosch", 'tourney_id': '2026-322', 'match_num': '1', 'tourney_date': '20260518'}
    assert tml._store_rows([old, other], {'2026-06-01'})[0] == 0
    assert tml._store_rows([old], {'2026-06-01'})[0] == 0
    assert tml._store_rows([old, other | {'tourney_date': '20260510'}], {'2026-06-01'}, complete=True)[0] == 1
    assert tml._store_rows([old], {'2026-06-01'}, complete=True)[0] == 1


def test_tml_rr_same_number_date_correction_in_batch_and_rerun(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE matches SET round='Group Stage'")
    first = TML_HALLE | {'tourney_id': '2026-888', 'match_num': '2', 'round': 'RR'}
    updated = first | {'tourney_date': '20260526'}
    assert tml._store_rows([first, updated], {'2026-06-01'})[0] == 1
    assert tml._store_rows([first], {'2026-06-01'})[0] == 1


def test_tml_draw_size_identifies_ordinal_round(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE matches SET round='Round 3'")
    shanghai = TML_HALLE | {'tourney_name': 'Shanghai', 'round': 'R32', 'draw_size': '96'}
    beijing = TML_HALLE | {'tourney_name': 'Beijing', 'round': 'R16', 'draw_size': '32'}
    assert tml._store_rows([shanghai, beijing], {'2026-06-01'})[0] == 1
    assert tml._store_rows([shanghai | {'draw_size': ''}], {'2026-06-01'})[0] == 1


def test_tml_semifinal_does_not_match_third_round_in_32_draw(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE players SET name='Alejandro Tabilo' WHERE id=1")
    db.execute("UPDATE players SET name='Rafael Jodar' WHERE id=2")
    db.execute("UPDATE matches SET round='Round 3'")
    row = TML_HALLE | {'winner_name': 'Alejandro Tabilo', 'loser_name': 'Rafael Jodar'}
    washington = row | {'tourney_name': 'Washington', 'round': 'SF', 'draw_size': '32'}
    cincinnati = row | {'tourney_name': 'Cincinnati', 'round': 'R32', 'draw_size': '96'}
    assert tml._store_rows([washington, cincinnati], {'2026-06-01'})[0] == 1
    assert tml._rounds_conflict('QF', 'Round 3', 32) is False
    assert tml._rounds_conflict('F', 'Round 3', 32) is True
    assert tml._rounds_conflict('SF', 'Round 3', None) is False


def test_tml_fourth_round_filters_chengdu_final_for_shanghai_20395(db, monkeypatch):
    tml = _sportsbet_halle_fixture(db, monkeypatch)
    db.execute("UPDATE players SET name='Alejandro Davidovich Fokina' WHERE id=1")
    db.execute("UPDATE players SET name='Hubert Hurkacz' WHERE id=2")
    db.execute("UPDATE matches SET round='Round 4'")
    db.execute("UPDATE tournaments SET name='ATP Shanghai'")
    shanghai = TML_HALLE | {'tourney_id': '2023-5014', 'match_num': '1', 'tourney_name': 'Shanghai',
                           'round': 'R16', 'draw_size': '96', 'winner_name': 'Hubert Hurkacz',
                           'loser_name': 'Alejandro Davidovich Fokina', 'w_ace': '21', 'l_ace': '3'}
    chengdu = shanghai | {'tourney_id': '2023-7581', 'tourney_name': 'Chengdu',
                          'round': 'F', 'draw_size': '28'}
    for _ in range(2):
        report = {}
        assert tml._store_rows([chengdu, shanghai], {'2026-06-01'}, report)[0] == 1
        assert not report['conflicts']
        result = json.loads(db.execute('SELECT score_json FROM match_results').fetchone()[0])
        assert (result['player_a_aces'], result['player_b_aces']) == (3, 21)
    assert not tml._rounds_conflict('F', 'Round 4', None)
    assert tml._rounds_conflict('F', 'Round 4', 28)
    assert not tml._rounds_conflict('R16', 'Round 4', 96)
    assert not tml._rounds_conflict('F', 'Round 5', 28)
    assert not tml._rounds_conflict('F', 'Round 7', 128)


def test_pending_contract_must_match_original_quote_before_grade(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    db.execute("""UPDATE prop_tracker SET market_key='player_game_handicap_2.5',
        prop_scope='player_game_margin', line=-2.5, side='over', selection='P1 (+2.5)',
        feed_market_key='game_handicap', feed_market_name='Game Handicap',
        feed_selection_name='P1 +2.5', feed_line=2.5""")
    prop_id = db.execute('SELECT id FROM prop_tracker').fetchone()[0]
    quote = dict(match_id=1,market_key='game_handicap',market_name='Game Handicap',
                 selection_name='P1 +2.5',line=2.5,odds=1.9)
    for original in (None, dict(quote, market_name='2nd Set Game Handicap'),
                     dict(quote, line=-2.5), dict(quote, odds=3.7), dict(quote, selection_name='P2 +2.5')):
        db.execute("UPDATE prop_tracker SET pricing_evidence_json=?",
                   (json.dumps(dict(version=1, quote=original)),))
        for _ in range(2):
            out = settle_props(db, '2026-06-02')
            assert out['needs_review_prop_ids'] == [prop_id] and out['graded'] == 0
            assert tuple(db.execute('SELECT result_status, profit_loss_units FROM prop_tracker').fetchone()) == ('PENDING',None)
    second_set = dict(quote, market_name='2nd Set Game Handicap')
    db.execute("UPDATE prop_tracker SET feed_market_name=?, pricing_evidence_json=?",
               (second_set['market_name'], json.dumps(dict(version=1, quote=second_set))))
    assert settle_props(db, '2026-06-02')['needs_review_prop_ids'] == [prop_id]
    db.execute("UPDATE prop_tracker SET feed_market_name='Game Handicap'")
    db.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(dict(version=1, quote=quote)),))
    assert settle_props(db, '2026-06-02')['graded'] == 1
    assert settle_props(db, '2026-06-02')['graded'] == 0
    assert db.execute('SELECT result_status FROM prop_tracker').fetchone()[0] == 'WON'


def test_pending_integer_total_cannot_award_a_win_on_equality(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    quote = dict(match_id=1, market_key='total_games',market_name='P1 Total Games',
                 selection_name='Over 12',line=12,odds=1.9)
    db.execute("""UPDATE prop_tracker SET line=12, selection='Over 12', market_key='player_total_games_1_12',
        feed_line=12, feed_selection_name='Over 12', pricing_evidence_json=?""",
        (json.dumps(dict(version=1, quote=quote)),))
    for _ in range(2):
        out = settle_props(db, '2026-06-02')
        assert out['graded'] == 0 and len(out['needs_review_prop_ids']) == 1
        assert tuple(db.execute('SELECT result_status, actual_value, profit_loss_units FROM prop_tracker').fetchone()) == ('PENDING',None,None)


def test_featured_first_contract_survives_a_later_tracker_price(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    pid = db.execute('SELECT id FROM prop_tracker').fetchone()[0]
    db.execute("""INSERT INTO featured_picks(prop_id, match_id, match_date, rank, run_label, market_key,
        selection, feed_market_name, feed_selection_name, start_time_utc, odds, featured_at)
        VALUES (?,1,'2026-06-01',1,'early','player_total_games_1_10.5','Over 10.5','P2 Total Games',
        'Over 10.5','2026-06-01T12:00:00Z',1.92,'2026-06-01T09:00:00Z')""", (pid,))
    for _ in range(2):
        result = settle_props(db, '2026-06-02')
        assert result['graded'] == 0 and result['needs_review_prop_ids'] == [pid]


def test_original_and_refreshed_labels_can_describe_the_same_contract(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    pid = db.execute('SELECT id FROM prop_tracker').fetchone()[0]
    db.execute("""INSERT INTO featured_picks(prop_id, match_id, match_date, rank, run_label, market_key,
        selection, feed_market_name, feed_selection_name, start_time_utc, odds, featured_at)
        VALUES (?,1,'2026-06-01',1,'early','player_total_games_1_10.5','Over 10.5','P1 Total Games 10.5',
        'Over 10.5','2026-06-01T12:00:00Z',1.92,'2026-06-01T09:00:00Z')""", (pid,))
    original = dict(db.execute('SELECT * FROM prop_tracker').fetchone())
    frozen = json.loads(original['pricing_evidence_json'])
    frozen['quote']['market_name'] = 'P2 Total Games'
    original['pricing_evidence_json'] = json.dumps(frozen)
    db.execute('UPDATE featured_picks SET frozen_evidence_json=?',
               (json.dumps({'prop': original}),))
    assert settle_props(db, '2026-06-02')['needs_review_prop_ids'] == [pid]
    db.execute('UPDATE featured_picks SET frozen_evidence_json=NULL')
    assert settle_props(db, '2026-06-02')['graded'] == 1


def test_late_result_cannot_reopen_an_unverified_void(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    db.execute("UPDATE prop_tracker SET result_status='VOID', profit_loss_units=0, pricing_evidence_json=NULL")
    assert settle_props(db, '2026-06-25')['revived_from_void'] == 0
    assert db.execute('SELECT result_status FROM prop_tracker').fetchone()[0] == 'VOID'


def test_under_handicap_grades_the_opponent_on_the_subjects_margin(db):
    from tennis_wc.settle.props import settle_props
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    quote = dict(match_id=1, market_key='game_handicap', market_name='Game Handicap',
                 selection_name='P2 +6.5', line=6.5, odds=1.9)
    db.execute("""UPDATE prop_tracker SET market_key='player_game_handicap_6.5', prop_scope='player_game_margin',
        line=6.5, side='under', selection='P2 (+6.5)', feed_market_key='game_handicap',
        feed_market_name='Game Handicap', feed_selection_name='P2 +6.5', feed_line=6.5, pricing_evidence_json=?""",
        (json.dumps(dict(version=1,quote=quote)),))
    assert settle_props(db, '2026-06-02')['graded'] == 1
    assert tuple(db.execute('SELECT result_status,actual_value FROM prop_tracker').fetchone()) == ('WON',5.0)


def test_handicap_preserves_accented_player_identity_at_pricing_and_settlement(db):
    from tennis_wc.pricing.quotes import spreads
    from tennis_wc.settle.props import settle_props

    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    db.execute("UPDATE players SET name='Jan Kumstát' WHERE id=1")
    quote = dict(match_id=1, market_key='game_handicap', market_name='Game Handicap',
                 selection_name='Jan Kumstat +2.5', line=2.5, odds=1.9)
    pair = [quote, dict(quote, selection_name='P2 -2.5', line=-2.5)]
    db.execute("""UPDATE prop_tracker SET market_key='player_game_handicap_2.5',
        prop_scope='player_game_margin', side='over', line=-2.5, selection='Jan Kumstat (+2.5)',
        feed_market_key='game_handicap', feed_market_name='Game Handicap',
        feed_selection_name='Jan Kumstat +2.5', feed_line=2.5, pricing_evidence_json=?""",
               (json.dumps(dict(version=1, quote=quote)),))
    for opponent, expected in [('Jan Kumstat', 0), ('P2', 1)]:
        db.execute('UPDATE players SET name=? WHERE id=2', (opponent,))
        assert len(spreads(pair, dict(a_name='Jan Kumstát', b_name=opponent),
                           'player_game_handicap')) == expected
        result = settle_props(db, '2026-06-02')
        assert result['graded'] == expected
        assert len(result['needs_review_prop_ids']) == 1 - expected
    assert settle_props(db, '2026-06-02')['graded'] == 0


def test_frozen_player_id_requires_the_recorded_merge_on_the_same_side(db):
    from tennis_wc.sources.identity import ensure_identity_schema
    from tennis_wc.settle.props import settle_props

    ensure_identity_schema(db)
    db.execute("DELETE FROM match_results WHERE source_provider='b'")
    db.execute("UPDATE players SET name='Yexin Ma', tour='WTA' WHERE id=1")
    db.execute("""INSERT INTO players(id,name,tour,source_provider,created_at,updated_at,canonical_player_id)
        VALUES (3,'YeXin Ma','UNKNOWN','test','now','now',1)""")
    db.execute("""INSERT INTO player_aliases(alias_norm,canonical_player_id,source)
                  VALUES ('yexin ma',1,'merge')""")
    original = dict(db.execute('SELECT * FROM prop_tracker').fetchone())
    evidence = json.loads(original['pricing_evidence_json'])
    evidence['quote']['market_name'] = 'YeXin Ma Total Games'
    evidence['fixture'] = dict(id=1, player_a_id=3, player_b_id=2)
    db.execute("UPDATE prop_tracker SET feed_market_name=?, pricing_evidence_json=?",
               (evidence['quote']['market_name'], json.dumps(evidence)))
    original = dict(db.execute('SELECT * FROM prop_tracker').fetchone())
    original['subject_player_id'] = 3  # frozen before the identity merge updated the ledger
    db.execute("""INSERT INTO featured_picks(prop_id,match_id,match_date,rank,run_label,market_key,selection,
        feed_market_name,feed_selection_name,start_time_utc,odds,featured_at,frozen_evidence_json)
        SELECT id,match_id,match_date,1,'early',market_key,selection,feed_market_name,feed_selection_name,
        '2026-06-01T12:00:00Z',decimal_odds,recorded_at,? FROM prop_tracker""",
               (json.dumps({'prop': original}),))
    assert settle_props(db, '2026-06-02')['needs_review_prop_ids'] == [original['id']]
    db.execute("""INSERT INTO player_merge_log(canonical_player_id,canonical_name,duplicate_id,duplicate_name,merged_at)
                  VALUES (1,'Yexin Ma',3,'YeXin Ma','2026-06-02T00:00:00Z')""")
    swapped = dict(evidence, fixture=dict(id=1, player_a_id=2, player_b_id=3))
    db.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(swapped),))
    assert settle_props(db, '2026-06-02')['needs_review_prop_ids'] == [original['id']]
    db.execute("UPDATE prop_tracker SET pricing_evidence_json=?", (json.dumps(evidence),))
    assert settle_props(db, '2026-06-02')['graded'] == 1
    assert settle_props(db, '2026-06-02')['graded'] == 0
