"""Forward evaluate 要喺 tracker 冇預先加 shared_wong_choi 路徑時都行到（Astra 12-17 審計：生產 ModuleNotFoundError）。"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[5]
DAILY = ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto'


@pytest.mark.parametrize('module', ['hkjc_benter_forward', 'hkjc_benter_place_forward'])
def test_evaluate_runs_in_fresh_interpreter(module, tmp_path):
    code = (f"import sys; sys.path[:0] = [{str(DAILY)!r}, {str(ROOT)!r}]\n"
            f"import {module} as f\n"
            f"print(f.evaluate({str(tmp_path)!r})['count'])\n")
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, cwd=tmp_path, timeout=120)
    assert out.returncode == 0, out.stderr[-2000:]
    assert out.stdout.strip().endswith('0')
