"""19:00 warmup 撞 postgame 鎖：有界等待（其他 mode 照舊即刻跳）。鎖本身嘅測試喺 shared_wong_choi/tests/test_scheduler_runtime.py。"""
from __future__ import annotations

import contextlib
import fcntl
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest

AUTO_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(AUTO_DIR))
import nba_daily_schedule as schedule  # noqa: E402

WARMUP = ["--mode", "pregame", "--date", "2026-12-21", "--freshness-role", "warmup"]


@pytest.fixture
def run(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(schedule, "STATE_DIR", tmp_path)

    def go(*argv):
        monkeypatch.setattr(sys, "argv", ["nba_daily_schedule.py", *argv])
        code = schedule.main()
        return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return go


def test_only_explicit_warmup_waits():
    assert schedule.lock_wait_seconds("pregame", "warmup") == 600
    for mode, role in [("pregame", "production"), ("pregame", "final_refresh"), ("pregame", "auto"),
                       ("postgame", "auto"), ("health", "warmup"), ("mark-no-prediction", "auto")]:
        assert schedule.lock_wait_seconds(mode, role) == 0, (mode, role)


def test_busy_lock_skips_and_names_the_last_holder(run, tmp_path):
    lock = tmp_path / "nba_daily_schedule.lock"
    with lock.open("a") as held:                                    # 同一個路徑：同舊版 仍然互斥
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        code, out = run("--mode", "postgame", "--date", "2026-12-21")
        assert (code, out) == (0, {"status": "skipped_locked", "mode": "postgame", "target_date": "2026-12-21"})
        schedule.write_holder(lock, mode="pregame")
        code, out = run("--mode", "postgame", "--date", "2026-12-21")
        assert code == 0 and out["last_holder"]["mode"] == "pregame"
        code, _ = run("--mode", "mark-no-prediction", "--date", "2026-12-21", "--reason", "x", "--by", "Kelvin")
        assert code == schedule.TEMPORARY_FAILURE


@pytest.mark.parametrize("argv,seconds", [(WARMUP, 600), (["--mode", "postgame", "--date", "2026-12-21"], 0)])
def test_wait_bound_and_poll_interval(run, monkeypatch, tmp_path, argv, seconds):
    seen = []

    @contextlib.contextmanager
    def fake(spec):
        seen.append(spec)
        yield None
    monkeypatch.setattr(schedule, "lease", fake)
    code, out = run(*argv)
    assert code == 0 and out["status"] == "skipped_locked" and out.get("waited_seconds", 0) == seconds
    assert seen[0].path == tmp_path / "nba_daily_schedule.lock"
    assert seen[0].wait_seconds == seconds and {seen[0].poll(n) for n in range(5)} == {15}


def test_retry_cutoff_after_acquiring_lock(run, monkeypatch, tmp_path):
    monkeypatch.setattr(schedule, "now_sydney", lambda: datetime(2026, 12, 20, 20, 40, 1, tzinfo=schedule.SYDNEY))
    code, out = run(*WARMUP, "--warmup-retry-deadline")
    assert code == 0 and out["status"] == "warmup_retry_cutoff"
    assert schedule.read_holder(tmp_path / "nba_daily_schedule.lock")["mode"] == "pregame"
