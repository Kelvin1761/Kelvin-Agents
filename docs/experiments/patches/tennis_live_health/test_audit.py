import importlib.util
import json
from pathlib import Path
import sqlite3

import pytest

spec = importlib.util.spec_from_file_location('tennis_live_health_audit', Path(__file__).with_name('audit.py'))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)


def test_log_classifies_source_without_echoing_sensitive_detail(tmp_path):
    p = tmp_path/'log'
    errors = [{'source':'tennisexplorer','error':'SourceLayoutChanged: redirected secret participant'},
              {'source':'other','error':'secret other'}]
    p.write_text('[2026-12-19T18:01:00+11:00] WARNING: review source_errors: ' + json.dumps(errors) + '\n'
                 '[2026-12-19T18:01:01+11:00] Review: graded=0 voided=0 pending_for_date=101\n'
                 '[2026-12-20T00:00:00+11:00] Lower-tier corpus: 500 matches, 0 new players\n'
                 '[2026-12-19T18:00:00] Lower-tier corpus: 99 matches, 0 new players\n')
    out = a.log_summary(p)
    assert out['days']['2026-12-19']['error_categories'] == {'tennisexplorer_redirect_layout_change':1, 'other_source_error':1}
    assert out['days']['2026-12-19']['review_summaries'][0]['pending'] == 101
    assert '2026-12-20' not in out['days'] and 'secret' not in json.dumps(out)


def test_log_size_limit_and_missing(tmp_path, monkeypatch):
    p = tmp_path/'log'; assert a.log_summary(p)['availability'] == 'missing_or_unsafe'
    p.write_text('abc'); monkeypatch.setattr(a, 'MAX_LOG', 1)
    with pytest.raises(ValueError, match='budget'):
        a.log_summary(p)


def test_fixed_date_sql_and_readonly(tmp_path):
    p = tmp_path/'db'; c=sqlite3.connect(p)
    c.executescript('''CREATE TABLE matches (id INTEGER,match_date TEXT,fixture_status TEXT,start_time_utc TEXT);
       CREATE TABLE prop_tracker (id INTEGER,match_id INTEGER,match_date TEXT,result_status TEXT);
       CREATE TABLE match_results (id INTEGER,match_id INTEGER,source_provider TEXT,winner_player_id INTEGER);
       CREATE TABLE player_match_history (match_date TEXT,source_provider TEXT,history_status TEXT);
       CREATE TABLE raw_api_responses (provider_name TEXT,fetched_at TEXT,status_code INTEGER);''')
    c.executemany('INSERT INTO matches VALUES (?,?,?,?)',[(1,'2026-12-18','ACTIVE','2026-12-18T10:00:00Z'),(2,'2026-12-20','ACTIVE','2026-12-20T10:00:00Z')])
    c.executemany('INSERT INTO prop_tracker VALUES (?,?,?,?)',[(1,1,'2026-12-18','PENDING'),(2,2,'2026-12-20','PENDING')])
    c.execute('INSERT INTO raw_api_responses VALUES (?,?,?)',('tennisexplorer','2026-12-18T07:00:00Z',200))
    c.commit();c.close(); before=p.read_bytes()
    out=a.inspect(p,tmp_path/'absent')
    assert out['fixtures_by_date_status'] == [('2026-12-18','ACTIVE',1)]
    assert out['pending_by_date_winner_result_presence'] == [('2026-12-18','no_winner_result',1,1)]
    assert out['pending_by_current_fixture_status_and_current_start_vs_alert'] == [('2026-12-18','ACTIVE','start_before_alert',1,1)]
    assert out['scheduler_log']['availability'] == 'missing_or_unsafe'
    assert p.read_bytes()==before
