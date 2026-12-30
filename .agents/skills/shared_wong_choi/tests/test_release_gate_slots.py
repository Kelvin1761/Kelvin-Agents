"""Exercise the real OS locks in separate processes without touching live slots."""
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPTS = ROOT / '.agents/skills'
CHILD = '''
import sys
from pathlib import Path
from shared_wong_choi import release_gate
release_gate.GATE_SLOT_DIRECTORY = Path(sys.argv[1])
with release_gate.full_gate_slot():
    print("acquired", flush=True)
    sys.stdin.readline()
'''


def start(slot_dir, count):
    env = {**os.environ, 'PYTHONPATH': str(SCRIPTS), 'WC_RELEASE_GATE_SLOTS': str(count)}
    return subprocess.Popen([sys.executable, '-u', '-c', CHILD, str(slot_dir)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, env=env)


def line_ready(pipe, timeout=15):
    return bool(select.select([pipe], [], [], timeout)[0])


def stop(p):
    if p.poll() is None:
        p.kill()
    p.communicate(timeout=5)


def test_third_waits_and_killed_holder_releases_slot(tmp_path):
    processes = []
    try:
        for _ in range(2):
            p = start(tmp_path, 2)
            processes.append(p)
            assert line_ready(p.stdout) and p.stdout.readline().strip() == 'acquired'
        waiting = start(tmp_path, 2)
        processes.append(waiting)
        assert line_ready(waiting.stderr) and 'gate slot busy — queued' in waiting.stderr.readline()
        assert not line_ready(waiting.stdout, .3)
        processes[0].kill()
        processes[0].wait(timeout=5)
        assert line_ready(waiting.stdout) and waiting.stdout.readline().strip() == 'acquired'
    finally:
        for p in processes:
            stop(p)


def test_configured_single_slot_blocks_second(tmp_path):
    first = start(tmp_path, 1)
    second = None
    try:
        assert line_ready(first.stdout) and first.stdout.readline().strip() == 'acquired'
        second = start(tmp_path, 1)
        assert line_ready(second.stderr) and 'queued' in second.stderr.readline()
        assert not line_ready(second.stdout, .3)
        first.stdin.write('\n')
        first.stdin.flush()
        assert line_ready(second.stdout) and second.stdout.readline().strip() == 'acquired'
    finally:
        stop(first)
        if second:
            stop(second)


def test_queued_slot_reports_wait_time(tmp_path):
    first = start(tmp_path, 1)
    second = None
    try:
        assert line_ready(first.stdout) and first.stdout.readline().strip() == 'acquired'
        second = start(tmp_path, 1)
        assert line_ready(second.stderr) and 'queued' in second.stderr.readline()
        first.stdin.write('\n')
        first.stdin.flush()
        assert line_ready(second.stdout) and second.stdout.readline().strip() == 'acquired'
        assert line_ready(second.stderr) and 'gate slot wait:' in second.stderr.readline()
    finally:
        stop(first)
        if second:
            stop(second)


def test_default_slots_allow_two_and_block_third(tmp_path, monkeypatch):
    monkeypatch.delenv('WC_RELEASE_GATE_SLOTS', raising=False)
    env = {**os.environ, 'PYTHONPATH': str(SCRIPTS)}
    processes = []
    try:
        processes.append(subprocess.Popen([sys.executable, '-u', '-c', CHILD, str(tmp_path)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, env=env))
        assert line_ready(processes[0].stdout) and processes[0].stdout.readline().strip() == 'acquired'
        processes.append(subprocess.Popen([sys.executable, '-u', '-c', CHILD, str(tmp_path)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, env=env))
        assert line_ready(processes[1].stdout) and processes[1].stdout.readline().strip() == 'acquired'
        processes.append(subprocess.Popen([sys.executable, '-u', '-c', CHILD, str(tmp_path)],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, env=env))
        assert line_ready(processes[2].stderr) and 'queued' in processes[2].stderr.readline()
        assert not line_ready(processes[2].stdout, .3)
        processes[0].stdin.write('\n')
        processes[0].stdin.flush()
        assert line_ready(processes[2].stdout) and processes[2].stdout.readline().strip() == 'acquired'
    finally:
        for process in processes:
            stop(process)


def test_invalid_slot_count_fails_closed(tmp_path, monkeypatch):
    from shared_wong_choi import release_gate
    from shared_wong_choi.release_manager import ReleaseError
    monkeypatch.setenv('WC_RELEASE_GATE_SLOTS', '0')
    monkeypatch.setattr(release_gate, 'GATE_SLOT_DIRECTORY', tmp_path)
    with pytest.raises(ReleaseError, match='WC_RELEASE_GATE_SLOTS'):
        with release_gate.full_gate_slot():
            pass


def test_dead_gate_parent_cannot_free_slot_while_gate_still_runs(tmp_path):
    gate = tmp_path / '檢查.sh'
    gate.write_text('#!/bin/sh\necho $$ > gate.pid\nwhile [ ! -f done ]; do sleep 0.1; done\n')
    gate.chmod(0o755)
    script = ("from pathlib import Path; from shared_wong_choi import release_gate; "
              "import sys; release_gate.GATE_SLOT_DIRECTORY=Path(sys.argv[1]); "
              "release_gate.run_gate(Path(sys.argv[2]), 'full', attest=False)")
    env = {**os.environ, 'PYTHONPATH': str(SCRIPTS), 'WC_RELEASE_GATE_SLOTS': '1'}
    parent = subprocess.Popen([sys.executable, '-c', script, str(tmp_path / 'slots'), str(tmp_path)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    waiting = None
    pid = None
    try:
        deadline = time.monotonic() + 5
        while not (tmp_path / 'gate.pid').exists() and time.monotonic() < deadline:
            time.sleep(.05)
        pid = int((tmp_path / 'gate.pid').read_text())
        parent.kill()
        parent.wait(timeout=5)
        waiting = start(tmp_path / 'slots', 1)
        assert line_ready(waiting.stderr) and 'queued' in waiting.stderr.readline()
        assert not line_ready(waiting.stdout, .3)
        (tmp_path / 'done').touch()
        assert line_ready(waiting.stdout, 5) and waiting.stdout.readline().strip() == 'acquired'
    finally:
        if pid is not None:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        stop(parent)
        if waiting:
            stop(waiting)


@pytest.mark.parametrize('count', [1, 2])
def test_parallel_outer_gates_can_run_release_tests_without_nested_pool_deadlock(tmp_path, count):
    gate = tmp_path / '檢查.sh'
    test = Path(__file__)
    gate.write_text('#!/bin/sh\nexec "$PYTHON_BIN" -m pytest -q -p no:cacheprovider '
                    + str(test) + '::test_nested_test_uses_isolated_slot\n')
    gate.chmod(0o755)
    script = ("from pathlib import Path; from shared_wong_choi import release_gate; "
              "import sys; release_gate.GATE_SLOT_DIRECTORY=Path(sys.argv[1]); "
              "release_gate.run_gate(Path(sys.argv[2]), 'full', attest=False)")
    env = {**os.environ, 'PYTHONPATH': str(SCRIPTS), 'PYTHON_BIN': sys.executable,
           'WC_RELEASE_GATE_SLOTS': str(count)}
    processes = [subprocess.Popen([sys.executable, '-c', script, str(tmp_path / 'outer'), str(tmp_path)],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
                 for _ in range(2)]
    try:
        for process in processes:
            out, err = process.communicate(timeout=90)
            assert process.returncode == 0, out + err
    finally:
        for process in processes:
            stop(process)


def test_nested_test_uses_isolated_slot(tmp_path):
    from shared_wong_choi import release_gate

    assert release_gate.GATE_SLOT_DIRECTORY == tmp_path / 'release-gate-slots'
    with release_gate.full_gate_slot():
        assert release_gate.GATE_SLOT_DIRECTORY.exists()


def test_replay_reuses_slot_acquired_before_approval_lock(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from shared_wong_choi import release_approval, release_automation, release_events, release_gate
    from shared_wong_choi.release_manager import ReleaseError

    monkeypatch.setenv('WC_RELEASE_GATE_SLOTS', '1')
    manifest = {'commit': 'old', 'release_id': 'r', 'policy': {'risk': 'docs_tests'}}
    monkeypatch.setattr(release_automation, 'release_automation_config',
                        lambda _: {'enabled': True, 'authorization': 'test'})
    monkeypatch.setattr(release_automation, 'production_roots', lambda: {})
    monkeypatch.setattr(release_approval, '_load_release', lambda *_: (None, manifest))
    monkeypatch.setattr(release_events.ReleaseEventStore, 'list', lambda *_: [])
    monkeypatch.setattr(release_events, 'effective_status', lambda *_: {'status': 'pending'})
    monkeypatch.setattr(release_automation.subprocess, 'run', lambda *a, **k: SimpleNamespace(returncode=0))
    monkeypatch.setattr(release_automation, '_replay_conflicts', lambda *_: [])
    attempts = []

    def approve(*args, **kwargs):
        attempts.append(kwargs['selector'])
        if len(attempts) == 1:
            raise ReleaseError('approval expired')
        return {'status': 'merged'}

    def replay(*args, **kwargs):
        held = release_gate._held_slot.get()
        assert held is not None
        with release_gate.full_gate_slot() as nested:
            assert nested == held
        return 'new'

    monkeypatch.setattr(release_approval, 'approve_release', approve)
    monkeypatch.setattr(release_automation, '_replay_release', replay)
    result = release_automation.auto_approve_release(tmp_path, tmp_path / 'state',
                                                       selector='old', notify=False)
    assert result['automation_status'] == 'completed'
    assert result['replayed_from'] == ['old']
    assert attempts == ['old', 'new']
