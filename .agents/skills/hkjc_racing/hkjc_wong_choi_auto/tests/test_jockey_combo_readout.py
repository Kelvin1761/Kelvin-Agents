"""人馬紀錄顯示唔可以張冠李戴（2026-12-01：鋼鐵安防換上紀仁安，讀數寫咗黃寶妮嘅 4 仗）。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
AUTO = ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
sys.path.insert(0, str(AUTO))

from hkjc_racing_engine.engine_core import RacingEngine  # noqa: E402

BLOCK = """人馬組合統計 [V5.3 近2季]:**
  今場騎師: {jockey}
  📊 騎師×此馬歷史 (近2季 11 場: 04/02/26 → 11/11/26):
  | 騎師 | 場次 | 勝 | 入Q | 上名 | 平均名次 | 勝率 | 位率 |
  |------|------|---|-----|------|----------|------|------|
  | 黃寶妮 | 4 | 0 | 1 | 1 | 6.8 | 0.0% | 25.0% |
  | 梁家俊 | 4 | 0 | 0 | 0 | 9.8 | 0.0% | 0.0% |
  | 周俊樂 | 1 | 0 | 0 | 1 | 3.0 | 0.0% | 100.0% |
  近6場騎師歷史:
  | # | 日期 | 騎師 | 名次 | 備注 |
  |---|------|------|------|------|
  | 1 | 11/11/26 | 周俊樂 | 3 |  |
  | 2 | 21/10/26 | 黃寶妮 | 9 | ← 換騎 |
"""


def _reason(jockey: str) -> str:
    horse = {"horse_name": "鋼鐵安防", "jockey": jockey, "trainer": "徐雨石",
             "_data": {"jockey_combo_block": BLOCK.format(jockey=jockey)}}
    engine = RacingEngine(horse, {"venue": "跑馬地", "distance": "1200m"})
    rows = engine._data_readout({}, {"race_shape": 60.0, "trainer_signal": 60.0})
    return next(r["reason"] for r in rows if "／" in str(r.get("value", "")) and "徐雨石" in str(r.get("value", "")))


def test_new_jockey_without_record_does_not_borrow_another_jockeys_row() -> None:
    reason = _reason("紀仁安")
    assert "4仗" not in reason and "黃寶妮" not in reason
    assert "首次策騎此駒" in reason


def test_returning_jockey_still_shows_own_record() -> None:
    reason = _reason("黃寶妮")
    assert "4仗0勝1上名" in reason
