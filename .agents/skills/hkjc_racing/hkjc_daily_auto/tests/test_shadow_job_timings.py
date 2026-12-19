"""Only synthetic child processes. Check anonymous timing handoff and cleanup."""
import json
import os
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
            if timeout is not None:
                raise shadow.subprocess.TimeoutExpired('fixture', timeout)

    monkeypatch.setattr(shadow.subprocess, 'Popen', Child)
    monkeypatch.setattr(os, 'killpg', lambda pid, sig: kills.append((pid, sig)))
    with pytest.raises(TimeoutError):
        shadow._run_copy(tmp_path, 5, False)
    assert kills == [(5731, shadow.signal.SIGKILL)]
