"""EXP-20261231-02 洩漏核對（真數據，本機）：將截止日當日及之後所有球員數字（分鐘以外）亂洗，重計；截止日或之前嘅行要一格都唔變。
python -I leak.py --player <hoopR>/player --team <hoopR>/team --year 2026 --cut 2026-02-05
正選旗唔郁（已知正選組本身就係今場資料，只報）；分鐘唔郁係因為 MIN > 0 決定邊個入樣本。"""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))          # -I 唔會自動加腳本資料夾
import build  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument('--player', required=True)
    ap.add_argument('--team', required=True)
    ap.add_argument('--year', type=int, required=True)
    ap.add_argument('--cut', required=True)
    a = ap.parse_args(argv)
    box, _ = build.load(a.player, a.team, a.year)
    full = build.features(box, a.year)
    late = box.date >= a.cut
    rng = np.random.default_rng(20261231)
    mixed = box.copy()
    for c in [c for c in build.NUM if c != 'MIN']:
        mixed.loc[late, c] = rng.permutation(mixed.loc[late, c].to_numpy())
    mixed['bad'] = box.bad                                       # 得分核對結果照用原本，唔好因亂洗而改歷史範圍
    again = build.features(mixed, a.year)
    x = full[full.date <= a.cut].reset_index(drop=True)
    y = again[again.date <= a.cut].reset_index(drop=True)
    pd.testing.assert_frame_equal(x, y)
    after = full.date > a.cut
    moved = int((~np.isclose(full.loc[after, build.ALL_COLS].to_numpy(float), again.loc[after, build.ALL_COLS].to_numpy(float))).any(1).sum())
    print(f'截止 {a.cut}：之前同當日 {len(x)} 行、{len(build.ALL_COLS)} 欄一格都冇變；之後 {int(after.sum())} 行有 {moved} 行變（應該大部分變）')


if __name__ == '__main__':
    main()
