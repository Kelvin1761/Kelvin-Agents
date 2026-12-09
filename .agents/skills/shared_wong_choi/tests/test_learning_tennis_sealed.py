import hashlib
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import learning_sealed_extract as extract
import learning_snapshot_observer as observer


def snapshot(start='2026-12-09T15:00:00Z', decision='2026-12-09T12:00:00Z', status='ok', comparison=False):
    key = {'match_id': 1, 'prop_id': 10}
    data = {'match_date': '2026-12-09', 'decided_at': decision,
            'events': [{'event_id': 1, 'status': status, 'start_utc': start, 'observed_at': '2026-12-09T11:00:00Z'}],
            'picks': [{'event_id': 1, 'prop_id': 10, 'arm': 'live', 'priced_at': '2026-12-09T11:59:59Z'}]}
    raw = json.dumps(data).encode()
    manifest = {'domain': 'tennis', 'event_id': data['match_date'], 'created_at': decision,
                'append_only': True, 'files': [{'name': 'learning_seal.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}
    return {'entity_key': key, 'manifest_bytes': json.dumps(manifest).encode(),
            'sources': {'learning_seal.json': raw}, 'comparison_only': comparison}


def run(items):
    return extract.extract_tennis_samples('featured:精選', items, registered_at='2026-12-09T10:00:00Z')


def test_normal_and_late_witness(monkeypatch):
    def witness(domain, sha, start, **kwargs):
        at = datetime(2026, 12, 9, 13, tzinfo=timezone.utc)
        return at if at < start else None
    monkeypatch.setattr(observer, 'first_observation', witness)
    assert len(run([snapshot()])['samples']) == 1
    result = run([snapshot(start='2026-12-09T12:30:00Z')])
    assert not result['samples'] and result['excluded']['no_witness'] == 1


def test_earlier_reschedule_excludes_old_version(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    result = run([snapshot(), snapshot(start='2026-12-09T12:30:00Z', comparison=True)])
    assert not result['samples'] and result['excluded']['order'] == 1


@pytest.mark.parametrize('status', ['conflict', 'missing'])
def test_unavailable_status_never_admitted_and_time_affects_cutoff(monkeypatch, status):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    result = run([snapshot(), snapshot(start='2026-12-09T12:30:00Z', status=status)])
    assert not result['samples']
    assert result['excluded']['order'] == 1 and result['excluded']['unavailable'] == 1
    assert not run([snapshot(start=None, status=status)])['samples']


def test_observer_discovers_tennis_manifest(tmp_path):
    for name in ('Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing',
                 'Wong Choi NBA Analysis', 'Wong Choi Tennis Analysis'):
        (tmp_path / name).mkdir(parents=True)
    manifest = tmp_path / 'Wong Choi Tennis Analysis/2026-12-09/Learning_Snapshots/run/version/manifest.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{}')
    assert list(observer.manifests(tmp_path)) == [('tennis', manifest, manifest.relative_to(tmp_path).as_posix())]


def test_observer_records_first_tennis_witness(tmp_path, monkeypatch):
    from datetime import timedelta
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path / 'witness')
    for name in ('Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing',
                 'Wong Choi NBA Analysis', 'Wong Choi Tennis Analysis'):
        (tmp_path / name).mkdir(parents=True)
    manifest = tmp_path / 'Wong Choi Tennis Analysis/2026-12-09/Learning_Snapshots/run/version/manifest.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{}')
    now = datetime.now(timezone.utc)
    assert observer.observe(data_root=tmp_path, now=now) == 1
    assert observer.observe(data_root=tmp_path, now=now) == 0
    sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert observer.first_observation('tennis', sha, now + timedelta(hours=1), decision_at=now) == now


def test_zero_pick_correction_and_conflict_candidates_set_cutoff(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    correction = snapshot(comparison=True, status='conflict', start=None)
    data = json.loads(correction['sources']['learning_seal.json'])
    data['picks'] = []
    data['events'][0]['candidate_starts'] = ['2026-12-09T12:30:00Z', '2026-12-09T15:00:00Z']
    raw = json.dumps(data).encode()
    manifest = json.loads(correction['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    correction.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    assert run([snapshot(), correction])['excluded']['order'] == 1


def test_future_or_missing_price_excluded(monkeypatch):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    for price in ('2026-12-09T12:00:01Z', None):
        item = snapshot()
        data = json.loads(item['sources']['learning_seal.json'])
        data['picks'][0]['priced_at'] = price
        raw = json.dumps(data).encode()
        manifest = json.loads(item['manifest_bytes'])
        manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
        item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
        assert not run([item])['samples']


@pytest.mark.parametrize('price', ['2026-12-09T12:00:00.050Z', '2026-12-09T12:00:00.500Z'])
def test_price_same_second_as_decision_is_excluded(monkeypatch, price):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    item = snapshot(decision='2026-12-09T12:00:00.100Z')
    data = json.loads(item['sources']['learning_seal.json'])
    data['picks'][0]['priced_at'] = price
    raw = json.dumps(data).encode()
    manifest = json.loads(item['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    assert not run([item])['samples']

@pytest.mark.parametrize('observed', ['2026-12-09T12:00:00.000Z', '2026-12-09T12:00:00.500Z', None])
def test_legacy_same_second_or_missing_fixture_time_is_excluded(monkeypatch, observed):
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    item = snapshot(decision='2026-12-09T12:00:00.100Z')
    data = json.loads(item['sources']['learning_seal.json'])
    data['events'][0]['observed_at'] = observed
    raw = json.dumps(data).encode()
    manifest = json.loads(item['manifest_bytes'])
    manifest['files'][0]['sha256'] = hashlib.sha256(raw).hexdigest()
    item.update(manifest_bytes=json.dumps(manifest).encode(), sources={'learning_seal.json': raw})
    assert not run([item])['samples']


def test_unsealed_past_start_excluded_and_db_unavailable_marked(tmp_path, monkeypatch):
    import sqlite3
    monkeypatch.setattr(observer, 'first_observation', lambda *a, **kw: datetime(2026, 12, 9, 13, tzinfo=timezone.utc))
    db = tmp_path / 'tennis.db'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE fixture_observations (match_id, fixture_json, observed_at)')
        conn.execute('INSERT INTO fixture_observations VALUES (?, ?, ?)', (1, json.dumps({'start_time_utc': '2026-12-09T12:30:00Z'}), '2026-12-09T12:05:00Z'))
    kwargs = {'registered_at': '2026-12-09T10:00:00Z'}
    result = extract.extract_tennis_samples('featured:精選', [snapshot()], tennis_db=db, **kwargs)
    assert result['excluded']['unverifiable'] == 1 and not result['samples']
    result = extract.extract_tennis_samples('featured:精選', [snapshot()], tennis_db=tmp_path / 'absent', **kwargs)
    assert result['samples'][0]['fixture_db_check'] == 'db_unavailable'
