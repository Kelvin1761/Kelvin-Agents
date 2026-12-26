"""健康.sh: Python crashes (exit 1) must count as note_bad, never warn."""
import json
from pathlib import Path
import re
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "健康.sh"


def _dispatch_block(text: str, marker: str) -> str:
    match = re.search(rf'case "\${marker}" in\n.*?\n[ \t]*esac', text, re.S)
    assert match, f"missing case block for {marker}"
    return match.group(0)


def _run_case(block: str, marker: str, rc: int) -> str:
    shell = "\n".join([
        "ok() { echo OK; }",
        "warn() { echo WARN; }",
        "note_bad() { echo BAD; }",
        f"{marker}={rc}",
        block,
    ])
    proc = subprocess.run(["bash", "-c", shell], capture_output=True, text=True, check=True)
    return proc.stdout.strip()


@pytest.mark.parametrize("marker,expected", [
    ("FB_RC", {0: "OK", 1: "BAD", 2: "BAD", 10: "WARN", 20: "BAD", 137: "BAD"}),
    ("OFF_RC", {0: "", 1: "BAD", 2: "BAD", 10: "WARN", 20: "BAD", 137: "BAD"}),
])
def test_health_script_treats_python_crash_as_note_bad(marker, expected):
    block = _dispatch_block(SCRIPT.read_text(encoding="utf-8"), marker)
    for rc, want in expected.items():
        assert _run_case(block, marker, rc) == want, f"{marker} rc={rc}"


@pytest.mark.parametrize("label,body", [
    ("PYFB", re.compile(r'<<\'PYFB\'\n(.*?)\nPYFB', re.S)),
    ("PYOFF", re.compile(r'<<\'PYOFF\'\n(.*?)\nPYOFF', re.S)),
])
def test_health_script_python_snippets_avoid_exit_code_1(label, body):
    match = body.search(SCRIPT.read_text(encoding="utf-8"))
    assert match, f"missing heredoc {label}"
    assert "SystemExit(1)" not in match.group(1)


@pytest.mark.parametrize("extra,rc,mark", [
    ({"last_drill_ok": True, "drill_overdue": False}, 0, "✅ 還原演練"),
    ({"last_drill_ok": True, "drill_overdue": True}, 10, "未做過"),
    ({"last_drill_ok": False, "drill_overdue": False}, 10, "失敗"),
])
def test_overdue_restore_drill_is_not_green(extra, rc, mark):
    body = re.search(r"<<'PYOFF'\n(.*?)\nPYOFF", SCRIPT.read_text(encoding="utf-8"), re.S).group(1)
    status = {"configured": True, "fresh": True, "last_drill_at": "2026-12-12T18:23:00+00:00"} | extra
    proc = subprocess.run([sys.executable, "-", json.dumps(status)], input=body, capture_output=True, text=True)
    assert proc.returncode == rc and mark in proc.stdout, proc.stdout + proc.stderr
