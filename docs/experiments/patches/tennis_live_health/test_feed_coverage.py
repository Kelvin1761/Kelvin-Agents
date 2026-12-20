import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

spec=importlib.util.spec_from_file_location('feed_coverage',Path(__file__).with_name('feed_coverage.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)


def test_provider_title_is_only_label_not_official_classification():
    assert m.label('ITF W15 Somecity XYZ')=='ITF_label'
    assert m.label('UTR Women Somecity XYZ')=='UTR_label'
    assert m.label('Unknown')=='other_or_unknown'
    assert m.public_title('UTR Women Somecity XYZ') == 'UTR Women Somecity XYZ'
    assert m.public_title('Private Player - Other') is None


def test_fixed_window_readonly_and_raw_projection_redacts_players(tmp_path):
    db=tmp_path/'x.db';c=sqlite3.connect(db)
    c.executescript('''CREATE TABLE prop_tracker(match_date TEXT,match_id INTEGER,result_status TEXT);
       CREATE TABLE match_results(match_id INTEGER,winner_player_id INTEGER);
       CREATE TABLE matches(id INTEGER,tour TEXT,fixture_status TEXT,source_provider TEXT,tournament_id INTEGER,market_event_id TEXT,player_a_id INTEGER,player_b_id INTEGER);
       CREATE TABLE tournaments(id INTEGER,name TEXT,source_provider TEXT,external_id TEXT);
       CREATE TABLE provider_entities(provider_name TEXT,entity_type TEXT,provider_entity_id TEXT,internal_entity_id INTEGER);
       CREATE TABLE player_match_history(match_date TEXT,tour TEXT,tournament_external_id TEXT,player_id INTEGER,opponent_id INTEGER,source_provider TEXT,history_status TEXT);
       CREATE TABLE raw_api_responses(id INTEGER,provider_name TEXT,entity_type TEXT,fetched_at TEXT,created_at TEXT,status_code INTEGER,response_json TEXT,endpoint TEXT);''')
    c.executemany('INSERT INTO prop_tracker VALUES (?,?,?)',[('2026-12-18',1,'PENDING'),('2026-12-20',2,'PENDING')])
    c.executemany('INSERT INTO matches VALUES (?,?,?,?,?,?,?,?)',[(1,'WTA','ACTIVE','sportsbet',7,'event',1,2),(2,'WTA','ACTIVE','sportsbet',7,'event2',1,2)])
    c.execute('INSERT INTO tournaments VALUES (?,?,?,?)',(7,'UTR Women Somecity XYZ','sportsbet','t1'))
    raw=[{'match_date':'2026-12-18','tour':'WTA','player_id':'p1','opponent_id':'p2','tournament_id':'t2','player_name':'private name'},
         {'match_date':'2026-12-20','tour':'WTA','player_id':'p1','opponent_id':'p2','tournament_id':'t2'}]
    c.execute('INSERT INTO raw_api_responses VALUES (?,?,?,?,?,?,?,?)',(1,'composite','match_history','2026-12-18T10:00:00Z','2026-12-18T10:00:00Z',200,json.dumps(raw),'/history'))
    c.executemany('INSERT INTO provider_entities VALUES (?,?,?,?)',[('composite','player','p1',1),('composite','player','p2',2),('composite','tournament','t2',7)])
    c.commit();c.close();before=db.read_bytes()
    out=m.inspect(db)
    assert out['groups'][0]['provider_title_label']=='UTR_label'
    assert out['groups'][0]['matches']==1
    assert out['latest_composite_history_cache']['projected_rows'][0]['n']==1
    assert out['latest_composite_history_cache']['same_day_pair_and_tournament_near_candidates'][0]['n']==1
    assert out['latest_composite_history_cache']['raw_to_active_history_key_counts'][0]['status']=='history_key_missing'
    assert not out['exact_event_match_verified']
    assert 'private name' not in json.dumps(out) and '2026-12-20' not in json.dumps(out)
    assert db.read_bytes()==before


def test_archived_feed_receipt_roundtrip_and_corruption(tmp_path):
    from shared_wong_choi.sqlite_payload_archive import compact_payloads
    db = tmp_path / 'feed.db'
    c = sqlite3.connect(db)
    c.executescript("""CREATE TABLE prop_tracker(match_date TEXT,match_id INTEGER,result_status TEXT);
        CREATE TABLE match_results(match_id INTEGER,winner_player_id INTEGER);
        CREATE TABLE matches(id INTEGER,tour TEXT,fixture_status TEXT,source_provider TEXT,tournament_id INTEGER,market_event_id TEXT,player_a_id INTEGER,player_b_id INTEGER);
        CREATE TABLE tournaments(id INTEGER,name TEXT,source_provider TEXT,external_id TEXT);
        CREATE TABLE provider_entities(provider_name TEXT,entity_type TEXT,provider_entity_id TEXT,internal_entity_id INTEGER);
        CREATE TABLE player_match_history(match_date TEXT,tour TEXT,tournament_external_id TEXT,player_id INTEGER,opponent_id INTEGER,source_provider TEXT,history_status TEXT);
        CREATE TABLE raw_api_responses(id INTEGER,provider_name TEXT,entity_type TEXT,fetched_at TEXT,created_at TEXT,status_code INTEGER,response_json TEXT,endpoint TEXT);""")
    c.execute('INSERT INTO raw_api_responses VALUES(?,?,?,?,?,?,?,?)',
              (1, 'composite', 'match_history', '2026-12-18T10:00:00Z',
               '2026-12-18T10:00:00Z', 200, '[{"match_date":"2026-12-18"}]', '/history'))
    c.commit(); c.close()
    expected = m.inspect(db)
    with sqlite3.connect(db) as conn:
        compact_payloads(conn, 'raw_response', 'id=1')
    assert m.inspect(db) == expected
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE raw_api_responses SET response_json='{}' WHERE id=1")
    with pytest.raises(ValueError):
        m.inspect(db)
