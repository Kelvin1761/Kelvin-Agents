from copy import deepcopy
import pytest
from audit import examine, QUERY, _number


def rows():
    common = {'tournament_id':'T', 'year':2026, 'wta_match_id':'M', 'match_date':'2026-10-20',
              'score':'6-4,6-4', 'stats_status':'OK', 'source_provider':'wta_official_stats',
              'ace_count':2., 'double_fault_count':1., 'serve_points':60., 'first_serves_in':40.,
              'first_serve_points_won':25., 'second_serve_points_won':10., 'service_games_played':10.,
              'raw_response_id':42, 'raw_id':42, 'raw_provider':'wta_official_stats',
              'raw_type':'wta_match_stats', 'raw_status':200, 'raw_fetched_at':'2026-10-21T00:00:00Z',
              'raw_created_at':'2026-10-21T00:00:00Z', 'fetched_at':'2026-10-21T00:00:00Z'}
    a = {**common, 'side':'A','won':1,'wta_player_id':'A','opponent_wta_id':'B','player_id':1,'opponent_id':2,
         'break_points_faced':1.,'break_points_saved':1.,'break_points_chances':2.,'break_points_converted':2.}
    b = {**common, 'side':'B','won':0,'wta_player_id':'B','opponent_wta_id':'A','player_id':2,'opponent_id':1,
         'break_points_faced':2.,'break_points_saved':0.,'break_points_chances':1.,'break_points_converted':0.}
    return [a,b]


def test_valid_synthetic_pair_uses_qa_conservation_and_comma_normalization():
    result = examine(rows())
    assert result['diagnosis'] == {'consistent_under_assumptions':1}
    assert result['counts']['paired_matches'] == 1
    assert result['counts']['raw_metadata_ok_sides'] == 2
    assert result['counts']['internal_identity_crosschecked_matches'] == 1
    assert result['counts']['return_break_fields_crosschecked'] == 1
    assert result['counts']['fetch_later_calendar_day_sides'] == 2


def test_wrong_side_identity_date_and_score_are_not_assumed_valid():
    for field, value in [('side','A'), ('wta_player_id','Z'), ('match_date','2026-10-19'), ('score','6-3,6-3')]:
        record = rows()
        record[1][field] = value
        result = examine(record)
        assert result['counts'].get('paired_matches', 0) == 0
        assert sum(result['pair_exclusions'].values()) == 1


def test_conflicts_and_missing_scores_are_explicit():
    record = rows()
    record[0]['service_games_played'] = 5.
    assert examine(record)['diagnosis'] == {'conflict_service_game_count':1}
    record = rows()
    for item in record: item['score'] = 'RET'
    assert examine(record)['diagnosis'] == {'insufficient_score_or_format':1}
    record = rows()
    record[0]['first_serve_points_won'] = 99
    assert examine(record)['counts']['service_point_bounds_consistent_sides'] == 1


def test_pre_cutoff_query_excludes_body_and_filters_both_clocks():
    assert 'response_json' not in QUERY
    assert 'date(s.match_date)<date(?)' in QUERY
    assert 'julianday(s.fetched_at)<julianday(?)' in QUERY
    assert 'julianday(r.fetched_at)<julianday(?)' in QUERY
    assert 'julianday(r.created_at)<julianday(?)' in QUERY
    assert _number(1.5) is None and _number(True) is None


def test_sqlite_query_excludes_post_cutoff_or_missing_raw_metadata():
    import sqlite3
    from audit import CUTOFF
    db = sqlite3.connect(':memory:')
    source_cols = ['tournament_id','year','wta_match_id','side','wta_player_id','opponent_wta_id',
                   'player_id','opponent_id','match_date','won','score','stats_status','source_provider',
                   'ace_count','double_fault_count','serve_points','first_serves_in','first_serve_points_won',
                   'second_serve_points_won','service_games_played','break_points_saved','break_points_faced',
                   'break_points_converted','break_points_chances','raw_response_id','fetched_at']
    raw_cols = ['id','provider_name','entity_type','status_code','fetched_at','created_at']
    db.execute('CREATE TABLE wta_match_stats (' + ','.join(x + ' TEXT' for x in source_cols) + ')')
    db.execute('CREATE TABLE raw_api_responses (' + ','.join(x + ' TEXT' for x in raw_cols) + ')')
    for row in rows():
        db.execute('INSERT INTO wta_match_stats VALUES (' + ','.join('?' for _ in source_cols) + ')',
                   [row[k] for k in source_cols])
    # A pre-cutoff match with a post-cutoff side fetch is not included at all.
    late = {**rows()[0], 'wta_match_id':'LATE','fetched_at':'2026-12-01T00:00:00Z'}
    db.execute('INSERT INTO wta_match_stats VALUES (' + ','.join('?' for _ in source_cols) + ')',
               [late[k] for k in source_cols])
    # Metadata after cutoff must not join, even when the side itself is eligible.
    db.execute('INSERT INTO raw_api_responses VALUES (?,?,?,?,?,?)',
               ['42','wta_official_stats','wta_match_stats','200','2026-10-21T00:00:00Z','2026-12-01T00:00:00Z'])
    result = db.execute(QUERY, (CUTOFF, CUTOFF, CUTOFF, CUTOFF, 'wta_official_stats')).fetchall()
    assert len(result) == 2 and all(row[26] is None for row in result)
    db.close()
