"""run_au_daily_schedule.sh：晚間兩班斷網等耐啲，而且日期喺開工嗰刻釘死。"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import au_daily_schedule as S  # noqa: E402

RUNNER = Path(__file__).resolve().parents[1] / "run_au_daily_schedule.sh"
READINESS = RUNNER.parents[2] / "shared_wong_choi/network_readiness.py"
STUB = "import json, sys\nprint({tag!r} + json.dumps(sys.argv[1:]))\nraise SystemExit({code})\n"


def test_reused_pid_of_other_au_process_is_not_waiting(monkeypatch):
    monkeypatch.setattr(S.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 0, "control_plane.py --domain au", ""))
    assert not S._still_waiting_for_network({"waiting_pid": 123})


@pytest.fixture
def run(tmp_path):
    skills = tmp_path / "repo/.agents/skills"
    here = skills / "au_racing/au_daily_auto"
    shared = skills / "shared_wong_choi"
    here.mkdir(parents=True)
    shared.mkdir()
    shutil.copy(RUNNER, here)
    (shared / "control_plane.py").write_text(STUB.format(tag="PLANE", code=0))
    fakebin = tmp_path / "home/.nvm/versions/node/v1/bin"
    fakebin.mkdir(parents=True)

    def _run(*args, network_code=0, day="2026-12-25", extra=None):
        (shared / "network_readiness.py").write_text(STUB.format(tag="NET", code=network_code))
        date = fakebin / "date"
        date.write_text(f"#!/bin/sh\n[ \"$TZ\" = Australia/Sydney ] || exit 9\necho {day}\n")
        date.chmod(0o755)
        env = {"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"],
               "WC_AU_NO_SELF_UPDATE": "1", "WONGCHOI_AU_DATA_ROOT": str(tmp_path), **(extra or {})}
        done = subprocess.run(["/bin/zsh", "-f", str(here / RUNNER.name), *args],
                              env=env, capture_output=True, text=True, timeout=30)
        assert done.returncode == 0, done.stderr
        lines = {tag: json.loads(line[len(tag):]) for line in done.stdout.splitlines()
                 for tag in ("NET", "PLANE") if line.startswith(tag)}
        return lines["NET"], lines["PLANE"]

    return _run


@pytest.mark.parametrize("mode, until", [("evening-analyse", "21:30"), ("evening", "02:00")])
def test_evening_runs_wait_longer_and_pin_the_day(run, mode, until):
    net, plane = run(mode)
    assert net[:2] == ["--until", until]
    assert net[2] == "--waiting-dir" and net[3].endswith("/au_daily_auto/logs")
    assert net[4:8] == ["--mode", mode, "--review-day", "2026-12-25"]
    assert plane == ["--domain", "au", "--mode", mode, "--date", "2026-12-25"]


def test_still_offline_at_the_cutoff_runs_as_before(run):
    _, plane = run("evening", network_code=75)
    assert plane[:4] == ["--domain", "au", "--mode", "evening"]


def test_explicit_day_comes_last_so_it_wins(run):
    net, plane = run("evening", "--slot", "x", "--today", "2026-12-20")
    assert net[net.index("--review-day") + 1] == "2026-12-20"
    assert plane[4:] == ["--date", "2026-12-25", "--slot", "x", "--today", "2026-12-20"]


def test_other_modes_are_unchanged(run):
    net, plane = run("morning", "--skip-review")
    assert net[0] == "--host"
    assert plane == ["--domain", "au", "--mode", "morning", "--skip-review"]


def _wait(tmp_path, **kwargs):
    """一入長等就要有記錄（--until 設喺幾分鐘後，保證會長等）。"""
    until = (datetime.now() + timedelta(minutes=10)).strftime("%H:%M")
    return subprocess.Popen(
        [sys.executable, str(READINESS), "--host", "offline.invalid", "--delays", "0",
         "--until", until, "--waiting-dir", str(tmp_path), "--mode", "evening",
         "--review-day", "2026-12-25"], **kwargs)


def test_killed_while_waiting_is_found_but_a_live_wait_is_not(tmp_path):
    proc = _wait(tmp_path)
    try:
        deadline = time.time() + 20
        while not (records := list(tmp_path.glob("waiting-evening-*.json"))) and time.time() < deadline:
            time.sleep(0.1)
        assert records, "長等一開始就應該有記錄"
        later = datetime.now().astimezone() + timedelta(seconds=2)
        assert S.find_killed_evening_run(later, log_dir=tmp_path) is None
    finally:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=10)
    path, data = S.find_killed_evening_run(later, log_dir=tmp_path)
    assert path == records[0]
    assert (data["mode"], data["review_day"]) == ("evening", "2026-12-25")
    assert S.find_killed_evening_run(later, log_dir=tmp_path, attempted={path.name}) is None


def test_reused_pid_after_reboot_does_not_hide_the_lost_run(tmp_path):
    started = datetime.now().astimezone()
    other = subprocess.Popen(["/bin/sleep", "60"])      # 重開機後用返同一個 pid 嘅無關程序
    (tmp_path / "waiting-evening-20261225T223545.json").write_text(json.dumps({
        "mode": "evening", "review_day": "2026-12-25", "status": "running", "completed_at": None,
        "started_at": started.isoformat(), "waiting_pid": other.pid}))
    try:
        assert S.find_killed_evening_run(started + timedelta(minutes=5), log_dir=tmp_path) is not None
    finally:
        other.kill()
        other.wait()


def test_equals_form_day_is_pinned_too(run):
    """I254-③：`--today=日期` 等號寫法一樣要入 --review-day。"""
    net, _ = run("evening", "--today=2026-12-20")
    assert net[net.index("--review-day") + 1] == "2026-12-20"


SYDNEY = timezone(timedelta(hours=11))


def _waiting(path, started, **extra):
    path.write_text(json.dumps({
        "mode": "evening", "review_day": "2026-12-25", "status": "running", "completed_at": None,
        "started_at": started, **extra}))


def test_later_successful_run_supersedes_the_old_record(tmp_path):
    """I254-④：之後有成功班就唔好再補舊死記錄。"""
    _waiting(tmp_path / "waiting-evening-20261225T223545.json", "2026-12-25T22:35:45+11:00")
    (tmp_path / "run-evening-20261225T233000.json").write_text(json.dumps({
        "mode": "evening", "review_day": "2026-12-25", "status": "ok",
        "started_at": "2026-12-25T23:30:00+11:00", "completed_at": "2026-12-26T00:10:00+11:00"}))
    assert S.find_killed_evening_run(datetime(2026, 12, 26, 0, 30, tzinfo=SYDNEY), log_dir=tmp_path) is None


def test_past_the_cutoff_alerts_instead_of_rerunning(tmp_path):
    """I254-④：過咗 02:00 窗口出警報，唔補跑。"""
    _waiting(tmp_path / "waiting-evening-20261225T223545.json", "2026-12-25T22:35:45+11:00")
    found = S.classify_killed_evening_recovery(datetime(2026, 12, 26, 3, 0, tzinfo=SYDNEY), log_dir=tmp_path)
    assert found["action"] == "alert"


def test_ps_failure_is_treated_as_still_waiting(tmp_path, monkeypatch):
    """I254-④：查唔到 pid 就寧願遲補，唔好撞班。"""
    _waiting(tmp_path / "waiting-evening-20261225T223545.json", "2026-12-25T22:35:45+11:00", waiting_pid=4242)

    def broken(*_args, **_kwargs):
        raise OSError("ps unavailable")

    monkeypatch.setattr(S.subprocess, "run", broken)
    assert S.find_killed_evening_run(datetime(2026, 12, 25, 23, 0, tzinfo=SYDNEY), log_dir=tmp_path) is None


def test_old_dead_record_is_not_rerun_while_a_newer_manual_run_waits(tmp_path, monkeypatch):
    """I254-②：人手再開一班（仲等緊）而舊死記錄未標記，唔可以補多一班。"""
    _waiting(tmp_path / "waiting-evening-20261225T223545.json", "2026-12-25T22:35:45+11:00")
    _waiting(tmp_path / "waiting-evening-20261225T231000.json", "2026-12-25T23:10:00+11:00", waiting_pid=4242)
    monkeypatch.setattr(S, "_still_waiting_for_network", lambda run: run.get("waiting_pid") == 4242)
    assert S.find_killed_evening_run(datetime(2026, 12, 25, 23, 30, tzinfo=SYDNEY), log_dir=tmp_path) is None


def test_unlink_permission_error_does_not_block_the_run(tmp_path, monkeypatch):
    """I254-①：刪等候記錄遇權限錯，守候程式照樣正常收尾。"""
    sys.path.insert(0, str(READINESS.parents[1]))
    from shared_wong_choi import network_readiness as N

    def fake_wait(hosts, *, on_long_wait, **_kwargs):
        on_long_wait()
        return True, [], 5

    def denied(self, *args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr(N, "wait_until_resolvable", fake_wait)
    monkeypatch.setattr(N.Path, "unlink", denied)
    assert N.main(["--host", "x", "--waiting-dir", str(tmp_path), "--mode", "evening"]) == 0


def test_finished_wait_leaves_no_record(tmp_path):
    sys.path.insert(0, str(READINESS.parents[1]))
    from shared_wong_choi import network_readiness as N
    seen = []

    def fake_wait(hosts, *, on_long_wait, **_kwargs):
        on_long_wait()
        seen.extend(p.name for p in tmp_path.glob("waiting-*.json"))
        return True, [], 5

    original, N.wait_until_resolvable = N.wait_until_resolvable, fake_wait
    try:
        assert N.main(["--host", "x", "--waiting-dir", str(tmp_path), "--mode", "evening"]) == 0
    finally:
        N.wait_until_resolvable = original
    assert len(seen) == 1 and not list(tmp_path.iterdir())


def test_scheduled_runs_write_blend_receipts(run, tmp_path):
    """D11：正式排程入口開咗混合收據；程式要真係收到 1。"""
    plane = tmp_path / "repo/.agents/skills/shared_wong_choi/control_plane.py"
    plane.write_text("import json, os\nprint('PLANE' + json.dumps(os.environ.get('WC_AU_MODEL_BLEND_LIVE')))\n")
    for args in (("morning",), ("morning", "--slot", "12:00", "--skip-review", "--skip-analysis"),
                 ("evening",), ("evening-analyse",)):
        assert run(*args)[1] == "1"


def test_blend_switch_can_be_turned_off_from_environment(run, tmp_path):
    """撤回第一步：環境明寫 0，排程入口唔准蓋返做 1。"""
    plane = tmp_path / "repo/.agents/skills/shared_wong_choi/control_plane.py"
    plane.write_text("import json, os\nprint('PLANE' + json.dumps(os.environ.get('WC_AU_MODEL_BLEND_LIVE')))\n")
    assert run("morning", extra={"WC_AU_MODEL_BLEND_LIVE": "0"})[1] == "0"
