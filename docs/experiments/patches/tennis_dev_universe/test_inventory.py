import importlib.util
from pathlib import Path
import sqlite3

import pytest

spec = importlib.util.spec_from_file_location('universe_inventory', Path(__file__).with_name('inventory.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def match(**kw):
    row = {'id': 1, 'tour':'WTA', 'match_date':'2026-11-01', 'created_at':'2026-10-01T00:00:00Z',
           'updated_at':'2026-10-01T00:00:00Z', 'start_time_utc':'2026-11-01T12:00:00Z',
           'fixture_status':'ACTIVE','supersedes_match_id':None,'source_provider':'x',
           'provider_match_id':'provider-event', 'market_event_id':'market-event'}
    row.update(kw); return row


def observation(**kw):
    row = {'match_id':1, 'observed_at':'2026-11-01T10:00:00Z', 'raw_response_id':9,
           'raw_fetched_at':'2026-11-01T09:00:00Z', 'raw_created_at':'2026-11-01T09:01:00Z'}
    row.update(kw); return row


def test_current_metadata_and_prestart_are_not_pit_attestation():
    result = m.analyze([match(updated_at='2026-12-02T00:00:00Z')], [observation()])
    assert result['counts']['current_updated_at_at_or_after_cutoff'] == 1
    assert result['counts']['observation_before_current_start'] == 1
    assert result['counts']['prestart_current_metadata_updated_after_cutoff'] == 1
    assert result['counts']['observation_raw_metadata_before_current_start'] == 1


def test_naive_and_cutoff_or_late_raw_not_counted():
    result = m.analyze([match()], [observation(observed_at='2026-11-01 10:00:00')])
    assert result['counts']['observation_invalid_or_unzoned'] == 1
    assert result['counts']['no_valid_pre_cutoff_observation'] == 1
    result = m.analyze([match()], [observation(raw_created_at='2026-11-01T11:00:00Z')])
    assert result['counts']['observation_before_current_start'] == 1
    assert result['counts']['raw_metadata_not_available_at_observation_or_start'] == 1
    assert result['counts'].get('observation_raw_metadata_before_current_start', 0) == 0
    assert m.aware('2026-11-01 10:00:00') is None


def test_duplicate_ids_and_duplicate_event_candidates():
    with pytest.raises(ValueError, match='duplicate database'):
        m.analyze([match(),match()],[])
    result = m.analyze([match(),match(id=2)],[])
    assert result['counts']['current_duplicate_market_event_groups'] == 1
    assert result['counts']['current_duplicate_provider_match_rows'] == 2


def test_sql_fences_and_readonly(tmp_path):
    path = tmp_path/'tennis.db'; c = sqlite3.connect(path)
    c.executescript('''CREATE TABLE matches(id INTEGER,tour TEXT,match_date TEXT,created_at TEXT,updated_at TEXT,start_time_utc TEXT,fixture_status TEXT,supersedes_match_id INTEGER,source_provider TEXT,provider_match_id TEXT,market_event_id TEXT);
       CREATE TABLE fixture_observations(id INTEGER,match_id INTEGER,observed_at TEXT,raw_response_id INTEGER);
       CREATE TABLE raw_api_responses(id INTEGER,fetched_at TEXT,created_at TEXT);''')
    for row in [match(), match(id=2, match_date='2026-12-01'), match(id=3,created_at='2026-12-01T00:00:00Z'),
                match(id=4,created_at='2026-11-01 00:00:00')]:
        c.execute('INSERT INTO matches VALUES (?,?,?,?,?,?,?,?,?,?,?)',tuple(row.values()))
    c.execute('INSERT INTO fixture_observations VALUES (1,1,?,9)',('2026-11-01T10:00:00Z',))
    c.execute('INSERT INTO raw_api_responses VALUES (9,?,?)',('2026-11-01T09:00:00Z','2026-12-01T00:00:00Z'))
    c.commit(); c.close(); before = path.read_bytes()
    result=m.inventory(path)
    assert result['match_rows_sql'] == 2
    assert result['counts']['invalid_or_unzoned_dev_metadata'] == 1
    assert result['counts']['raw_metadata_missing_unzoned_or_after_cutoff'] == 1
    assert not result['pit_verified'] and not result['screen_authorized']
    assert path.read_bytes() == before
