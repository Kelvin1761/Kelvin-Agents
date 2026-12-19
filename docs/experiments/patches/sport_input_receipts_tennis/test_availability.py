import json
import sqlite3

import pytest
import availability


def fixture(path):
    db = sqlite3.connect(path)
    db.executescript('''CREATE TABLE matches(id INTEGER,match_date TEXT,start_time_utc TEXT,player_a_id INTEGER,player_b_id INTEGER);
    CREATE TABLE feature_snapshots(id INTEGER,match_id INTEGER,player_id INTEGER,feature_set_version TEXT,features_json TEXT,created_at TEXT);
    CREATE TABLE raw_api_responses(id INTEGER,provider_name TEXT,endpoint TEXT,fetched_at TEXT,created_at TEXT);''')
    db.executemany('INSERT INTO matches VALUES(?,?,?,?,?)', [
        (1,'2026-11-20','2026-11-20T12:00:00Z',1,2),
        (2,'2026-12-01','2026-12-01T12:00:00Z',99,100),
        (3,'2026-11-22','2026-11-22T12:00:00Z',101,102)])
    db.execute('INSERT INTO raw_api_responses VALUES(?,?,?,?,?)',(1,'provider','elo','2026-11-19T00:00:00Z','2026-11-19T00:00:00Z'))
    data = {'id': {'value': 1}, 'overall_elo': {'value': 1500, 'provenance': {'warnings': [], 'raw_response_id': 1, 'source_provider': 'provider', 'source_endpoint': 'elo', 'source_timestamp': '2026-11-19T00:00:00Z', 'calculated_at': '2026-11-19T01:00:00Z'}}}
    db.execute('INSERT INTO feature_snapshots VALUES(?,?,?,?,?,?)',(1,1,1,'stage3.v1',json.dumps(data),'2026-11-19T02:00:00Z'))
    db.execute('INSERT INTO feature_snapshots VALUES(?,?,?,?,?,?)',(2,1,2,'stage3.v1','{"sensitive":"late"}','2026-12-02T00:00:00Z'))
    db.commit()
    db.close()


def test_aggregate_and_cutoffs(tmp_path):
    path = tmp_path / 'synthetic.sqlite'
    fixture(path)
    out = availability.inspect(path, as_of='2026-11-21T00:00:00Z')
    assert out['counts'] == {'matches': 1, 'player_slots': 2, 'available': 1, 'unavailable': 1,
                             'no_prestart_snapshot': 1, 'one': 1}
    assert '1500' not in json.dumps(out) and 'sensitive' not in json.dumps(out)
    assert not out['pit_verified'] and not out['screen_authorized']
    with pytest.raises(ValueError):
        availability.inspect(path, as_of='2026-12-02T00:00:00Z')


def test_post_cutoff_and_asof_do_not_change_evidence(tmp_path):
    path = tmp_path / 'synthetic.sqlite'
    fixture(path)
    before = availability.inspect(path, as_of='2026-11-21T00:00:00Z')
    db = sqlite3.connect(path)
    db.execute("UPDATE matches SET player_a_id=999 WHERE id IN (2,3)")
    db.execute("UPDATE feature_snapshots SET features_json='changed' WHERE id=2")
    db.commit()
    db.close()
    assert before == availability.inspect(path, as_of='2026-11-21T00:00:00Z')


def test_failure_reasons_choose_furthest_stage_and_reconcile(tmp_path):
    path = tmp_path / 'synthetic.sqlite'
    fixture(path)
    db = sqlite3.connect(path)
    db.execute("DELETE FROM feature_snapshots")
    db.execute("INSERT INTO matches VALUES(4,'2026-11-20','2026-11-20T12:00:00Z',3,4)")
    def put(key, match, person, data, version='stage3.v1'):
        db.execute('INSERT INTO feature_snapshots VALUES(?,?,?,?,?,?)',
                   (key, match, person, version, json.dumps(data), '2026-11-19T02:00:00Z'))
    put(1, 1, 1, {'id': {'value': 1}}, 'wrong')
    put(2, 1, 1, {'id': {'value': 1}})
    put(3, 1, 1, {'id': {'value': 1}, 'overall_elo': {'value': 100}})
    put(4, 1, 2, {'id': {'value': 2}}, 'wrong')
    prov = {'warnings': [], 'raw_response_id': 1, 'source_provider': 'provider',
            'source_endpoint': 'elo', 'source_timestamp': '2026-11-19T00:00:00Z',
            'calculated_at': '2026-11-19T01:00:00Z'}
    put(5, 4, 3, {'id': {'value': 3}, 'overall_elo': {'value': 100, 'provenance': prov}})
    db.execute("UPDATE raw_api_responses SET provider_name='' WHERE id=1")
    put(6, 4, 4, {'id': {'value': 4}, 'overall_elo': {'value': 100, 'provenance': dict(prov, source_timestamp='2026-11-20T01:00:00Z')}})
    db.commit()
    db.close()
    counts = availability.inspect(path, as_of='2026-11-21T00:00:00Z')['counts']
    assert counts['unverified_provenance_missing'] == 1
    assert counts['unverified_wrong_version'] == 1
    assert counts['unverified_raw_metadata_invalid'] == 1
    assert counts['unverified_source_timeline'] == 1
    assert sum(counts.get('unverified_' + reason, 0) for reason in availability.REASONS) == counts['prestart_unverified'] == 4


def test_compaction_is_lossless_and_corruption_is_not_usable(tmp_path):
    path = tmp_path / 'dev.sqlite'
    fixture(path)
    at = '2026-11-21T00:00:00Z'
    before = availability.inspect(path, as_of=at)
    db = sqlite3.connect(path)
    availability.archive.compact_payloads(db, 'feature_snapshot', 'id=?', (1,))
    db.commit()
    after = availability.inspect(path, as_of=at)
    assert after['evidence_sha256'] == before['evidence_sha256']
    assert after['counts'].pop('verified_retained_snapshots') == 1
    assert after['counts'] == before['counts']
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        db.execute("UPDATE retained_payload_blobs SET gzip_data = X'0000'")
    db.execute("UPDATE feature_snapshots SET features_json='{}' WHERE id=1")
    db.commit()
    db.close()
    failed = availability.inspect(path, as_of=at)
    assert failed['counts']['unverified_invalid_receipt'] == 1
    assert not failed['counts'].get('available')


def test_empty_inline_without_receipt(tmp_path):
    path = tmp_path / 'dev.sqlite'
    fixture(path)
    with sqlite3.connect(path) as db:
        db.execute("UPDATE feature_snapshots SET features_json='' WHERE id=1")
    out = availability.inspect(path, as_of='2026-11-21T00:00:00Z')
    assert out['counts']['unverified_no_retained_body'] == 1
