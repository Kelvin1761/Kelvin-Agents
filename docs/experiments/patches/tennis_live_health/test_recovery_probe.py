import importlib.util
from pathlib import Path
import sqlite3

spec = importlib.util.spec_from_file_location('tennis_recovery', Path(__file__).with_name('recovery_probe.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def event(**changes):
    row = {'a': 1, 'b': 2, 'tournament_id': 7, 'tour': 'WTA', 'round': 'R32',
           'event_id': 'shared-event', 'start': '2026-12-18T11:00:00Z'}
    row.update(changes); return row


def test_identity_requires_more_than_names_dates_or_pair():
    assert m.exact_identity(event(), event(a=2,b=1,start='2026-12-18T22:00:00+11:00'))
    assert not m.exact_identity(event(), event(event_id='different'))
    assert not m.exact_identity(event(), event(round='UNKNOWN'))
    assert not m.exact_identity(event(), event(tour='UNKNOWN'))
    assert not m.exact_identity(event(), event(start='2026-12-18 11:00:00'))
    assert not m.exact_identity(event(), event(a=1,b=1))


def test_current_metadata_census_unambiguous_is_not_settlement_permission(tmp_path):
    db=tmp_path/'test.db'; c=sqlite3.connect(db)
    c.executescript('''CREATE TABLE prop_tracker(match_date TEXT,match_id INTEGER,result_status TEXT);
    CREATE TABLE matches(id INTEGER,match_date TEXT,player_a_id INTEGER,player_b_id INTEGER,tournament_id INTEGER,tour TEXT,round TEXT,start_time_utc TEXT,market_event_id TEXT,source_provider TEXT);
    CREATE TABLE match_results(match_id INTEGER,winner_player_id INTEGER,source_provider TEXT);
    CREATE TABLE raw_api_responses(provider_name TEXT,entity_type TEXT,fetched_at TEXT,status_code INTEGER);''')
    c.executemany('INSERT INTO matches VALUES (?,?,?,?,?,?,?,?,?,?)', [
        (1,'2026-12-18',1,2,7,'WTA','R32','2026-12-18T11:00:00Z','event','x'),
        (2,'2026-12-18',2,1,7,'WTA','R32','2026-12-18T11:00:00Z','event','y'),
        (3,'2026-12-20',3,4,8,'ATP','R32','2026-12-20T11:00:00Z','e2','z')])
    c.executemany('INSERT INTO prop_tracker VALUES (?,?,?)',[('2026-12-18',1,'PENDING'),('2026-12-20',3,'PENDING')])
    c.execute('INSERT INTO match_results VALUES (?,?,?)',(2,1,'other'))
    c.execute('INSERT INTO raw_api_responses VALUES (?,?,?,?)',('composite','match_history','2026-12-18T07:00:00Z',200))
    c.commit();c.close(); before=db.read_bytes()
    out=m.inspect(db)
    assert out['no_winner_pending_by_day'][0]['matches']==1
    assert out['exact_structural_candidates']==[{'day':'2026-12-18','category':'structurally_unambiguous_candidate','matches':1}]
    assert not out['exact_link_verified'] and not out['settlement_authorized']
    assert db.read_bytes()==before


def test_ambiguous_competing_winners_never_called_unambiguous(tmp_path):
    db=tmp_path/'test.db'; c=sqlite3.connect(db)
    c.executescript('''CREATE TABLE prop_tracker(match_date TEXT,match_id INTEGER,result_status TEXT);
    CREATE TABLE matches(id INTEGER,match_date TEXT,player_a_id INTEGER,player_b_id INTEGER,tournament_id INTEGER,tour TEXT,round TEXT,start_time_utc TEXT,market_event_id TEXT,source_provider TEXT);
    CREATE TABLE match_results(match_id INTEGER,winner_player_id INTEGER,source_provider TEXT);
    CREATE TABLE raw_api_responses(provider_name TEXT,entity_type TEXT,fetched_at TEXT,status_code INTEGER);''')
    c.executemany('INSERT INTO matches VALUES (?,?,?,?,?,?,?,?,?,?)',[(1,'2026-12-18',1,2,7,'WTA','R32','2026-12-18T11:00:00Z','event','x'),(2,'2026-12-18',1,2,7,'WTA','R32','2026-12-18T11:00:00Z','event','y')])
    c.execute('INSERT INTO prop_tracker VALUES (?,?,?)',('2026-12-18',1,'PENDING'))
    c.executemany('INSERT INTO match_results VALUES (?,?,?)',[(2,1,'a'),(2,2,'b')]);c.commit();c.close()
    out=m.inspect(db)
    assert out['exact_structural_candidates'][0]['category']=='ambiguous_candidate'
    assert not out['settlement_authorized']
