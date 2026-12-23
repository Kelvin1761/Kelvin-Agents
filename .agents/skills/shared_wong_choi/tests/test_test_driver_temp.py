"""Exercise the real shell driver with cheap stand-in suites."""
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest


@pytest.mark.parametrize("fail", [False, True])
def test_test_driver_honours_custom_scratch_isolates_suites_and_retains_failures(tmp_path, fail):
    root = tmp_path / "repo"
    root.mkdir()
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
