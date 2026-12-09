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
            'events': [{'event_id': 1, 'status': status, 'start_utc': start}],
            'picks': [{'event_id': 1, 'prop_id': 10, 'arm': 'live'}]}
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
    manifest = tmp_path / 'Wong Choi Tennis Analysis/2026-12-09/Learning_Snapshots/run/manifest.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{}')
    assert list(observer.manifests(tmp_path)) == [('tennis', manifest, manifest.relative_to(tmp_path).as_posix())]


def test_observer_records_first_tennis_witness(tmp_path, monkeypatch):
    from datetime import timedelta
    monkeypatch.setattr(observer, 'WITNESS_ROOT', tmp_path / 'witness')
    for name in ('Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing',
                 'Wong Choi NBA Analysis', 'Wong Choi Tennis Analysis'):
        (tmp_path / name).mkdir(parents=True)
    manifest = tmp_path / 'Wong Choi Tennis Analysis/2026-12-09/Learning_Snapshots/run/manifest.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text('{}')
    now = datetime.now(timezone.utc)
    assert observer.observe(data_root=tmp_path, now=now) == 1
    assert observer.observe(data_root=tmp_path, now=now) == 0
    sha = hashlib.sha256(manifest.read_bytes()).hexdigest()
    assert observer.first_observation('tennis', sha, now + timedelta(hours=1), decision_at=now) == now
