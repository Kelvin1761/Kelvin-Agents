"""I610：orchestrator --game 只准 canonical 完整 tag 完全相符；合成資料，冇網絡。"""
from __future__ import annotations

import sys
from pathlib import Path

NBA = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(NBA))
import nba_orchestrator as o  # noqa: E402

GAMES = [{"tag": "BOS_SAC"}, {"tag": "BOS_SAS"}, {"tag": "CHI_WAS"}]


def test_alias_tag_does_not_pick_near_miss():
    assert o.select_requested_game(GAMES, "BOS_SA") == [{"tag": "BOS_SAS"}]
    assert o.select_requested_game([{"tag": "BOS_SAC"}], "BOS_SA") == []


def test_separators_and_alias_normalised():
    assert o.select_requested_game(GAMES, "chi @ wsh") == [{"tag": "CHI_WAS"}]


def test_reversed_or_partial_tag_rejected():
    assert o.select_requested_game(GAMES, "WAS_CHI") == []
    assert o.select_requested_game(GAMES, "BOS") == []
    assert o.select_requested_game(GAMES, "BOS_SAC_X") == []
