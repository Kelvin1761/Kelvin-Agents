from datetime import datetime
from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tennis_settlement_diagnostic as diag
import data_health_daily as health

NOW = datetime.fromisoformat('2026-12-20T02:38:00+11:00')


def build(path):
    c=sqlite3.connect(path)
    c.executescript('''CREATE TABLE matches(id INTEGER,match_date TEXT,player_a_id INTEGER,player_b_id INTEGER,start_time_utc TEXT);
      CREATE TABLE match_results(match_id INTEGER,source_provider TEXT,winner_player_id INTEGER);
      CREATE TABLE player_match_history(match_date TEXT,source_provider TEXT,history_status TEXT);
      CREATE TABLE prop_tracker(match_id INTEGER,match_date TEXT,result_status TEXT);''')
    c.executemany('INSERT INTO matches VALUES (?,?,?,?,?)',[
        (1,'2026-12-18',1,2,'2026-12-18T10:00:00Z'),
        (2,'2026-12-18',3,4,'2026-12-18T10:00:00Z'),
        (3,'2026-12-18',5,6,'2026-12-18T10:00:00Z'),
        (4,'2026-12-18',7,8,'2026-12-21T10:00:00Z')])
    c.executemany('INSERT INTO match_results VALUES (?,?,?)',[(2,'one',3),(2,'two',3),(3,'one',5),(3,'two',6)])
    c.executemany('INSERT INTO prop_tracker VALUES (?,?,?)',[(1,'2026-12-18','PENDING'),
        (2,'2026-12-18','PENDING'),(2,'2026-12-18','PENDING'),(3,'2026-12-18','PENDING'),
        (4,'2026-12-18','PENDING'),(404,'2026-12-18','PENDING'),(1,'2026-12-19','PENDING')])
    c.commit();c.close()


def snapshot(path):
    c=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)
    c.execute('PRAGMA query_only=ON');c.execute('BEGIN')
    return c


def test_categories_are_mutually_exclusive_and_future_is_subset(tmp_path):
    p=tmp_path/'test.db';build(p);before=p.read_bytes();c=snapshot(p)
    counts=diag.diagnose(c,'2026-12-18',NOW);c.close()
    assert counts == {'pending':6,'no_winner':2,'winner_present':2,
                      'fixture_or_identity_unverified':2,'current_start_future':1,'current_start_unverified':1}
    assert counts['no_winner']+counts['winner_present']+counts['fixture_or_identity_unverified']==counts['pending']
    note=diag.explain(counts)
    assert '同場無勝方資料 2' in note and '已有同場勝方但盤種仍待處理 2' in note
    assert p.read_bytes()==before


def test_rejects_naive_time_or_non_readonly_snapshot(tmp_path):
    p=tmp_path/'test.db';build(p);c=sqlite3.connect(p)
    with pytest.raises(ValueError,match='snapshot'): diag.diagnose(c,'2026-12-18',NOW)
    c.close();c=snapshot(p)
    with pytest.raises(ValueError,match='aware'): diag.diagnose(c,'2026-12-18',datetime(2026,12,20))
    c.close()


def test_output_d2_and_d1_unchanged_status_plus_optional_note(tmp_path):
    p=tmp_path/'test.db';build(p)
    before=health.tennis_output_checks('2026-12-20',p,now=NOW.timestamp())
    assert before[2]['status']=='dormant' and '2026-12-18' in before[2]['error']
    assert '待結算 6' in before[2]['note'] and '已有同場勝方但盤種仍待處理 2' in before[2]['note']
    after=health.tennis_output_checks('2026-12-20',p,now=datetime.fromisoformat('2026-12-20T18:00:00+11:00').timestamp())
    assert '2026-12-19' in after[2]['error'] and '待結算 1' in after[2]['note']


def test_small_legacy_schema_fails_open_and_preserves_alert(tmp_path):
    p=tmp_path/'legacy.db';c=sqlite3.connect(p)
    c.executescript('''CREATE TABLE matches(id INTEGER,match_date TEXT);
        CREATE TABLE match_results(match_id INTEGER,source_provider TEXT,winner_player_id INTEGER);
        CREATE TABLE player_match_history(match_date TEXT,source_provider TEXT,history_status TEXT);
        CREATE TABLE prop_tracker(match_date TEXT,result_status TEXT);''')
    c.executemany('INSERT INTO prop_tracker VALUES (?,?)',[('2026-12-17','WON')]*20+[('2026-12-18','PENDING')]*20)
    c.commit();c.close()
    out=health.tennis_output_checks('2026-12-20',p,now=NOW.timestamp())
    assert out[2]['status']=='dead' and out[2]['note']==''


def test_foreign_winner_and_naive_start_are_unverified(tmp_path):
    p=tmp_path/'test.db';build(p);c=sqlite3.connect(p)
    c.execute('DELETE FROM match_results WHERE match_id=2')
    c.execute('INSERT INTO match_results VALUES (?,?,?)',(2,'bad',999))
    c.execute("UPDATE matches SET start_time_utc='2026-12-18 10:00:00' WHERE id=2")
    c.commit();c.close();c=snapshot(p)
    counts=diag.diagnose(c,'2026-12-18',NOW);c.close()
    assert counts['winner_present']==0
    assert counts['fixture_or_identity_unverified']==4
    assert counts['current_start_unverified']==3


def test_diagnostic_budget_failure_cannot_change_existing_checks(tmp_path,monkeypatch):
    p=tmp_path/'test.db';build(p)
    normal=health.tennis_output_checks('2026-12-20',p,now=NOW.timestamp())
    monkeypatch.setattr(diag,'MAX_MATCHES',0)
    limited=health.tennis_output_checks('2026-12-20',p,now=NOW.timestamp())
    assert [(x['status'],x['error']) for x in limited] == [(x['status'],x['error']) for x in normal]
    assert limited[2]['note']==''


def build_details(path):
    import json
    c = sqlite3.connect(path)
    c.executescript('''CREATE TABLE matches(id INTEGER,player_a_id INTEGER,player_b_id INTEGER,fixture_status TEXT);
      CREATE TABLE match_results(id INTEGER,match_id INTEGER,winner_player_id INTEGER,score_json TEXT);
      CREATE TABLE prop_tracker(match_id INTEGER,match_date TEXT,result_status TEXT,prop_scope TEXT,subject_player_id INTEGER);''')
    c.executemany('INSERT INTO matches VALUES (?,?,?,?)', [(1,11,12,'ACTIVE'),(2,21,22,'ACTIVE'),
        (3,31,32,'ACTIVE'),(4,41,42,'ACTIVE'),(5,51,52,'ACTIVE'),(6,61,62,'ACTIVE')])
    c.executemany('INSERT INTO match_results VALUES (?,?,?,?)', [
        (1,1,11,json.dumps({'player_a_sets':2,'player_b_sets':0,'player_a_games':12,'player_b_games':0})),
        (2,2,21,json.dumps({'player_a_sets':2,'player_b_sets':0})),
        (3,2,21,json.dumps({'player_a_sets':2,'player_b_sets':1})),
        (4,3,31,'{malformed'),
        (5,4,41,json.dumps({'player_a_aces':0, 'player_b_aces':3})),
        (6,5,51,None)])
    c.executemany('INSERT INTO prop_tracker VALUES (?,?,?,?,?)', [
        (1,'2026-12-18','PENDING','player_games',11),
        (1,'2026-12-18','PENDING','player_games',11),
        (1,'2026-12-18','PENDING','player_first_set',11),
        (1,'2026-12-18','PENDING','player_games',999),
        (2,'2026-12-18','PENDING','player_win_set',21),
        (3,'2026-12-18','PENDING','player_games',31),
        (4,'2026-12-18','PENDING','player_aces',41),
        (4,'2026-12-18','PENDING','player_double_faults',41),
        (5,'2026-12-18','PENDING','player_exact_set_score',51),
        (6,'2026-12-18','PENDING','player_games',61),
        (99,'2026-12-18','PENDING','player_games',11),
        (1,'2026-12-18','PENDING','unrecognised',11),
        (1,'2026-12-18','WON','player_games',11),
        (1,'2026-12-19','PENDING','player_games',11)])
    c.commit(); c.close()


def test_pending_field_breakdown_is_aggregate_readonly_and_distinguishes_reasons(tmp_path):
    p = tmp_path / 'details.db'; build_details(p); before = p.read_bytes(); c = snapshot(p)
    result = diag.pending_data_breakdown(c, '2026-12-18', NOW); c.close()
    assert result['status'] == 'observed' and result['pending_rows'] == 12
    families = result['families']
    assert families['player_games'] == {'conflicting_results': 1, 'fields_observed_unverified': 2,
                                       'fixture_unverified': 1, 'no_result_row': 1, 'subject_unverified': 1}
    assert families['first_set'] == {'required_fields_missing': 1}
    assert families['player_sets'] == {'conflicting_results': 1}
    assert families['player_aces'] == {'fields_observed_unverified': 1}
    assert families['player_double_faults'] == {'history_fallback_unchecked': 1}
    assert families['exact_set_score'] == {'selection_unchecked': 1}
    assert families['unknown_scope'] == {'unknown_scope': 1}
    assert sum(sum(v.values()) for v in families.values()) == result['pending_rows']
    assert 'synthetic' not in repr(result) and 'player_a_games' not in repr(result)
    assert p.read_bytes() == before


def test_pending_breakdown_legacy_schema_and_result_size_are_unavailable(tmp_path):
    p = tmp_path / 'legacy.db'; build(p); c = snapshot(p)
    assert diag.pending_data_breakdown(c, '2026-12-18', NOW) == {'status': 'unavailable', 'reason': 'schema_missing'}
    c.close()
    p = tmp_path / 'large.db'; build_details(p); c = sqlite3.connect(p)
    c.execute("UPDATE match_results SET score_json=? WHERE id=1", ('x' * 65537,)); c.commit(); c.close()
    c = snapshot(p)
    assert diag.pending_data_breakdown(c, '2026-12-18', NOW) == {'status': 'unavailable', 'reason': 'result_byte_limit'}
    c.close()


def test_pending_breakdown_timeout_does_not_return_partial_counts(tmp_path, monkeypatch):
    p = tmp_path / 'details.db'; build_details(p); c = snapshot(p)
    monkeypatch.setattr(diag, 'DEADLINE_SECONDS', -1)
    result = diag.pending_data_breakdown(c, '2026-12-18', NOW)
    assert result['status'] == 'unavailable' and result['reason'] in ('query_incomplete', 'time_limit')
    assert c.execute('SELECT 1').fetchone()[0] == 1
    c.close()


def test_detail_counts_hide_unknown_keys_and_require_complete_denominator():
    sample = {'status': 'observed', 'pending_rows': 101, 'families': {
        'first_set': {'no_result_row': 89}, 'player_set_margin': {'no_result_row': 4},
        'player_sets': {'no_result_row': 8}}}
    note = diag.breakdown_note(sample, 101)
    assert '未收到同場賽果 101' in note and '首盤 89、取盤 8、盤差 4' in note
    assert diag.breakdown_note(sample, 100) == ''
    sample['families']['private_label'] = {'private_code': 1}
    assert diag.breakdown_note(sample, 101) == ''
    sample['pending_rows'] = 102
    assert 'private' not in diag.breakdown_note(sample, 102)


def test_breakdown_failure_preserves_original_note_and_alert(tmp_path, monkeypatch):
    p = tmp_path / 'test.db'
    build(p)
    normal = health.tennis_output_checks('2026-12-20', p, now=NOW.timestamp())
    monkeypatch.setattr(diag, 'pending_data_breakdown', lambda *args: 1/0)
    failed = health.tennis_output_checks('2026-12-20', p, now=NOW.timestamp())
    assert failed == normal and '待結算 6' in failed[2]['note']


def test_summary_score_cannot_hide_missing_first_set_or_games(tmp_path):
    import json
    p = tmp_path / 'details.db'; build_details(p)
    c = sqlite3.connect(p)
    c.executemany('INSERT INTO matches VALUES (?,?,?,?)', [
        (7,71,72,'ACTIVE'), (8,81,82,'ACTIVE'), (9,91,92,'ACTIVE')])
    c.executemany('INSERT INTO match_results VALUES (?,?,?,?)', [
        (7,7,71,json.dumps({'player_a_sets':2, 'player_b_sets':0})),
        (8,8,81,json.dumps({'player_a_games':12, 'player_b_games':6})),
        (9,9,91,json.dumps({'other': 'synthetic'}))])
    c.executemany('INSERT INTO prop_tracker VALUES (?,?,?,?,?)', [
        (7,'2026-12-18','PENDING','player_first_set',71),
        (7,'2026-12-18','PENDING','player_games',71),
        (8,'2026-12-18','PENDING','player_first_set_match',81),
        (9,'2026-12-18','PENDING','player_games',91)])
    c.commit();c.close();before=p.read_bytes();c=snapshot(p)
    result = diag.pending_data_breakdown(c, '2026-12-18', NOW);c.close()
    gaps = result['resolver_summary_indicator']
    # Existing match 1 has missing first-set with an A-game summary too.
    assert gaps == {'missing_required_rows': 5, 'summary_indicator_rows': 4,
        'first_set_missing': 3, 'games_missing': 2, 'sets_missing': 1,
        'first_set_missing_with_summary': 3, 'games_missing_with_summary': 1,
        'sets_missing_with_summary': 1}
    note = diag.resolver_gap_note(result)
    assert '4 筆已有比分摘要' in note and '欠首盤 3' in note and '可重疊' in note
    assert 'synthetic' not in note and '71' not in note
    assert p.read_bytes()==before


def test_resolver_gap_note_rejects_invalid_or_unavailable_counts():
    assert diag.resolver_gap_note({'status':'unavailable'}) == ''
    assert diag.resolver_gap_note({'status':'observed', 'resolver_summary_indicator': {
        'missing_required_rows': 1, 'summary_indicator_rows': 2,
        'first_set_missing_with_summary': 0, 'games_missing_with_summary': 0,
        'sets_missing_with_summary': 0}}) == ''
    forged = {'status':'observed', 'pending_rows':1, 'resolver_summary_indicator': {
        'missing_required_rows': 2, 'summary_indicator_rows': 1,
        'first_set_missing': 1, 'games_missing': 1, 'sets_missing': 0,
        'first_set_missing_with_summary': 1, 'games_missing_with_summary': 0,
        'sets_missing_with_summary': 0}}
    assert diag.resolver_gap_note(forged) == ''


def test_fixture_diagnostic_preserves_row_multiplicity_and_dates(tmp_path):
    p = tmp_path/'fixture.db'
    build_details(p)
    with sqlite3.connect(p) as c:
        c.execute('ALTER TABLE matches ADD COLUMN match_date TEXT')
        c.execute("UPDATE matches SET match_date='2026-12-18'")
        c.execute("UPDATE matches SET match_date='2026-12-20',fixture_status='NOT_LISTED' WHERE id=1")
        c.execute("UPDATE matches SET match_date='2026-12-42' WHERE id=2")
    before = p.read_bytes()
    c = snapshot(p)
    d = diag.pending_data_breakdown(c, '2026-12-18', NOW)
    c.close()
    assert d['fixture_timing'] == {'different_day': 5, 'unverified_day': 2, 'same_day': 5, 'not_listed': 5}
    msg = diag.breakdown_note(d, 12)
    assert '5 筆現時賽期' in msg and '5 筆現時冇掛牌' in msg and '唔代表已取消' in msg
    assert p.read_bytes() == before


def test_unverified_timing_never_reports_relisting_or_cancelled(tmp_path):
    p = tmp_path/'old.db'
    build_details(p)
    c = snapshot(p)
    d = diag.pending_data_breakdown(c, '2026-12-18', NOW)
    c.close()
    assert d['fixture_timing'] is None and '掛牌' not in diag.breakdown_note(d, 12)
    base = {'same_day': 3, 'different_day': 1, 'unverified_day': 0, 'not_listed': 1}
    for changed in ({'same_day': 2}, {'different_day': True}, {'not_listed': 5}, {'not_listed': -1}):
        assert not diag._fixture_timing_note({**base, **changed}, 4)


def test_distinct_fixtures_reported_only_if_all_pending_ids_resolve(tmp_path):
    p = tmp_path/'fixtures.db'
    build_details(p)
    c = snapshot(p)
    original = diag.pending_data_breakdown(c, '2026-12-18', NOW)
    c.close()
    assert original['fixture_records'] is None
    assert '賽事編號' not in diag.breakdown_note(original, 12)
    with sqlite3.connect(p) as cx:
        cx.execute('UPDATE prop_tracker SET match_id=1 WHERE match_id=99')
    c = snapshot(p)
    aligned = diag.pending_data_breakdown(c, '2026-12-18', NOW)
    c.close()
    assert aligned['fixture_records'] == 6
    assert '12 個待結盤涉及 6 個賽事編號' in diag.breakdown_note(aligned, 12)
    for invalid in [None, True, 0, -1, 13, 'private']:
        assert '賽事編號' not in diag.breakdown_note(dict(aligned, fixture_records=invalid),12)
