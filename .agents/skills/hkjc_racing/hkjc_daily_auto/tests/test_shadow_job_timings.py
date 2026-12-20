"""Only synthetic child processes. Check anonymous timing handoff and cleanup."""
import json
import os
import signal
from pathlib import Path
import sys

import pytest

DAILY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DAILY))
import hkjc_daily_schedule as schedule
import hkjc_scratched_shadow as shadow


@pytest.fixture
def steps(monkeypatch):
    items = []
    monkeypatch.setattr(schedule, '_PRERACE_STEPS', items)
    return items


def test_both_process_boundaries_preserve_only_approved_timings(tmp_path, steps):
    inner = tmp_path / 'fake_score.py'
    inner.write_text(f"""
import sys
sys.path.insert(0, {str(shadow.ORCHESTRATOR.parent)!r})
from hkjc_orchestrator import _timed_step
for stage in ('facts', 'logic', 'auto_scoring'):
    with _timed_step(stage):
        print('sensitive text')
""")
    outer = tmp_path / 'fake_compare.py'
    outer.write_text(f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(DAILY)!r})
import hkjc_scratched_shadow as job
job.ORCHESTRATOR = Path({str(inner)!r})
for legacy in (False, True):
    arm = 'legacy' if legacy else 'new'
    job.shadow_timer.begin(arm, 'copy')
    job.shadow_timer.end(arm, 'copy')
    job._run_copy(Path({str(tmp_path)!r}), 20, legacy)
""")
    code, output = schedule._run_shadow([sys.executable, str(outer)], 50, {})
    assert code == 0, output
    assert 'sensitive text' not in output and 'sensitive text' not in json.dumps(steps)
    assert [row['name'] for row in steps] == [
        f'scratched_{arm}_{stage}' for arm in ('new', 'legacy')
        for stage in ('copy', 'facts', 'logic', 'auto_scoring')]
    assert all(r['seconds'] >= 0 and r['result'] == 'complete' for r in steps)


def test_inflight_marker_survives_timeout(steps):
    cmd = (f'import sys,time;sys.path.insert(0,{str(shadow.SHARED)!r});'
           'import hkjc_shadow_timing as timer;timer.begin("legacy","logic");time.sleep(60)')
    assert schedule._run_shadow([sys.executable, "-c", cmd], 3, {}) == (124, "shadow_timeout")
    assert [(r['name'], r['result']) for r in steps] == [('scratched_legacy_logic', 'timeout')]


def test_untrusted_child_timing_does_not_override_exit_code(steps):
    cmd = ('import os,sys;os.write(int(os.environ["WC_HKJC_SHADOW_TIMER_FD"]),'
           'b"invalid sensitive record");sys.exit(7)')
    assert schedule._run_shadow([sys.executable, '-c', cmd], 10, {})[0] == 7
    assert steps == []


def test_standalone_timeout_kills_its_own_group(tmp_path, monkeypatch):
    kills = []
    monkeypatch.delenv('WC_HKJC_OUTER_SHADOW', raising=False)
    class Child:
        pid = 5731

        def __init__(self, *args, **kw):
            assert kw['start_new_session'] is True

        def wait(self, timeout=None):
            if timeout == 5 and not kills:
                raise shadow.subprocess.TimeoutExpired('fixture', timeout)

    monkeypatch.setattr(shadow.subprocess, 'Popen', Child)
    monkeypatch.setattr(os, 'killpg', lambda pid, sig: kills.append((pid, sig)))
    with pytest.raises(TimeoutError):
        shadow._run_copy(tmp_path, 5, False)
    assert kills == [(5731, signal.SIGKILL)]


@pytest.mark.parametrize("exit_code", [0, 7])
def test_orphan_cannot_keep_the_comparison_lock(tmp_path, steps, exit_code):
    # The grandchild redirects both pipes; communicate() will see EOF early.
    import fcntl
    import time
    lock_path = tmp_path / 'lock'
    lock_path.touch()
    child = f"""
import fcntl, time
from pathlib import Path
lock = open({str(lock_path)!r}, "a")
fcntl.flock(lock, fcntl.LOCK_EX)
Path({str(tmp_path / 'ready')!r}).touch()
time.sleep(12)
"""
    parent = f"""
import subprocess, sys, time
from pathlib import Path
p = subprocess.Popen([sys.executable, '-c', {child!r}], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)
until = time.monotonic() + 5
while not Path({str(tmp_path / 'ready')!r}).exists():
    assert time.monotonic() < until and p.poll() is None
    time.sleep(.01)
sys.exit({exit_code})
"""
    code, _ = schedule._run_shadow([sys.executable, '-c', parent], 8, {})
    assert code == exit_code and (tmp_path / 'ready').exists()
    with lock_path.open("a") as handle:
        until = time.monotonic() + 2
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                assert time.monotonic() < until, 'grandchild retained the lock'
                time.sleep(.01)


def test_never_signal_shared_group(monkeypatch):
    from types import SimpleNamespace
    calls = []
    monkeypatch.setattr(os, 'killpg', lambda *args: calls.append(args))
    for pid in (0, -1, None, True, os.getpgrp()):
        with pytest.raises(ValueError):
            shadow.shadow_timer.stop_owned_group(SimpleNamespace(pid=pid))
    assert not calls


def test_nested_timeout_is_followed_by_outer_group_cleanup(tmp_path, steps):
    inner = tmp_path / 'slow.py'
    inner.write_text('import time; time.sleep(10)')
    outer = f"""
import sys
from pathlib import Path
sys.path.insert(0, {str(DAILY)!r})
import hkjc_scratched_shadow as job
job.ORCHESTRATOR = Path({str(inner)!r})
try:
    job._run_copy(Path({str(tmp_path)!r}), .1, False)
except TimeoutError:
    sys.exit(8)
"""
    code, _ = schedule._run_shadow([sys.executable, '-c', outer], 6, {})
    assert code == 8


@pytest.mark.parametrize("listing", ["", "12 12\n17 12\n", "12 12\ninvalid\n", "99 99\n"])
def test_ambiguous_or_non_idle_group_cannot_supply_scores(monkeypatch, listing):
    from types import SimpleNamespace
    monkeypatch.setattr(os, 'getpid', lambda: 12)
    monkeypatch.setattr(os, 'getpgrp', lambda: 12)
    monkeypatch.setattr(os, 'getsid', lambda _: 12)
    monkeypatch.setattr(shadow.subprocess, 'run', lambda *a, **kw: SimpleNamespace(stdout=listing))
    with pytest.raises(RuntimeError):
        shadow._require_quiet_group()


@pytest.mark.parametrize("linger", [True, False])
def test_nested_arm_rejects_leftover_writer_before_next_read(tmp_path, steps, monkeypatch, linger):
    inner = tmp_path / 'score.py'
    ready, accepted = tmp_path / 'ready', tmp_path / 'accepted'
    monkeypatch.setenv('WC_HKJC_FREEZE_STATS_TO', 'must-not-replace-source')
    child = f"from pathlib import Path; import time; Path({str(ready)!r}).touch(); time.sleep(15)"
    inner.write_text(f"""
import os, subprocess, sys, time
from pathlib import Path
assert 'WC_HKJC_FREEZE_STATS_TO' not in os.environ
if {linger}:
    p = subprocess.Popen([sys.executable, '-c', {child!r}])
    until = time.monotonic() + 4
    while not Path({str(ready)!r}).exists():
        assert time.monotonic() < until and p.poll() is None
        time.sleep(.01)
""")
    outer = f"""
import sys, os
from pathlib import Path
sys.path.insert(0, {str(DAILY)!r})
import hkjc_scratched_shadow as job
assert 'WC_HKJC_FREEZE_STATS_TO' not in os.environ
os.environ['WC_HKJC_FREEZE_STATS_TO'] = 'second-leak'
job.ORCHESTRATOR = Path({str(inner)!r})
try:
    job._run_copy(Path({str(tmp_path)!r}), 6, False)
except RuntimeError as exc:
    if str(exc) == 'shadow process group is not idle':
        sys.exit(9)
    raise
Path({str(accepted)!r}).touch()
"""
    rc, out = schedule._run_shadow([sys.executable, '-c', outer], 12, {})
    assert rc == (9 if linger else 0), out
    assert ready.exists() == linger and accepted.exists() != linger
