"""Exercise the real shell driver with cheap stand-in suites."""
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pytest


@pytest.mark.parametrize("fail", [False, True])
def test_test_driver_honours_custom_scratch_isolates_suites_and_retains_failures(tmp_path, fail):
    root = tmp_path / "repo"
    heavy = root / ".agents/skills/shared_wong_choi/tests"
    heavy.mkdir(parents=True)
    (heavy / "test_research_prediction_pages.py").write_text("")
    (root / "tennis-wong-choi").mkdir()
    source = Path(__file__).resolve().parents[4] / "run_tests.sh"
    shutil.copy2(source, root / "run_tests.sh")
    scratch = tmp_path / "external scratch"
    scratch.mkdir()
    log = tmp_path / "arguments.jsonl"
    interpreter = tmp_path / "python-stub"
    interpreter.write_text(
        '#!/usr/bin/env python3\nimport json,os,sys\n'
        'with open(os.environ["DRIVER_LOG"],"a") as f: f.write(json.dumps(sys.argv[1:])+"\\n")\n'
        'sys.exit(int(os.environ["DRIVER_FAIL"]))\n')
    interpreter.chmod(0o755)
    result = subprocess.run(["bash", "run_tests.sh"], cwd=root, capture_output=True, text=True,
                            env={**os.environ, "PYTHON_BIN": str(interpreter),
                                 "WC_TEST_TMPDIR": str(scratch), "TMPDIR": str(tmp_path / "unused"),
                                 "DRIVER_LOG": str(log), "DRIVER_FAIL": "1" if fail else "0"})
    assert result.returncode == int(fail), result.stdout + result.stderr
    arguments = [json.loads(line) for line in log.read_text().splitlines()]
    bases = [Path(next(a.split("=", 1)[1] for a in row if a.startswith("--basetemp=")))
             for row in arguments]
    assert len(bases) >= 15 and len(set(bases)) == len(bases)
    assert all(path.parent.parent == scratch for path in bases)
    assert len({path.parent for path in bases}) == 1
    assert bases[0].parent.exists() is fail
    assert "retained" in result.stdout if fail else "All suites passed" in result.stdout


def _driver(tmp_path, body, match="test_research_x.py"):
    root = tmp_path / "repo"
    heavy = root / ".agents/skills/shared_wong_choi/tests"
    heavy.mkdir(parents=True)
    (heavy / "test_research_x.py").write_text("")
    (root / "tennis-wong-choi").mkdir()
    shutil.copy2(Path(__file__).resolve().parents[4] / "run_tests.sh", root / "run_tests.sh")
    stub = tmp_path / "python-stub"
    stub.write_text("#!/bin/sh\ncase \"$*\" in *" + match + "*) " + body + ";; esac\nexit 0\n")
    stub.chmod(0o755)
    return subprocess.Popen(["bash", "run_tests.sh"], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env={**os.environ, "PYTHON_BIN": str(stub), "WC_TEST_TMPDIR": str(tmp_path), "WC_TESTS_SERIAL": ""})


def test_background_heavy_failure_fails_the_gate_and_shows_its_output(tmp_path):
    process = _driver(tmp_path, "echo heavy-said-this; exit 1")
    out, _ = process.communicate(timeout=60)
    assert process.returncode == 1
    assert "heavy-said-this" in out and "FAIL  Shared Wong Choi (heavy)" in out and "1 suite(s) failed" in out


def test_interrupt_retains_artifacts_before_any_suite_finishes(tmp_path):
    marker = tmp_path / "suite.pid"
    process = _driver(tmp_path, f'echo $$ > "{marker}"; exec sleep 60', "au_wong_choi_auto/tests")
    deadline = time.monotonic() + 30
    while not marker.exists():
        assert time.monotonic() < deadline
        time.sleep(.05)
    process.terminate()
    out, _ = process.communicate(timeout=20)
    assert process.returncode == 143
    assert "Failed test artifacts retained:" in out
    assert list(tmp_path.glob("wct.*/heavy.log"))


@pytest.mark.parametrize("match, body", [
    ("test_research_x.py", 'echo $$ > "{m}"; exec sleep 60'),                                      # 背景重型
    ("au_wong_choi_auto/tests", 'echo $$ > "{m}"; exec sleep 60'),                                 # 前景卡住
    ("au_wong_choi_auto/tests", "trap '' TERM; echo $$ > \"{m}\"; while :; do sleep 1; done"),     # 唔理 TERM
])
def test_stopping_the_driver_stops_every_suite(tmp_path, match, body):
    marker = tmp_path / "suite.pid"
    process = _driver(tmp_path, body.replace("{m}", str(marker)), match)
    deadline = time.monotonic() + 30
    while not (marker.exists() and marker.read_text().strip()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    child = int(marker.read_text())
    process.terminate()
    process.communicate(timeout=20)
    assert process.returncode == 143
    while time.monotonic() < deadline + 10:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    raise AssertionError("suite survived")


@pytest.mark.parametrize("serial", ["", "1"])
def test_missing_heavy_files_fail_the_gate_instead_of_running_a_subset(tmp_path, serial):
    root = tmp_path / "repo"
    (root / ".agents/skills/shared_wong_choi/tests").mkdir(parents=True)   # 目錄喺度，但冇 heavy 檔
    (root / "tennis-wong-choi").mkdir()
    shutil.copy2(Path(__file__).resolve().parents[4] / "run_tests.sh", root / "run_tests.sh")
    stub = tmp_path / "python-stub"
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    result = subprocess.run(["bash", "run_tests.sh"], cwd=root, capture_output=True, text=True, timeout=60,
                            env={**os.environ, "PYTHON_BIN": str(stub), "WC_TEST_TMPDIR": str(tmp_path),
                                 "WC_TESTS_SERIAL": serial})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "FAIL  Shared Wong Choi (heavy)" in result.stdout


REPO = Path(__file__).resolve().parents[4]
NODEID_PLUGIN = '''
import json, os, uuid
def pytest_collection_finish(session):
    path = os.path.join(os.environ["WC_NODEID_LOG"], uuid.uuid4().hex + ".json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump({"rootdir": str(session.config.rootpath),
                   "args": list(session.config.invocation_params.args),
                   "ids": [item.nodeid for item in session.items]}, handle)
'''
# 真 pytest 收集；heavy 判斷一律答 run，--record-pass 唔轉交（唔可以寫真 heavy 通過紀錄）。
NODEID_PYTHON = '''
import os, sys
args = sys.argv[1:]
if args[:2] != ["-m", "pytest"]:
    if "--record-pass" not in args:
        print("run：node ID 對比")
    sys.exit(0)
env = dict(os.environ)
env["PYTHONPATH"] = os.pathsep.join(p for p in (env["WC_NODEID_PLUGIN_DIR"], env.get("PYTHONPATH")) if p)
python = env["WC_NODEID_PYTHON"]
os.execve(python, [python, *args, "--collect-only", "-p", "wc_nodeid_dump"], env)
'''


def _run_collection(command, *, cwd, env, timeout):
    def terminate(signum, _frame):
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, terminate)
    try:
        process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   text=True, env=env, start_new_session=True)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.communicate()
            raise
        return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_collection_timeout_kills_descendants(tmp_path):
    marker = tmp_path / 'survived'
    ready = tmp_path / 'ready'
    child = ('import pathlib,time,sys; pathlib.Path(sys.argv[1]).write_text("ready"); '
             'time.sleep(6); pathlib.Path(sys.argv[2]).write_text("alive")')
    script = ('import subprocess,sys,time; '
              f'subprocess.Popen([sys.executable,"-c",{child!r},sys.argv[1],sys.argv[2]]); '
              'time.sleep(60)')
    with pytest.raises(subprocess.TimeoutExpired):
        _run_collection([sys.executable, '-c', script, str(ready), str(marker)], cwd=tmp_path,
                        env=os.environ.copy(), timeout=3)
    assert ready.exists(), "collection descendant did not start"
    time.sleep(4)
    assert not marker.exists()


def test_collection_outer_term_kills_descendants(tmp_path):
    ready = tmp_path / "ready"
    marker = tmp_path / "survived"
    module = Path(__file__).resolve()
    child = ('import pathlib,sys,time; pathlib.Path(sys.argv[1]).write_text("ready"); '
             'time.sleep(3); pathlib.Path(sys.argv[2]).write_text("alive")')
    collection = ('import subprocess,sys,time; '
                  'subprocess.Popen([sys.executable,"-c",sys.argv[1],sys.argv[2],sys.argv[3]]); '
                  'time.sleep(60)')
    runner = ('import os,runpy,sys; m=runpy.run_path(sys.argv[1]); '
              'm["_run_collection"]([sys.executable,"-c",sys.argv[2],sys.argv[3],sys.argv[4],sys.argv[5]], '
              'cwd=sys.argv[6],env=os.environ.copy(),timeout=60)')
    process = subprocess.Popen([sys.executable, "-c", runner, str(module), collection, child,
                                str(ready), str(marker), str(tmp_path)], start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not ready.exists():
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(0.05)
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=10)
        time.sleep(3.5)
        assert not marker.exists(), "collection descendant survived external termination"
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()

def _collected(tmp_path, name, command, extra_env):
    tools = tmp_path / "tools"
    if not tools.exists():
        tools.mkdir()
        (tools / "wc_nodeid_dump.py").write_text(NODEID_PLUGIN)
        (tools / "wc_nodeid_python.py").write_text(NODEID_PYTHON)
        (tools / "python").write_text(f'#!/bin/sh\nexec "{sys.executable}" "{tools / "wc_nodeid_python.py"}" "$@"\n')
        (tools / "node").write_text("#!/bin/sh\nexit 0\n")   # Node 測試唔喺呢個對比範圍
        for tool in ("python", "node"):
            (tools / tool).chmod(0o755)
    log, scratch = tmp_path / name, tmp_path / f"{name}-tmp"
    log.mkdir()
    scratch.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in {"WC_TESTS_SERIAL", "WC_TESTS_PROFILE", "PYTEST_ADDOPTS"}}
    env.update({"PYTHON_BIN": str(tools / "python"), "WC_TEST_TMPDIR": str(scratch), "WC_NODEID_LOG": str(log),
                "WC_NODEID_PYTHON": sys.executable, "WC_NODEID_PLUGIN_DIR": str(tools),
                "PATH": f"{tools}{os.pathsep}{os.environ.get('PATH', '')}", **extra_env})
    result = _run_collection(command, cwd=REPO, env=env, timeout=1200)
    assert result.returncode == 0, result.stdout[-6000:] + result.stderr[-6000:]
    return [json.loads(path.read_text(encoding="utf-8")) for path in log.glob("*.json")]


def test_runner_collects_the_same_pytest_node_ids_as_baseline(tmp_path):
    ref = os.environ.get("WC_RUNNER_BASELINE_REF", "main")
    shown = subprocess.run(["git", "show", f"{ref}:run_tests.sh"], cwd=REPO, capture_output=True, text=True)
    if shown.returncode != 0:
        pytest.skip(f"冇 {ref} 版 run_tests.sh 做基準：{shown.stderr.strip()}")
    if shown.stdout == (REPO / "run_tests.sh").read_text(encoding="utf-8"):
        pytest.skip(f"run_tests.sh 同 {ref} 一樣，前後收集必然相同")
    # 舊版用 bash -c 跑，$0 指返 repo 根，佢 cd 落去同新版一樣。
    before = _collected(tmp_path, "before", ["bash", "-c", shown.stdout, str(REPO / "run_tests.sh")], {})
    after = _collected(tmp_path, "after", ["bash", "run_tests.sh"], {"WC_TESTS_PROFILE": "1"})

    def multiset(rows):
        return Counter(f"{row['rootdir']}::{node}" for row in rows for node in row["ids"])
    old, new = multiset(before), multiset(after)
    assert len(before) == len(after) and sum(old.values()) > 0
    assert not (old - new) and not (new - old), {"漏咗": sorted(old - new)[:20], "多咗": sorted(new - old)[:20]}
    assert all("--durations=0" in row["args"] and "--durations-min=0" in row["args"] for row in after)
