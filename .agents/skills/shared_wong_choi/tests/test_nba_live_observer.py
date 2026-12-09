import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

import pytest
import learning_snapshot_observer as observer
from learning_chain import Chain


def setup_sources(tmp_path, monkeypatch):
    data, scheduler, control = (tmp_path / name for name in ('data', 'scheduler', 'control'))
    monkeypatch.setattr(observer, 'WITNESS_ROOT', control)
    for name in ('Wong Choi NBA Analysis', 'Wong Choi Tennis Analysis',
                 'Wong Choi Horse Race Analysis/AU_Racing', 'Wong Choi Horse Race Analysis/HK_Racing'):
        (data / name).mkdir(parents=True)
    scheduler.mkdir()
    return data, scheduler, control


def put(root, day='2026-12-08 NBA Analysis', stamp='one', payload=b'X'):
    path = root / day / '_prediction_snapshots' / stamp / 'manifest.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return path


def test_offline_nba_does_not_stop_other_domains(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    for domain in ('AU_Racing', 'HK_Racing'):
        put(data / 'Wong Choi Horse Race Analysis' / domain)
    scheduler.rmdir()
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 2
    assert len(observer.verified_observations()) == 2
    status = json.loads((control / 'learning/snapshot_observer_status.json').read_text())
    assert status['nba_live']['state'] == 'offline'
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    assert observer.first_observation('au', hashlib.sha256(b'X').hexdigest(), start)
    with pytest.raises(observer.WitnessOffline):
        observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), start)


def test_path_history_and_only_corresponding_archive_dedup(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    put(scheduler, stamp='a')
    b = put(scheduler, stamp='b')
    archive = data / 'Wong Choi NBA Analysis'
    paired = put(archive, stamp='a')
    put(archive, stamp='different')
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 3
    b.write_bytes(b'Y')
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 1
    rows = Chain(control, 'snapshot_observations').verify()
    assert [r['event'] for r in rows].count('alias') == 1
    assert rows[-1]['event'] == 'conflict' and '/b/' in rows[-1]['path']
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 0
    paired.write_bytes(b'Z')
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 1
    rows = Chain(control, 'snapshot_observations').verify()
    assert rows[-1]['event'] == 'conflict' and rows[-1]['path'].startswith('Wong Choi NBA Analysis/')


@pytest.mark.parametrize('component', ['root', 'ancestor', 'day', 'snapshots', 'stamp', 'manifest'])
def test_live_symlink_rejected(tmp_path, monkeypatch, component):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    manifest = put(scheduler)
    target = {'root': scheduler, 'ancestor': tmp_path / 'parent', 'day': manifest.parents[2],
              'snapshots': manifest.parents[1], 'stamp': manifest.parent, 'manifest': manifest}[component]
    if component == 'ancestor':
        target.mkdir()
        scheduler.rename(target / 'scheduler')
        scheduler = target / 'scheduler'
    moved = target.with_name(target.name + '_real')
    target.rename(moved)
    target.symlink_to(moved, target_is_directory=component != 'manifest')
    observer.observe(data_root=data, scheduler_root=scheduler)
    status = json.loads((control / 'learning/snapshot_observer_status.json').read_text())
    assert status['nba_live']['state'] == 'offline'
    assert observer.verified_observations() == []


def test_swapped_directory_rejected(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    manifest = put(scheduler)
    real_stat = observer.os.stat
    switched = False
    def swap(path, *args, **kwargs):
        nonlocal switched
        if path == 'manifest.json' and kwargs.get('dir_fd') is not None and not switched:
            switched = True
            folder = manifest.parent
            moved = folder.with_name('moved')
            folder.rename(moved)
            folder.symlink_to(moved, target_is_directory=True)
        return real_stat(path, *args, **kwargs)
    monkeypatch.setattr(observer.os, 'stat', swap)
    observer.observe(data_root=data, scheduler_root=scheduler)
    status = json.loads((control / 'learning/snapshot_observer_status.json').read_text())
    assert switched and status['nba_live']['state'] == 'offline'
    assert observer.verified_observations() == []


def test_missing_nba_archive_only_pauses_nba(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    put(data / 'Wong Choi Horse Race Analysis' / 'AU_Racing')
    put(scheduler)
    (data / 'Wong Choi NBA Analysis').rmdir()
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 1
    status = json.loads((control / 'learning/snapshot_observer_status.json').read_text())
    assert status['state'] == 'succeeded' and status['nba_live']['state'] == 'offline'
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    assert observer.first_observation('au', hashlib.sha256(b'X').hexdigest(), start)
    with pytest.raises(observer.WitnessOffline):
        observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), start)


def test_quarantined_live_sha_cannot_witness_via_unpaired_archive_name(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    live = put(scheduler, stamp='a', payload=b'X')
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 1
    live.write_bytes(b'Y')  # live path changes: both versions quarantined
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 1
    put(data / 'Wong Choi NBA Analysis', stamp='a-rerun', payload=b'X')  # archive copy under another name
    observer.observe(data_root=data, scheduler_root=scheduler)
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    assert observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), start) is None


def test_nba_status_offline_after_rows_read_is_offline(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    put(scheduler)
    observer.observe(data_root=data, scheduler_root=scheduler)
    status_path = control / 'learning/snapshot_observer_status.json'
    real = observer.verified_observations
    def flip(**kwargs):
        rows = real(**kwargs)
        s = json.loads(status_path.read_text()); s['nba_live'] = {'state': 'offline', 'reason': 'test'}
        status_path.write_text(json.dumps(s))
        return rows
    monkeypatch.setattr(observer, 'verified_observations', flip)
    with pytest.raises(observer.WitnessOffline):
        observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), datetime.now(timezone.utc) + timedelta(hours=1))


def test_unreadable_nba_archive_manifest_only_pauses_nba(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    put(data / 'Wong Choi Horse Race Analysis' / 'AU_Racing')
    put(data / 'Wong Choi NBA Analysis', payload=b'')  # empty manifest: bounded read rejects it
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 1
    status = json.loads((control / 'learning/snapshot_observer_status.json').read_text())
    assert status['state'] == 'succeeded' and status['nba_live']['state'] == 'offline'


def test_batch_rejects_new_sha_at_old_conflict_path(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    live = put(scheduler, stamp='a', payload=b'X')
    observer.observe(data_root=data, scheduler_root=scheduler)
    live.write_bytes(b'Y'); observer.observe(data_root=data, scheduler_root=scheduler)
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    with pytest.raises(observer.WitnessChanged):
        with observer.observation_batch():
            observer.first_observation('nba', hashlib.sha256(b'Z').hexdigest(), start)
            live.write_bytes(b'Z'); observer.observe(data_root=data, scheduler_root=scheduler)


def test_nba_status_from_newer_chain_version_is_offline(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    put(scheduler, stamp='a')
    observer.observe(data_root=data, scheduler_root=scheduler)
    old_rows = observer.verified_observations()
    put(scheduler, stamp='b', payload=b'B'); observer.observe(data_root=data, scheduler_root=scheduler)
    monkeypatch.setattr(observer, 'verified_observations', lambda **kwargs: old_rows)
    with pytest.raises(observer.WitnessOffline):
        observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), datetime.now(timezone.utc) + timedelta(hours=1))


def test_nba_archive_scan_permission_error_only_pauses_nba(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    put(data / 'Wong Choi Horse Race Analysis' / 'AU_Racing')
    real_walk = os.walk
    def walk(top, *args, **kwargs):
        if 'NBA' in str(top): raise PermissionError(top)
        return real_walk(top, *args, **kwargs)
    monkeypatch.setattr(observer.os, 'walk', walk)
    assert observer.observe(data_root=data, scheduler_root=scheduler) == 1
    status = json.loads((control / 'learning/snapshot_observer_status.json').read_text())
    assert status['state'] == 'succeeded' and status['nba_live']['state'] == 'offline'


def test_quarantined_sha_with_stale_status_is_offline_not_absent(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    live = put(scheduler, stamp='a', payload=b'X')
    observer.observe(data_root=data, scheduler_root=scheduler)
    live.write_bytes(b'Y'); observer.observe(data_root=data, scheduler_root=scheduler)
    old_rows = observer.verified_observations()
    put(scheduler, stamp='b', payload=b'B'); observer.observe(data_root=data, scheduler_root=scheduler)
    monkeypatch.setattr(observer, 'verified_observations', lambda **kwargs: old_rows)
    with pytest.raises(observer.WitnessOffline):
        observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), datetime.now(timezone.utc) + timedelta(hours=1))


def test_batch_rejects_nba_going_offline_without_new_rows(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    put(scheduler)
    observer.observe(data_root=data, scheduler_root=scheduler)
    status_path = control / 'learning/snapshot_observer_status.json'
    with pytest.raises(observer.WitnessChanged):
        with observer.observation_batch():
            observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), datetime.now(timezone.utc) + timedelta(hours=1))
            s = json.loads(status_path.read_text()); s['nba_live'] = {'state': 'offline', 'reason': 't'}
            status_path.write_text(json.dumps(s))


def test_batch_close_rejects_status_from_newer_chain(tmp_path, monkeypatch):
    data, scheduler, control = setup_sources(tmp_path, monkeypatch)
    live = put(scheduler, stamp='a')
    observer.observe(data_root=data, scheduler_root=scheduler)
    real = observer.verified_observations
    calls = []
    def stale_on_close(**kwargs):
        rows = real(**kwargs); calls.append(1)
        if len(calls) == 2:  # batch close: observer appends a conflict right after this read
            live.write_bytes(b'Y'); observer.observe(data_root=data, scheduler_root=scheduler)
        return rows
    monkeypatch.setattr(observer, 'verified_observations', stale_on_close)
    with pytest.raises(observer.WitnessChanged):
        with observer.observation_batch():
            observer.first_observation('nba', hashlib.sha256(b'X').hexdigest(), datetime.now(timezone.utc) + timedelta(hours=1))
