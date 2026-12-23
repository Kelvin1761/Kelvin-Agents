"""已開跑場次唔再令 run 變「部分完成」（I99）。"""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S
from odds_quality import split_unopened_markets


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "2026-12-23 Wangaratta Race 1-4"
    path.mkdir()
    now = time.time()
    (path / S.RACE_START_TIMES_FILE).write_text(json.dumps(
        {"races": {"1": now - 3600, "2": now + 3600, "3": now + 7200}, "abandoned": [4]}))
    return path


def history(folder, races):
    (folder / S.ODDS_HISTORY).write_text(json.dumps(races))


def test_only_obtainable_races_without_a_new_snapshot_count(folder):
    price = {"1": ["2.0", "1.2"]}
    history(folder, {"2": {"a|morning-refresh": price}, "3": {"a|morning-refresh": price}})
    before = S._odds_stamps(folder)
    assert S.unpriced_open_races(folder, [1, 2, 3, 4], before) == [2, 3]      # 上一次影嘅唔算今次有價
    history(folder, {"2": {"a|morning-refresh": price, "b|morning-refresh": price}, "3": {"a|morning-refresh": price}})
    assert S.unpriced_open_races(folder, [1, 2, 3, 4], before) == [3]


def test_unknown_or_delayed_start_still_requires_a_price(folder):
    now = time.time()
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({"races": {"1": now - 300, "2": now - 900}}))
    assert S.unpriced_open_races(folder, [1, 2, 3], {}) == [1, 3]             # 啱過 5 分鐘可能延遲；R3 冇時間
    (folder / S.RACE_START_TIMES_FILE).unlink()
    assert S.unpriced_open_races(folder, [1, 2], {}) == [1, 2]


def payload():
    def race(n, priced):
        return {"race_number": n, "horses": [
            {"market_win_odds": 3.0 if i < priced else None, "market_place_odds": 1.5 if i < priced else None} for i in range(6)]}
    return {"meetings": [{"region": "AU", "date": "2026-12-23", "venue": "Wangaratta"}],
            "races": {"2026-12-23|Wangaratta": {"races_by_analyst": {"auto": [race(1, 4), race(2, 4), race(3, 6)]}}}}


def test_dashboard_check_ignores_started_races_only(folder, monkeypatch):
    monkeypatch.setattr(S, "find_meeting_dir", lambda day, venue: folder)
    assert len(split_unopened_markets(payload())[0]) == 2
    issues = split_unopened_markets(payload(), started=S.dashboard_odds_unobtainable)[0]
    assert len(issues) == 1 and "R2" in issues[0]
    monkeypatch.setattr(S, "find_meeting_dir", lambda day, venue: None)      # 搵唔到場次 = 照舊報
    assert len(split_unopened_markets(payload(), started=S.dashboard_odds_unobtainable)[0]) == 2
