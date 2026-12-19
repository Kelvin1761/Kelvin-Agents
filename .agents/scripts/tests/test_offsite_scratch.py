"""No image commands or actual volumes. Deployment-sized work is simulated."""
from contextlib import contextmanager
import os
from pathlib import Path
import plistlib
from types import SimpleNamespace
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import offsite_backup as backup
import offsite_scratch as private


@pytest.fixture
def simulated(tmp_path, monkeypatch):
    calls = []
    actual = private._identity
    connected = set()
    state = {'encrypted': True}
    monkeypatch.setattr(private.shutil, 'disk_usage', lambda p: SimpleNamespace(free=2**36))
    monkeypatch.setattr(private.os.path, 'ismount', lambda p: p in connected)

    def identity(p):
        device, inode = actual(p)
        if any(top == p or top in p.parents for top in connected):
            device += 3
        return device, inode

    def invoke(*args, secret=None):
        calls.append((args, secret))
        if 'create' in args:
            args[-1].write_bytes(b'simulated')
        elif 'isencrypted' in args:
            return plistlib.dumps({'encrypted': state['encrypted']})
        elif 'attach' in args:
            mount = args[args.index('--mountPoint') + 1]
            mount.mkdir()
            connected.add(mount)
            return plistlib.dumps({'system-entities': [{'mount-point': str(mount)}]})
        elif 'eject' in args:
            directory = args[-1]
            connected.remove(directory)
            for child in directory.iterdir():
                child.rmdir()
            directory.rmdir()
        else:
            pytest.fail('unexpected operation')
        return b''

    def host_check(p):
        assert p == tmp_path or p.parent == tmp_path

    monkeypatch.setattr(private, '_identity', identity)
    monkeypatch.setattr(private, '_disk', invoke)
    return tmp_path, host_check, calls, state, connected


@pytest.mark.parametrize('stop', [True, False])
def test_secret_is_unique_stdin_only_and_disposes_image(simulated, stop):
    root, verify, calls, _, mounted = simulated
    for _ in range(2):
        try:
            with private.encrypted_workspace(root, 8192, verify) as (folder, check):
                check()
                assert folder.parent in mounted and os.stat(folder).st_mode & 0o777 == 0o700
                if stop:
                    raise InterruptedError
        except InterruptedError:
            assert stop
        assert not mounted and not list(root.iterdir())
    passwords = [secret for _, secret in calls if secret is not None]
    assert len(passwords) == 4 and passwords[0] == passwords[1] and passwords[2] == passwords[3]
    assert passwords[0] != passwords[2]
    for args, _ in calls:
        assert all(secret.decode().strip() not in repr(args) for secret in passwords)
        if 'create' in args:
            assert '--encrypt' in args
        if 'attach' in args:
            assert '--nobrowse' in args and 'noexec,nosuid,nodev' in args


@pytest.mark.parametrize('flag', [False, 1, 'true'])
def test_plaintext_or_unverified_image_is_not_attached(simulated, flag):
    root, verify, calls, state, mounted = simulated
    state['encrypted'] = flag
    with pytest.raises(private.ScratchError):
        with private.encrypted_workspace(root, 8192, verify):
            pytest.fail('no access to the volume')
    assert not mounted and not list(root.iterdir()) and not any('attach' in args for args, _ in calls)


def test_new_device_does_not_trigger_an_eject(simulated, monkeypatch):
    root, verify, calls, _, _ = simulated
    with pytest.raises(private.ScratchError):
        with private.encrypted_workspace(root, 8192, verify) as (folder, check):
            original = private._identity
            monkeypatch.setattr(private, '_identity', lambda p: (9452, 9) if p == folder.parent else original(p))
            check()
    assert not any('eject' in args for args, _ in calls)


def test_large_backup_uses_only_checked_private_scope(tmp_path, monkeypatch):
    monkeypatch.setattr(backup, 'SCRATCH', tmp_path)
    monkeypatch.setattr(backup, 'EXTERNAL_VOLUME', tmp_path)
    monkeypatch.setattr(backup, '_workroot', lambda estimate: tmp_path)
    calls = []
    monkeypatch.setattr(backup, '_check_external_work', lambda p, d: calls.append((p,d)))

    @contextmanager
    def fake(path, size, check):
        check(path)
        assert size == 2**31
        yield tmp_path / 'private', lambda: None

    monkeypatch.setattr(private, 'encrypted_workspace', fake)
    with backup._private_work(2**31) as (work, verify):
        verify()
        assert work == tmp_path / 'private'
    assert calls == [(tmp_path, tmp_path.stat().st_dev)]


def test_drill_charges_plaintext_and_parts_for_largest_single_group():
    groups = [{'objects': [{'bytes': 7}, {'bytes': 2}], 'files': [['x', 15, 0]]},
              {'objects': [{'bytes': 13}], 'files': [['y', 1, 0]]}]
    assert backup._recovery_bytes(groups, drill=True) == 24 + 2**20
    assert backup._recovery_bytes(groups, drill=False) == 13 + 2**20
    groups[0]['objects'][0]['bytes'] = True
    with pytest.raises(backup.BackupError):
        backup._recovery_bytes(groups, drill=True)
