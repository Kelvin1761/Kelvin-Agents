"""同一日有兩仗（馬場名寫法唔同）時，次序唔可以跟 PYTHONHASHSEED 變（I96）。"""
import os
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
CODE = """
from au_racing_engine import sb_full_time as s
line = "{} R4 2026-01-21 1300m cond:Good $42500 A Rider (3) 57.0kg margin:{}L starters:8 finish:3/8 Winning Time: 1:17.00"
s._run_context = lambda text: {"winning_time": 77.0}
print(s.block_runs("\\n".join(line.format(t, m) for t, m in (("Sandown Hillside", 1), ("First Start Sandown Hillside", 2), ("Moe", 3))), "2026-12-24"))
"""


def test_same_day_runs_have_one_order_for_every_hash_seed():
    seen = {subprocess.run([sys.executable, "-c", CODE], cwd=SCRIPTS, capture_output=True, text=True, check=True,
                           env={**os.environ, "PYTHONHASHSEED": str(seed)}).stdout for seed in range(8)}
    assert len(seen) == 1 and seen.pop().count("2026-01-21") == 3
