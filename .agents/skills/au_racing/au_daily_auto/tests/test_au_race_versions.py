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


def _sealed_projection_fixture(tmp_path):
    from au_research_evidence import PROJECTION_NAME
    meeting = tmp_path / '2026-12-08 Test Venue Race 1-2'
    meeting.mkdir()
    captured = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    start = datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc)
    start_ts = int(start.timestamp())
    snap = meeting / '_prediction_snapshots' / 'v1'
    snap.mkdir(parents=True)

    logic = {'horses': {'1': {'horse_name': 'Alpha Runner', 'python_auto': {'rank': 1, 'ability_score': 82.34}}}}
    csv_text = 'race_number,horse_number,horse_name,rank,grade\n1,1,Alpha Runner,1,A\n'
    md_text = '# Analysis\n'
    logic_bytes = json.dumps(logic).encode('utf-8')
    csv_bytes = csv_text.encode('utf-8')
    md_bytes = md_text.encode('utf-8')
    times_bytes = json.dumps({'decision_at': captured.isoformat(), 'missing': [],
                              'races': {'1': start.isoformat()}}).encode('utf-8')
    source_bytes = b'source'
    source_name = '2026-12-08 Test Venue Race 1 Racecard.md'
    proj_bytes = json.dumps({
        'logic_files': [{
            'name': 'Race_1_Logic.json',
            'sha256': hashlib.sha256(logic_bytes).hexdigest(),
            'horses': {'1': {'form_score': {'derivation': 'auto', 'sources': [
                {'artifact': source_name, 'sha256': hashlib.sha256(source_bytes).hexdigest()}]}}},
        }],
        'market': {'status': 'missing_history', 'artifact': None, 'sha256': None, 'earliest_analysis': {}},
    }).encode('utf-8')

    artifacts = {
        'Race_1_Logic.json': logic_bytes,
        'Race_1_Auto_Scoring.csv': csv_bytes,
        'Race_1_Auto_Analysis.md': md_bytes,
        'Race_Start_Times.sealed.json': times_bytes,
        source_name: source_bytes,
        PROJECTION_NAME: proj_bytes,
    }
    for name, data in artifacts.items():
        (snap / name).write_bytes(data)
    for name in ('Race_1_Logic.json', 'Race_1_Auto_Scoring.csv', 'Race_1_Auto_Analysis.md'):
        (meeting / name).write_bytes(artifacts[name])
    (meeting / 'Race_Start_Times.json').write_text(json.dumps({'races': {'1': start_ts}}), encoding='utf-8')

    recs = [{'race': '1', 'rank': 1, 'selection_id': '1', 'selection': 'Alpha Runner',
             'grade': 'A', 'source': 'Race_1_Auto_Scoring.csv'}]
    manifest = {
        'domain': 'au',
        'event_id': meeting.name,
        'append_only': True,
        'created_at': captured.isoformat(),
        'files': [{'name': name, 'sha256': hashlib.sha256(data).hexdigest()}
                  for name, data in artifacts.items()],
        'recommendations': recs,
    }
    manifest_bytes = json.dumps(manifest).encode('utf-8')
    (snap / 'manifest.json').write_bytes(manifest_bytes)
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()

    entry = {
        'meeting': {'region': 'au', 'venue': 'Test Venue', 'date': '2026-12-08', 'analysts': ['auto']},
        'races_by_analyst': {'auto': [{
            'race_number': 1,
            'start_time': start_ts,
            'horses_count': 1,
            'horses': [{'horse_number': 1, 'horse_name': 'Alpha Runner', 'rank': 1, 'ability_score': 82.3}],
        }]},
    }
    return meeting, captured, start, manifest_sha, entry


def test_get_candidate_and_projection_checks(tmp_path, monkeypatch):
    import au_race_versions as mod
    meeting, captured, start, manifest_sha, entry = _sealed_projection_fixture(tmp_path)
    idx = RaceVersions(tmp_path / 'index.sqlite')
    assert idx.get_candidate(meeting.name, 1, 'v1') is None
    idx.write_candidate(meeting, 1, 'v1', 'v1', manifest_sha, captured, start_at=start)
    row = idx.get_candidate(meeting.name, 1, 'v1')
    assert row['manifest_sha'] == manifest_sha
    assert idx.get_candidate(meeting.name, 1, 'missing') is None

    item = {'race': 1, 'prediction_id': 'v1', 'manifest_sha256': manifest_sha, 'start_at': start.isoformat()}
    mod.check_candidate_race(idx, meeting, item, entry)

    bad_item = {**item, 'manifest_sha256': '0' * 64}
    with pytest.raises(ValueError, match='candidate receipt mismatch'):
        mod.check_candidate_race(idx, meeting, bad_item, entry)

    bad_start = {**item, 'start_at': (start + timedelta(minutes=5)).isoformat()}
    with pytest.raises(ValueError, match='candidate receipt start changed'):
        mod.check_candidate_race(idx, meeting, bad_start, entry)

    monkeypatch.setattr(mod, '_now_utc', lambda: captured)
    idx.publish(meeting.name, 1, 'v1', expected_id=None, start_at=start)
    mod.check_carried_race(idx, meeting, 1, entry)

    bad_entry = json.loads(json.dumps(entry))
    bad_entry['races_by_analyst']['auto'][0]['horses'][0]['ability_score'] = 90.0
    with pytest.raises(ValueError, match='ranking changed'):
        mod.check_carried_race(idx, meeting, 1, bad_entry)

    with pytest.raises(ValueError, match='prior published race missing'):
        mod.check_carried_race(idx, meeting, 2, entry)


def test_separate_evidence_and_publication_dirs(tmp_path, monkeypatch):
    import au_race_versions as mod
    meeting, captured, start, manifest_sha, entry = _sealed_projection_fixture(tmp_path)
    frozen = tmp_path / 'spool' / 'inputs' / '0001' / meeting.name
    frozen.mkdir(parents=True)
    for name in ('Race_1_Logic.json', 'Race_1_Auto_Scoring.csv',
                 'Race_1_Auto_Analysis.md', 'Race_Start_Times.json'):
        (frozen / name).write_bytes((meeting / name).read_bytes())
    assert not (frozen / '_prediction_snapshots').exists()

    idx = RaceVersions(tmp_path / 'index.sqlite')
    idx.write_candidate(meeting, 1, 'v1', 'v1', manifest_sha, captured, start_at=start)
    item = {'race': 1, 'prediction_id': 'v1', 'manifest_sha256': manifest_sha, 'start_at': start.isoformat()}

    with pytest.raises(FileNotFoundError):
        mod.check_candidate_race(idx, frozen, item, entry)
    mod.check_candidate_race(idx, frozen, item, entry, evidence_dir=meeting)

    other = tmp_path / '2026-12-08 Other Venue Race 1-2'
    with pytest.raises(ValueError, match='evidence meeting mismatch'):
        mod.check_candidate_race(idx, frozen, item, entry, evidence_dir=other)

    monkeypatch.setattr(mod, '_now_utc', lambda: captured)
    idx.publish(meeting.name, 1, 'v1', expected_id=None, start_at=start)
    with pytest.raises(FileNotFoundError):
        mod.check_carried_race(idx, frozen, 1, entry)
    mod.check_carried_race(idx, frozen, 1, entry, evidence_dir=meeting)
