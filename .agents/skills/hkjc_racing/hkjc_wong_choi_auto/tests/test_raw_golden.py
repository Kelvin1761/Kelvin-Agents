"""由排位表原文行到細項分嘅凍結樣本（I203）。獨立程序跑，免得同其他測試共用已載入嘅資料根。"""
import os
import subprocess
import sys
from pathlib import Path


def test_raw_golden():
    script = Path(__file__).with_name("golden") / "raw_golden.py"
    done = subprocess.run([sys.executable, str(script)], capture_output=True, encoding="utf-8",
                          env={**os.environ, "PYTHONIOENCODING": "utf-8"}, timeout=300)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-4000:]
