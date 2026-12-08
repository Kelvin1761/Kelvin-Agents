from datetime import datetime, timedelta, timezone
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from au_race_versions import RaceVersions, resolve_snapshot


def test_local_versions_freeze_order_and_idempotence(tmp_path):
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
        versions.write_candidate(meeting, race, name, name, sha, at)
        return sha
    for race in (1, 2):
        add('old', base, race)
        add('new', base + timedelta(minutes=1), race)
    start = base + timedelta(minutes=10)
    versions.publish('meeting', 1, 'old', expected_id=None, start_at=start, now=base)
    versions.publish('meeting', 2, 'old', expected_id=None, start_at=start, now=base)
    versions.publish('meeting', 2, 'new', expected_id='old', start_at=start, now=base + timedelta(minutes=2))
    with pytest.raises(ValueError):
        versions.publish('meeting', 1, 'new', expected_id='old', start_at=start, now=start - timedelta(seconds=120))
    assert versions.get_published('meeting', 1)['prediction_id'] == 'old'
    assert versions.get_published('meeting', 2)['prediction_id'] == 'new'
    versions.publish('meeting', 1, 'old', expected_id=None, start_at=start, now=start)
    with pytest.raises(ValueError):
        versions.publish('meeting', 2, 'old', expected_id='new', start_at=start, now=base)
    with pytest.raises(ValueError):
        versions.publish('meeting', 2, 'new', expected_id='new', start_at=None, now=base)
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


def test_report_counts_rejections_and_read_only(tmp_path):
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
    with pytest.raises(ValueError, match='deadline'):
        index.publish(meeting.name, 1, 'v1', expected_id=None,
                      start_at=base + timedelta(minutes=10), now=base + timedelta(minutes=11))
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
