"""run_au_daily_schedule.sh：晚間兩班斷網等耐啲，而且日期喺開工嗰刻釘死。"""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import au_daily_schedule as S  # noqa: E402

RUNNER = Path(__file__).resolve().parents[1] / "run_au_daily_schedule.sh"
READINESS = RUNNER.parents[2] / "shared_wong_choi/network_readiness.py"
STUB = "import json, sys\nprint({tag!r} + json.dumps(sys.argv[1:]))\nraise SystemExit({code})\n"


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

    def _run(*args, network_code=0, day="2026-12-25", hour="22"):
        (shared / "network_readiness.py").write_text(STUB.format(tag="NET", code=network_code))
        date = fakebin / "date"
        date.write_text(f"#!/bin/sh\n[ \"$TZ\" = Australia/Sydney ] || exit 9\ncase \"$1\" in *%H*) echo {day} {hour};; *) echo {day};; esac\n")
        date.chmod(0o755)
        env = {"HOME": str(tmp_path / "home"), "PATH": os.environ["PATH"],
               "WC_AU_NO_SELF_UPDATE": "1", "WONGCHOI_AU_DATA_ROOT": str(tmp_path)}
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
    assert net[2] == "--waiting-record" and f"/au_daily_auto/logs/waiting-{mode}-" in net[3]
    assert net[4] == "--waiting-pid" and net[6:10] == ["--mode", mode, "--review-day", "2026-12-25"]
    assert plane == ["--domain", "au", "--mode", mode, "--date", "2026-12-25"]


@pytest.mark.parametrize("mode", ["evening-analyse", "evening"])
def test_catch_up_after_midnight_belongs_to_the_previous_evening(run, mode):
    """瞓過午夜先補開：計 26 號嗰班；27 號當晚正式嗰班係另一個身份，唔會撞。"""
    net, plane = run(mode, day="2026-12-27", hour="00")
    assert plane[4:] == ["--date", "2026-12-26"]
    assert net[net.index("--review-day") + 1] == "2026-12-26"
    assert run(mode, day="2026-12-27", hour="22")[1][4:] == ["--date", "2026-12-27"]
    # 人手指定日期、或者自己畀 slot（Telegram 補跑）照舊
    assert run(mode, "--today", "2026-12-27", day="2026-12-27", hour="00")[1][-2:] == ["--today", "2026-12-27"]
    assert run(mode, "--slot", "telegram-retry", day="2026-12-27", hour="00")[1][4:6] == ["--date", "2026-12-27"]


def test_midnight_catch_up_does_not_block_the_real_night_run(run, tmp_path, monkeypatch, capsys):
    """用 wrapper 真係交出嚟嘅參數跑 control plane：補跑成功之後，27 日 22:30 正式夜更唔可以 duplicate_skipped。"""
    sys.path.insert(0, str(READINESS.parents[1]))
    from shared_wong_choi import control_plane as M
    from shared_wong_choi.au_adapter import AUAdapter
    ran = []

    def runner(command):
        ran.append(command[command.index("--today") + 1])
        return subprocess.CompletedProcess(command, 0, stdout='{"status": "ok"}', stderr="")
    monkeypatch.setattr(M, "create_adapter", lambda d, root, state: AUAdapter(root, state, runner=runner))
    for hour in ("00", "22"):
        plane = run("evening", day="2026-12-27", hour=hour)[1]
        assert M.main([*plane, "--state-root", str(tmp_path / "state")], repo_root=READINESS.parents[3]) == 0
        assert json.loads(capsys.readouterr().out)["status"] == "ok"
    assert ran == ["2026-12-26", "2026-12-27"]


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
    """第一段短等（未到長等）就要有記錄。"""
    return subprocess.Popen(
        [sys.executable, str(READINESS), "--host", "offline.invalid", "--delays", "0,60",
         "--waiting-record", str(tmp_path / "waiting-evening-1.json"), "--mode", "evening",
         "--review-day", "2026-12-25"], **kwargs)


def test_killed_while_waiting_is_found_but_a_live_wait_is_not(tmp_path):
    proc = _wait(tmp_path)
    try:
        deadline = time.time() + 20
        while not (records := list(tmp_path.glob("waiting-evening-*.json"))) and time.time() < deadline:
            time.sleep(0.1)
        assert records, "一開工就應該有記錄"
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


def test_record_outlives_the_wait_until_the_run_log_exists(tmp_path, monkeypatch, capsys):
    """網絡好返之後仲要更新、等鎖：run log 落碟先可以刪記錄；同一個 pid 變咗 control plane 都要認得係生存。"""
    record = tmp_path / "waiting-evening-1.json"
    host = subprocess.Popen(["/bin/sh", "-c", "sleep 60; :", "control_plane.py --domain au --mode evening"])
    try:
        done = subprocess.run([sys.executable, str(READINESS), "--host", "localhost", "--delays", "0",
                               "--waiting-record", str(record), "--waiting-pid", str(host.pid),
                               "--mode", "evening", "--review-day", "2026-12-25"])
        assert done.returncode == 0 and record.exists()
        later = datetime.now().astimezone() + timedelta(seconds=2)
        assert S.find_killed_evening_run(later, log_dir=tmp_path) is None
    finally:
        host.kill()
        host.wait()
    assert S.find_killed_evening_run(later, log_dir=tmp_path)[0] == record

    seen = []
    monkeypatch.setenv("WC_WAITING_RECORD", str(record))
    monkeypatch.setattr(S, "LOG_DIR", tmp_path)
    monkeypatch.setenv("WC_AU_LOCK_WAIT_SECONDS", "0")

    class Lock:
        def __enter__(self):
            seen.append(record.exists())           # 等鎖期間仲喺度
            return True

        def __exit__(self, *exc):
            return False
    monkeypatch.setattr(S, "single_run_lock", lambda **_k: Lock())
    monkeypatch.setattr(S, "check_timezone", lambda _log: seen.append((record.exists(), len(list(tmp_path.glob("run-evening-*.json"))))))
    monkeypatch.setattr(S, "AU_RACING", tmp_path)
    monkeypatch.setattr(S, "check_data_root", lambda _log: False)
    S.main(["--mode", "evening", "--today", "2026-12-25", "--no-notify"])
    assert seen == [True, (False, 1)]
