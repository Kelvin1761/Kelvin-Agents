from datetime import datetime, timedelta, timezone
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from au_race_versions import RaceVersions, resolve_snapshot


def test_local_versions_freeze_order_and_idempotence(tmp_path, monkeypatch):
    import au_race_versions as mod
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    base = datetime(2026, 12, 8, 0, 0, tzinfo=timezone.utc)
    versions = RaceVersions(tmp_path / 'index.sqlite')
    def add(name, at, race):
        snap = meeting / '_prediction_snapshots' / name
        snap.mkdir(parents=True, exist_ok=True)
        manifest = {'domain': 'au', 'event_id': meeting.name, 'created_at': at.isoformat(),
                    'files': [{'name': 'Race_1_Logic.json'}, {'name': 'Race_2_Logic.json'}]}
        raw = json.dumps(manifest).encode()
        (snap / 'manifest.json').write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        versions.write_candidate(meeting, race, name, name, sha, at, start_at=base + timedelta(minutes=10))
        return sha
    for race in (1, 2):
        add('old', base, race)
        add('new', base + timedelta(minutes=1), race)
    start = base + timedelta(minutes=10)
    monkeypatch.setattr(mod, '_now_utc', lambda: base)
    versions.publish('meeting', 1, 'old', expected_id=None, start_at=start)
    versions.publish('meeting', 2, 'old', expected_id=None, start_at=start)
    versions.publish('meeting', 2, 'new', expected_id='old', start_at=start)
    monkeypatch.setattr(mod, '_now_utc', lambda: start - timedelta(seconds=120))
    with pytest.raises(ValueError):
        versions.publish('meeting', 1, 'new', expected_id='old', start_at=start)
    assert versions.get_published('meeting', 1)['prediction_id'] == 'old'
    assert versions.get_published('meeting', 2)['prediction_id'] == 'new'
    versions.publish('meeting', 1, 'old', expected_id=None, start_at=start)
    with pytest.raises(ValueError):
        versions.publish('meeting', 2, 'old', expected_id='new', start_at=start)
    with pytest.raises(ValueError):
        versions.publish('meeting', 2, 'new', expected_id='new', start_at=None)
    sha = add('new', base + timedelta(minutes=1), 2)
    assert resolve_snapshot(meeting, 'new', sha).is_dir()
    with pytest.raises(ValueError):
        resolve_snapshot(meeting, 'new', '0' * 64)


def test_archive_resolver_is_used(tmp_path, monkeypatch):
    import wongchoi_paths
    archive = tmp_path / 'disk'
    meeting = tmp_path / 'Archive' / 'meeting'
    meeting.mkdir(parents=True)
    snap = archive / 'au' / 'meeting' / 'v1'
    snap.mkdir(parents=True)
    raw = b'{}'
    (snap / 'manifest.json').write_bytes(raw)
    (meeting / '_prediction_snapshots.offloaded.json').write_text(
        json.dumps({'archive_relpath': 'au/meeting'}))
    monkeypatch.setattr(wongchoi_paths, 'SNAPSHOT_ARCHIVE_ROOT', archive)
    assert resolve_snapshot(meeting, 'v1', hashlib.sha256(raw).hexdigest()) == snap
    (snap / 'manifest.json').write_bytes(b'changed')
    with pytest.raises(ValueError):
        resolve_snapshot(meeting, 'v1', hashlib.sha256(raw).hexdigest())


def test_report_counts_rejections_and_read_only(tmp_path, monkeypatch):
    import au_race_versions as mod
    from au_race_versions import report
    meeting = tmp_path / '2026-12-08 Test'
    snap = meeting / '_prediction_snapshots' / 'v1'
    snap.mkdir(parents=True)
    base = datetime(2026, 12, 8, tzinfo=timezone.utc)
    raw = json.dumps({'domain': 'au', 'event_id': meeting.name,
                      'created_at': base.isoformat(),
                      'files': [{'name': 'Race_1_Logic.json'}]}).encode()
    (snap / 'manifest.json').write_bytes(raw)
    path = tmp_path / 'index.sqlite'
    index = RaceVersions(path)
    args = (meeting, 1, 'v1', 'v1', hashlib.sha256(raw).hexdigest(), base)
    index.write_candidate(*args, start_at=base + timedelta(minutes=10))
    index.write_candidate(*args, start_at=base + timedelta(minutes=10))
    monkeypatch.setattr(mod, '_now_utc', lambda: base + timedelta(minutes=11))
    with pytest.raises(ValueError, match='deadline'):
        index.publish(meeting.name, 1, 'v1', expected_id=None,
                      start_at=base + timedelta(minutes=10))
    assert report(path, '2026-12-08') == [{'meeting': meeting.name, 'race': 1,
        'candidates': 1, 'published': None, 'rejected_after_start': 1, 'rejected_deadline': 1}]
    with pytest.raises(Exception):
        report(tmp_path / 'absent.sqlite', '2026-12-08')
    assert not (tmp_path / 'absent.sqlite').exists()


def test_locked_index_fails_immediately(tmp_path):
    import sqlite3
    path = tmp_path / 'locked.sqlite'
    RaceVersions(path)
    with sqlite3.connect(path) as db:
        db.execute('BEGIN EXCLUSIVE')
        with pytest.raises(sqlite3.OperationalError):
            RaceVersions(path, timeout=0)


def test_start_must_match_candidate_and_clock_sampled_inside_transaction(tmp_path, monkeypatch):
    import au_race_versions as mod
    base = datetime(2026, 12, 8, tzinfo=timezone.utc)
    meeting = tmp_path / 'meeting'
    snap = meeting / '_prediction_snapshots' / 'v1'
    snap.mkdir(parents=True)
    raw = json.dumps({'domain': 'au', 'event_id': meeting.name, 'created_at': base.isoformat(),
                      'files': [{'name': 'Race_1_Logic.json'}]}).encode()
    (snap / 'manifest.json').write_bytes(raw)
    idx = RaceVersions(tmp_path / 'index.sqlite')
    start = base + timedelta(minutes=10)
    idx.write_candidate(meeting, 1, 'v1', 'v1', hashlib.sha256(raw).hexdigest(), base, start_at=start)
    with pytest.raises(ValueError, match='inconsistent'):
        idx.publish('meeting', 1, 'v1', expected_id=None, start_at=start + timedelta(hours=1))
    monkeypatch.setattr(mod, '_now_utc', lambda: start - timedelta(seconds=120))
    with pytest.raises(ValueError, match='deadline'):
        idx.publish('meeting', 1, 'v1', expected_id=None, start_at=start)
    assert idx.get_published('meeting', 1) is None


def test_queued_candidate_rejects_changed_baseline_and_missing_start(tmp_path, monkeypatch):
    import au_race_versions as mod
    base = datetime(2026, 12, 8, tzinfo=timezone.utc)
    monkeypatch.setattr(mod, '_now_utc', lambda: base)
    meeting = tmp_path / 'meeting'
    idx = RaceVersions(tmp_path / 'index.sqlite')
    for i in range(3):
        name = f'v{i}'
        snap = meeting / '_prediction_snapshots' / name
        snap.mkdir(parents=True)
        at = base + timedelta(seconds=i)
        raw = json.dumps({'domain': 'au', 'event_id': meeting.name, 'created_at': at.isoformat(),
                          'files': [{'name': 'Race_1_Logic.json'}]}).encode()
        (snap / 'manifest.json').write_bytes(raw)
        idx.write_candidate(meeting, 1, name, name, hashlib.sha256(raw).hexdigest(), at,
                            start_at=base + timedelta(hours=1) if i != 2 else None)
    idx.publish('meeting', 1, 'v0', expected_id=None, start_at=base + timedelta(hours=1))
    with pytest.raises(ValueError, match='stale'):
        idx.publish('meeting', 1, 'v1', expected_id=None, start_at=base + timedelta(hours=1))
    with pytest.raises(ValueError, match='missing or inconsistent'):
        idx.publish('meeting', 1, 'v2', expected_id='v0', start_at=base + timedelta(hours=1))
    assert idx.get_published('meeting', 1)['prediction_id'] == 'v0'
