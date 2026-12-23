import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import scheduler_runtime as R

HOLD = ("import sys, time; sys.path.insert(0, sys.argv[1]); import scheduler_runtime as R; from pathlib import Path\n"
        "with R.lease(R.LockSpec(Path(sys.argv[2]))) as got:\n"
        "    R.write_holder(Path(sys.argv[2]), mode='other'); print('held' if got is not None else 'no', flush=True); time.sleep(30)\n")


@pytest.fixture
def other(tmp_path):
    """真係另一個程序揸住把鎖。"""
    path = tmp_path / "x.lock"
    proc = subprocess.Popen([sys.executable, "-c", HOLD, str(ROOT), str(path)], stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    yield path, proc
    proc.kill()
    proc.wait()


class Clock:
    def __init__(self):
        self.now, self.sleeps = 100.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_free_lock_returns_a_number_not_none(tmp_path):
    with R.lease(R.LockSpec(tmp_path / "a.lock")) as waited:
        assert waited is not None and waited >= 0


def test_two_processes_exclude_each_other_and_crash_releases(other):
    path, proc = other
    with R.lease(R.LockSpec(path)) as waited:
        assert waited is None
    holder = R.read_holder(path)
    assert holder["mode"] == "other" and holder["pid"] == proc.pid and holder["alive"]
    proc.kill()
    proc.wait()
    assert R.read_holder(path)["alive"] is False
    with R.lease(R.LockSpec(path)) as waited:
        assert waited is not None


@pytest.mark.parametrize("poll,wait,expected", [
    (R.every(30), 75, [30, 30, 15]),                    # AU、網球、NBA：固定間距，最後一次唔會等過龍
    (R.backoff(0.5, 15), 40, [0.5, 1, 2, 4, 8, 15, 9.5]),  # HKJC
    (R.every(30), 0, []),                               # 即刻放棄
])
def test_wait_schedule_matches_each_lane(other, poll, wait, expected):
    clock = Clock()
    with R.lease(R.LockSpec(other[0], wait, poll), sleep=clock.sleep, clock=clock) as waited:
        assert waited is None
    assert clock.sleeps == expected


def test_waiter_gets_lock_once_released(other):
    path, proc = other
    clock = Clock()

    def sleep(seconds):
        clock.sleep(seconds)
        if len(clock.sleeps) == 2:
            proc.kill()
            proc.wait()
    with R.lease(R.LockSpec(path, 300, R.every(30)), sleep=sleep, clock=clock) as waited:
        assert waited == 60


def test_exception_releases_lock_and_propagates(tmp_path):
    spec = R.LockSpec(tmp_path / "a.lock")
    with pytest.raises(RuntimeError):
        with R.lease(spec):
            raise RuntimeError("boom")
    with R.lease(spec) as waited:
        assert waited is not None


def test_unopenable_lock_raises_instead_of_falling_back(tmp_path):
    with pytest.raises(OSError):
        with R.lease(R.LockSpec(tmp_path / "missing" / "a.lock")):
            pytest.fail("must not run")


def test_lock_file_content_is_never_truncated(tmp_path):
    path = tmp_path / "a.lock"
    path.write_text("keep")
    with R.lease(R.LockSpec(path)):
        R.write_holder(path, mode="m")
    assert path.read_text() == "keep"


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"pid": "x"}', '{"pid": -1}', '{"pid": null}'])
def test_unreadable_holder_is_none(tmp_path, text):
    path = tmp_path / "a.lock"
    assert R.read_holder(path) is None
    R.holder_path(path).write_text(text)
    assert R.read_holder(path) is None


def test_holder_write_failure_is_silent(tmp_path):
    R.write_holder(tmp_path / "missing" / "a.lock", mode="m")


def test_interoperates_with_existing_lane_locks(tmp_path):
    """逐線搬嗰陣新舊會並存：舊寫法 flock 住，新寫法一定要見到。"""
    import fcntl
    path = tmp_path / "a.lock"
    with path.open("w") as old:
        fcntl.flock(old, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with R.lease(R.LockSpec(path)) as waited:
            assert waited is None


def test_forked_child_leaving_the_block_keeps_parent_locked(tmp_path):
    import os
    spec = R.LockSpec(tmp_path / "a.lock")
    pid = None
    try:
        with R.lease(spec):
            pid = os.fork()
            if pid:
                os.waitpid(pid, 0)
                with R.lease(spec) as second:
                    assert second is None
    finally:
        if pid == 0:
            os._exit(0)
