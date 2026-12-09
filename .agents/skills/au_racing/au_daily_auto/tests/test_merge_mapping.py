#!/usr/bin/env python3
"""對應表要並集合併，唔可以還原。

2026-08-12：自動更新步驟為咗令 fast-forward 過得到，喺 merge 之前做
`git checkout -- sb_archive_meeting_ids.json`。個檔係「已追蹤 + 每次 run 寫入」
嘅組合，所以呢個還原**每次 run 開頭都抹走上一次 run 寫入嘅 meeting ID**。
補跑辛苦抽返嘅五個場次，10:00 一開就冇咗對應表，覆核全部報 refresh_deferred，
退出馬同場地變化一個都覆核唔到。

當時我寫嘅註解係「掉咗唔會錯，只係要再 derive 一次」—— 錯。覆盤路徑會重新推導，
覆核路徑唔會，佢直接放棄。
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import merge_mapping as M  # noqa: E402


class MergeMappingTests(unittest.TestCase):
    def test_the_runner_checks_branch_relationship_before_touching_the_file(self):
        runner = (Path(M.__file__).parent / "run_au_daily_schedule.sh").read_text()
        self.assertIn("merge_mapping.py", runner)
        self.assertIn('--migrate "$MAP_SEED" "$MAPPING"', runner)
        self.assertNotIn('git checkout --quiet -- "$MAPPING"', runner)
        self.assertNotIn('cp "$MAP_BAK" "$MAPPING"', runner)



if __name__ == "__main__":
    unittest.main()
