"""健康.sh: Python crashes (exit 1) must count as note_bad, never warn."""
from pathlib import Path
import re
import subprocess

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


@pytest.mark.parametrize("code,line,want", [(1, "", "BAD"), (1, "ok\told", "BAD"), (0, "", "BAD"),
                                           (0, "ok\tlabel", "OK"), (0, "warn\tlag", "WARN")])
def test_classifier_failure_is_visible_without_launchd(code, line, want):
    text = SCRIPT.read_text()
    start = text.index("    # 系統升級第 4 項")
    block = text[start:text.index("\n  fi\ndone", start)]
    shell = """
ok() { echo OK; }
warn() { echo WARN; }
note_bad() { echo BAD; }
fake_python() { printf '%s' "$line"; return "$code"; }
PY=fake_python
short=label
st=0
for job in label; do
""" + block + "\ndone"
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True, check=True,
                            env={"code": str(code), "line": line, "PATH": "/bin:/usr/bin"})
    assert result.stdout.strip() == want
