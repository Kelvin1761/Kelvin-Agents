#!/usr/bin/env python3
"""EXP-20261220-301：一臂 base/cand 評估（v5.2 排名尺＋市場尺 A/B＋gap_change），市場價用 dev bundle 嘅 pit rows（只到 2024-07）。

用法：python3 eval_arm.py <arm_out_dir>   （入面要有 base.jsonl、cand.jsonl；寫 v5.txt、market.json）
"""
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
DATA = Path("/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-1213-fix-20261216/colab/work/data")


def main():
    d = Path(sys.argv[1])
    compare = REPO / ".agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py"
    with (d / "v5.txt").open("w") as f:
        subprocess.run([sys.executable, str(compare), str(d / "base.jsonl"), str(d / "cand.jsonl"), "--window", "dev"],
                       stdout=f, stderr=subprocess.STDOUT, check=True)
    sys.path.insert(0, str(REPO / ".agents/skills/shared_racing/scripts"))
    sys.path.insert(0, str(REPO / ".agents/skills/hkjc_racing/hkjc_reflector/scripts"))
    import pandas as pd
    import hkjc_history_replay_pit as pit
    import market_ruler
    df = pd.read_csv(DATA / "pit_rows_dev.csv.gz", low_memory=False)
    assert str(df["Date"].astype(str).max()) <= "2024-07-31"
    pit.load_all_rows_extended = lambda: df
    market_ruler.main(["--platform", "hkjc", str(d / "base.jsonl"), str(d / "cand.jsonl"), "--window", "dev",
                       "--out", str(d / "market.json")])


if __name__ == "__main__":
    main()
