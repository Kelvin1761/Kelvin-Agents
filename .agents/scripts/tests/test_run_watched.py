import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import run_watched as rw


def go(cmd, stall=2, expect=()):
    return rw.run(cmd, stall, list(expect), poll=0.2)


def test_waiting_for_input_cannot_hang(tmp_path):
    """12-23 真事：`cat > 檔` 一直等輸入，近一個鐘冇人知。"""
    assert go(["bash", "-c", f"cat > {tmp_path}/x; echo done"]) == 0


def test_silent_idle_process_is_stopped():
    assert go(["sleep", "60"], stall=1) == 124


def test_busy_but_silent_process_is_kept():
    code = "import time\nt=time.time()\nwhile time.time()-t<4: pass"
    assert go([sys.executable, "-c", code], stall=2) == 0


def test_failure_code_and_output_pass_through(capfdbinary):
    assert go(["bash", "-c", "echo hello; exit 7"]) == 7
    assert b"hello" in capfdbinary.readouterr().out


def test_success_without_fresh_output_is_failure(tmp_path):
    out = tmp_path / "o"
    assert go(["true"], expect=[str(out)]) == 3
    assert go(["bash", "-c", f"echo 1 > {out}"], expect=[str(out)]) == 0
