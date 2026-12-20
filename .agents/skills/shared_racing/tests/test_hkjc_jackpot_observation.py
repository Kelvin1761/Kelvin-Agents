"""Isolated process mocks and synthetic clocks, no live observation."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import signal
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import hkjc_jackpot_observation as obs

NOW = datetime(2026, 12, 20, 1, tzinfo=timezone.utc)
FOLDER = Path('/synthetic/2026-12-20_ShaTin')
ROOT = Path('/synthetic/control')


@pytest.fixture
def fake(monkeypatch):
    monkeypatch.setattr(obs.capture, '_folder', lambda p: Path(p))
    monkeypatch.setattr(obs.capture, '_schedule', lambda p: (NOW.date(), '沙田', [NOW + timedelta(hours=3)]))
    monkeypatch.setattr(obs.time, 'monotonic', lambda: 100.)
    calls, kills, reads = [], [], []
    monkeypatch.setattr(obs.os, 'killpg', lambda pid, sig: kills.append((pid, sig)))
    def read(*args, **kwargs):
        reads.append((args, kwargs))
        return None if len(reads) == 1 else {'valid': True}
    monkeypatch.setattr(obs.capture, 'read_summary', read)
    class Process:
        pid = 123
        def wait(self, timeout=None):
            calls.append(('wait', timeout)); return 0
    def launch(argv, **kwargs):
        calls.append(('launch', argv, kwargs)); return Process()
    monkeypatch.setattr(obs.subprocess, 'Popen', launch)
    return calls, kills, reads


def test_one_bounded_process_then_revalidate(fake):
    calls, kills, reads = fake
    assert obs.observe(FOLDER, ROOT, NOW) == {'status': 'ok', 'detail': 'observed'}
    _, argv, kwargs = calls[0]
    assert argv == [sys.executable, str(Path(obs.capture.__file__).resolve()), str(FOLDER), '--root', str(ROOT),
                    '--owner-pid', str(obs.os.getpid()), '--limit', '55']
    assert kwargs['start_new_session'] is True and kwargs['stdin'] == subprocess.DEVNULL
    assert calls[1] == ('wait', 55) and kills == [] and len(reads) == 2


def test_existing_receipt_prevents_spawn(fake, monkeypatch):
    monkeypatch.setattr(obs.capture, 'read_summary', lambda *a, **k: {'valid': True})
    assert obs.observe(FOLDER, ROOT, NOW)['detail'] == 'already_observed'
    assert not fake[0]


def test_timeout_kills_group_and_reaps(fake, monkeypatch):
    calls, kills, _ = fake
    class Slow:
        pid = 321
        def wait(self, timeout=None):
            calls.append(('wait', timeout))
            if timeout == 55:
                raise subprocess.TimeoutExpired('synthetic', timeout)
            return -9
    monkeypatch.setattr(obs.subprocess, 'Popen', lambda *a, **k: Slow())
    assert obs.observe(FOLDER, ROOT, NOW) == {'status': 'failed', 'detail': 'timeout'}
    assert kills == [(321, signal.SIGKILL)] and calls[-1] == ('wait', 5)


def test_cutoffs_missing_and_failed_receipt_never_launch(fake, monkeypatch):
    calls, _, _ = fake
    monkeypatch.setattr(obs.capture, '_schedule', lambda p: (NOW.date(), '沙田', [NOW + timedelta(seconds=55)]))
    assert obs.observe(FOLDER, ROOT, NOW)['detail'] == 'outside_window'
    monkeypatch.setattr(obs.capture, '_schedule', lambda p: (NOW.date() + timedelta(days=1), '沙田', [NOW + timedelta(days=1)]))
    assert obs.observe(FOLDER, ROOT, NOW)['detail'] == 'outside_day'
    monkeypatch.setattr(obs.capture, '_schedule', lambda p: (_ for _ in ()).throw(ValueError('sensitive')))
    assert obs.observe(FOLDER, ROOT, NOW) == {'status': 'failed', 'detail': 'unavailable'}
    assert not calls


def test_invalid_old_receipt_fails_closed_without_capture(fake, monkeypatch):
    def bad(*args, **kwargs):
        raise ValueError('private input')
    monkeypatch.setattr(obs.capture, 'read_summary', bad)
    assert obs.observe(FOLDER, ROOT, NOW) == {'status': 'skipped', 'detail': 'invalid_receipt'}
    assert not fake[0]


@pytest.mark.parametrize('limit', [True, 0, -1, 56, float('nan'), float('inf'), '55'])
def test_invalid_limits_are_rejected_without_launch(fake, limit):
    assert obs.observe(FOLDER, ROOT, NOW, max_seconds=limit)['detail'] == 'invalid_limit'
    assert not fake[0]


def test_child_supervisor_never_contacts_a_foreign_group(monkeypatch):
    import threading
    spawned = []
    monkeypatch.setattr(threading.Thread, 'start', lambda t: spawned.append(t))
    monkeypatch.setattr(obs.os, 'getpid', lambda: 123)
    monkeypatch.setattr(obs.os, 'getppid', lambda: 44)
    monkeypatch.setattr(obs.os, 'getpgrp', lambda: 777)
    monkeypatch.setattr(obs.os, 'getsid', lambda _: 777)
    with pytest.raises(ValueError):
        obs.capture._guard_capture_group(44, 55)
    monkeypatch.setattr(obs.os, 'getpgrp', lambda: 123)
    monkeypatch.setattr(obs.os, 'getsid', lambda _: 123)
    for owner, limit in ((2, 55), (44, 56), (44, 0)):
        with pytest.raises(ValueError):
            obs.capture._guard_capture_group(owner, limit)
    assert not spawned
    obs.capture._guard_capture_group(44, 55)
    assert len(spawned) == 1 and spawned[0].daemon
    calls = []
    monkeypatch.setattr(obs.os, 'getppid', lambda: 1)
    monkeypatch.setattr(obs.os, 'killpg', lambda group, code: calls.append((group, code)))
    spawned[0].run()
    assert calls == [(123, signal.SIGKILL)]
