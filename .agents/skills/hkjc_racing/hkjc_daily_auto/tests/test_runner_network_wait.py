"""run_hkjc_daily_schedule.sh：開工前未揸鎖先等網絡就緒，`live` 每分鐘跑唔等。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

RUNNER = Path(__file__).resolve().parents[1] / "run_hkjc_daily_schedule.sh"
EXPECTED_HOSTS = ["--host", "github.com", "--host", "wongchoi-dashboard.pages.dev", "--host", "racing.hkjc.com"]
TAGS = ("NET", "UPDATE", "PLANE", "SCHED", "LIVE")
STUB = (
    "import json, sys\n"
    "line = {prefix!r} + json.dumps(sys.argv[1:])\n"
    "print(line)\n"
    "with open({order_log!r}, 'a', encoding='utf-8') as fh:\n"
    "    fh.write(line + '\\n')\n"
    "raise SystemExit({code})\n"
)


@pytest.fixture
def run(tmp_path: Path):
    repo = tmp_path / "repo"
    here = repo / ".agents/skills/hkjc_racing/hkjc_daily_auto"
    shared = repo / ".agents/skills/shared_wong_choi"
    scripts = repo / ".agents/scripts"
    order_log = tmp_path / "order.log"
    here.mkdir(parents=True)
    shared.mkdir(parents=True)
    scripts.mkdir(parents=True)
    shutil.copy(RUNNER, here / RUNNER.name)
    for target, tag in (
        (shared / "control_plane.py", "PLANE"),
        (scripts / "wongchoi_self_update.py", "UPDATE"),
        (here / "hkjc_daily_schedule.py", "SCHED"),
        (here / "hkjc_live_results.py", "LIVE"),
    ):
        target.write_text(
            STUB.format(prefix=f"{tag}:", order_log=str(order_log), code=0),
            encoding="utf-8",
        )

    def _run(*args: str, network_code: int = 0) -> tuple[list[tuple[str, list[str]]], str, str]:
        order_log.unlink(missing_ok=True)
        (shared / "network_readiness.py").write_text(
            STUB.format(prefix="NET:", order_log=str(order_log), code=network_code),
            encoding="utf-8",
        )
        env = {
            "HOME": str(tmp_path / "home"),
            "WC_NOTIFY_ENV_FILE": str(tmp_path / "no-notify.env"),
            "WC_TELEGRAM_DISABLE": "1",
            "PATH": os.environ["PATH"],
        }
        done = subprocess.run(
            ["/bin/bash", str(here / RUNNER.name), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert done.returncode == 0, done.stderr
        calls: list[tuple[str, list[str]]] = []
        raw_lines = order_log.read_text(encoding="utf-8").splitlines() if order_log.exists() else []
        for line in raw_lines:
            for tag in TAGS:
                prefix = f"{tag}:"
                if line.startswith(prefix):
                    calls.append((tag, json.loads(line[len(prefix):])))
                    break
        return calls, done.stdout, done.stderr

    return _run


@pytest.mark.parametrize("mode", ["watch", "prerace", "postrace", "lineup", "startup", "recovery"])
def test_control_plane_modes_wait_for_network_before_self_update(run, mode: str) -> None:
    calls, stdout, stderr = run(mode)
    assert [tag for tag, _ in calls] == ["NET", "UPDATE", "PLANE"]
    assert calls[0][1] == EXPECTED_HOSTS
    assert calls[2][1] == ["--domain", "hkjc", "--mode", mode]
    assert "NET:" not in stdout
    assert "NET:" in stderr


@pytest.mark.parametrize("mode", ["weekly", "intraday"])
def test_direct_modes_wait_for_network_before_self_update(run, mode: str) -> None:
    calls, stdout, stderr = run(mode)
    assert [tag for tag, _ in calls] == ["NET", "UPDATE", "SCHED"]
    assert calls[0][1] == EXPECTED_HOSTS
    assert calls[2][1] == ["--mode", mode]
    # 預檢輸出必須留喺 stderr，唔可以污染 launchd-weekly／intraday stdout 新鮮度證據。
    assert "NET:" not in stdout
    assert [line.split(":", 1)[0] for line in stdout.splitlines() if line.strip()] == ["UPDATE", "SCHED"]
    assert "NET:" in stderr


def test_live_mode_skips_network_wait_and_self_update(run) -> None:
    calls, stdout, stderr = run("live", "--once")
    assert calls == [("LIVE", ["--once"])]
    assert "NET:" not in stdout
    assert "NET:" not in stderr


def test_still_offline_warns_and_continues(run) -> None:
    calls, stdout, stderr = run("prerace", network_code=75)
    assert [tag for tag, _ in calls] == ["NET", "UPDATE", "PLANE"]
    assert "NET:" not in stdout
    assert "NET:" in stderr
    assert "網絡 readiness" in stderr
