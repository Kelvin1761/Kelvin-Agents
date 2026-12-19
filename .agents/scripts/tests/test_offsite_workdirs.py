import os
import sys
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import offsite_backup as ob

GIB = 1024 ** 3
Usage = namedtuple('Usage', 'total used free')


def test_large_work_requires_external_mount_and_space(tmp_path, monkeypatch):
    local, volume = tmp_path / 'local', tmp_path / 'volume'
    local.mkdir(); volume.mkdir()
    scratch = volume / 'archive' / 'scratch'
    monkeypatch.setattr(ob.tempfile, 'gettempdir', lambda: str(local))
    monkeypatch.setattr(ob, 'EXTERNAL_VOLUME', volume)
    monkeypatch.setattr(ob, 'SCRATCH', scratch)
    monkeypatch.setattr(ob, 'LOCAL_DEVICE_ANCHOR', SimpleNamespace(stat=lambda: SimpleNamespace(st_dev=volume.stat().st_dev + 1)))
    monkeypatch.setattr(ob.os.path, 'ismount', lambda p: True)
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda p: Usage(0, 0, 100 * GIB))
    assert ob._workroot(GIB) == local
    assert ob._workroot(GIB + 1) == scratch
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda p: Usage(0, 0, 1) if Path(p) == scratch else Usage(0, 0, 100 * GIB))
    with pytest.raises(ob.BackupError, match='空間不足'):
        ob._workroot(GIB + 1)
    monkeypatch.setattr(ob.os.path, 'ismount', lambda p: False)
    with pytest.raises(ob.BackupError, match='未掛載'):
        ob._workroot(GIB + 1)
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda p: Usage(0, 0, 10 * GIB))
    with pytest.raises(ob.BackupError, match='未掛載'):
        ob._workroot(1)
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda p: Usage(0, 0, 9 * GIB))
    with pytest.raises(ob.BackupError, match='未掛載'):
        ob._workroot(0)
    assert ob._workroot() == local  # legacy drill/restore call


def test_reject_external_symlink_and_same_device(tmp_path, monkeypatch):
    volume = tmp_path / 'volume'
    volume.mkdir()
    (volume / 'link').symlink_to(tmp_path, target_is_directory=True)
    monkeypatch.setattr(ob, 'EXTERNAL_VOLUME', volume)
    monkeypatch.setattr(ob, 'SCRATCH', volume / 'link' / 'scratch')
    monkeypatch.setattr(ob.tempfile, 'gettempdir', lambda: str(tmp_path))
    monkeypatch.setattr(ob.os.path, 'ismount', lambda p: True)
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda p: Usage(0, 0, 100 * GIB))
    monkeypatch.setattr(ob, 'LOCAL_DEVICE_ANCHOR', tmp_path)
    with pytest.raises(ob.BackupError, match='同一裝置'):
        ob._workroot(GIB + 1)
    monkeypatch.setattr(ob, 'LOCAL_DEVICE_ANCHOR', SimpleNamespace(stat=lambda: SimpleNamespace(st_dev=volume.stat().st_dev + 1)))
    with pytest.raises(ob.BackupError, match='symlink'):
        ob._workroot(GIB + 1)


def test_system_local_trust_and_budget(tmp_path, monkeypatch):
    source, local = tmp_path / 'source', tmp_path / 'private'
    source.mkdir(); local.mkdir()
    (source / 'secret').write_text('synthetic')
    monkeypatch.setattr(ob, 'LOCAL_PRIVATE_TMP', local)
    monkeypatch.setattr(ob, 'LOCAL_DEVICE_ANCHOR', tmp_path)
    monkeypatch.setattr(ob, 'HOME', tmp_path)
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda p: Usage(0, 0, 11 * GIB))
    root, budget = ob._system_workroot()
    assert root == local and budget == GIB - 1
    work = local / 'work'
    work.mkdir(mode=0o700)
    with pytest.raises(ob.BackupError, match='上限'):
        ob.stage_system(work, [('home', source, ['secret'])], max_bytes=3)
    monkeypatch.setattr(ob, 'HOME', SimpleNamespace(stat=lambda: SimpleNamespace(st_dev=local.stat().st_dev + 1)))
    with pytest.raises(ob.BackupError, match='可信'):
        ob._system_workroot()


def test_external_disconnect_is_not_accepted(tmp_path, monkeypatch):
    volume = tmp_path / 'volume'
    volume.mkdir()
    work = volume / 'work'
    work.mkdir()
    monkeypatch.setattr(ob, 'EXTERNAL_VOLUME', volume)
    monkeypatch.setattr(ob.os.path, 'ismount', lambda p: True)
    device = volume.stat().st_dev
    ob._check_external_work(work, device)
    monkeypatch.setattr(ob.os.path, 'ismount', lambda p: False)
    with pytest.raises(ob.BackupError, match='卸載'):
        ob._check_external_work(work, device)


@pytest.mark.parametrize('fail', [False, True])
def test_run_stages_system_separately_and_always_cleans(tmp_path, monkeypatch, fail):
    source, system_source, bulk, local = (tmp_path / n for n in ('source', 'system_source', 'bulk', 'local'))
    for p in (source, system_source, bulk, local): p.mkdir()
    (source / 'data').write_text('synthetic')
    (system_source / 'secret').write_text('synthetic')
    monkeypatch.setattr(ob, 'SOURCES', [('data', source)])
    monkeypatch.setattr(ob, 'SYSTEM_ITEMS', [('home', system_source, ['secret'])])
    monkeypatch.setattr(ob, '_workroot', lambda estimate=0: bulk)
    monkeypatch.setattr(ob, '_system_workroot', lambda: (local, 10000))
    monkeypatch.setattr(ob.shutil, 'disk_usage', lambda p: Usage(0, 0, 100 * GIB))
    monkeypatch.setattr(ob, 'TENNIS_DB_POINTER', tmp_path / 'no-db-pointer')
    monkeypatch.setattr(ob, '_tennis_snapshot', lambda work: None)
    monkeypatch.setattr(ob, '_key_fingerprint', lambda path: 'synthetic')
    monkeypatch.setattr(ob, 'read_state', lambda: {})
    seen = []
    original = ob.stage_system
    def stage(work, **kwargs):
        seen.append((work, os.stat(work).st_mode & 0o777))
        result = original(work, **kwargs)
        if fail: raise ob.BackupError('synthetic failure')
        return result
    monkeypatch.setattr(ob, 'stage_system', stage)
    if fail:
        with pytest.raises(ob.BackupError):
            ob._run_locked(True, {'backend': 'synthetic', 'key_file': 'synthetic'}, object(), None)
    else:
        result = ob._run_locked(True, {'backend': 'synthetic', 'key_file': 'synthetic'}, object(), None)
        assert result['files'] == 3
    assert len(seen) == 1 and seen[0][0].parent == local and seen[0][1] == 0o700
    assert not seen[0][0].exists() and list(bulk.iterdir()) == []


@pytest.mark.parametrize('existing', [False, True])
def test_empty_production_system_stage_never_publishes(tmp_path, monkeypatch, existing):
    monkeypatch.setattr(ob, 'SOURCES', [])
    monkeypatch.setattr(ob, '_key_fingerprint', lambda path: 'synthetic')
    monkeypatch.setattr(ob, '_workroot', lambda estimate: tmp_path)
    monkeypatch.setattr(ob, '_system_workroot', lambda: (tmp_path, 1024))
    monkeypatch.setattr(ob, '_tennis_snapshot', lambda work: None)
    monkeypatch.setattr(ob, 'TENNIS_DB_POINTER', tmp_path / 'pointer')
    monkeypatch.setattr(ob, 'stage_system', lambda *a, **kw: None)
    identity = ob.json.dumps(['local', 'synthetic'], separators=(',', ':'))
    state = {'profiles': {identity: {'generations': ['initial']}}} if existing else {}
    monkeypatch.setattr(ob, 'read_state', lambda: state)
    monkeypatch.setattr(ob, 'write_state', lambda *a: pytest.fail('unexpected publication'))
    with pytest.raises(ob.BackupError, match='未能收集系統設定'):
        ob._run_locked(False, {'backend': 'local', 'key_file': 'synthetic'}, object(), None)
    assert list(tmp_path.iterdir()) == []
