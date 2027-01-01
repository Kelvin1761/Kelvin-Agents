"""頭馬追蹤：首選來自最後一份 immutable 賽前快照，熱門來自官方最終獨贏派彩。"""
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_win_tracking as tracking  # noqa: E402


def _meeting(root: Path, name: str, ranks: dict, board: list) -> Path:
    meeting = root / name
    snap = meeting / "Prediction_Snapshots" / "20261111T100000+1100"
    snap.mkdir(parents=True)
    logic = {"horses": {str(n): {"horse_name": f"Horse{n}", "python_auto": {"rank": r}} for n, r in ranks.items()}}
    path = snap / "Race_1_Logic.json"
    path.write_text(json.dumps(logic), encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (snap / "manifest.json").write_text(json.dumps({
        "immutable_prediction_snapshot": True, "created_at": f"{name[:10]}T10:00:00+08:00",
        "files": [{"name": "Race_1_Logic.json", "sha256": digest}]}), encoding="utf-8")
    (meeting / "Race 1 排位表.md").write_text("時間: 18:30\n", encoding="utf-8")
    results = {"1": {"results": [{"horse_no": str(n), "horse_name": f"Horse{n}", "pos": str(p), "win_odds": str(o)} for n, p, o in board]}}
    (meeting / f"{name}_全日賽果.json").write_text(json.dumps(results, ensure_ascii=False), encoding="utf-8")
    return meeting


def test_top_pick_and_favourite_are_scored_separately(tmp_path):
    _meeting(tmp_path, "2026-11-11_HappyValley", {3: 1, 7: 2, 1: 3, 2: 4},
             [(7, 1, 2.1), (3, 2, 6.0), (1, 3, 9.0), (2, 4, 15.0)])
    rows = tracking.collect(tmp_path, date(2026, 11, 11))
    assert rows == [{"meeting": "2026-11-11_HappyValley", "race": 1, "top_won": False, "top_placed": True,
                     "fav_won": True, "fav_placed": True, "same_pick": False}]
    text = tracking.section(tmp_path, date(2026, 11, 11))
    assert "首選頭馬 0.0% vs 熱門 100.0%" in text and "1 場" in text


def test_meetings_before_start_and_without_snapshot_are_skipped(tmp_path):
    _meeting(tmp_path, "2026-11-08_ShaTin", {1: 1, 2: 2, 3: 3, 4: 4},
             [(1, 1, 2.0), (2, 2, 3.0), (3, 3, 4.0), (4, 4, 5.0)])
    (tmp_path / "2026-11-15_ShaTin").mkdir()
    assert tracking.collect(tmp_path, date(2026, 11, 11)) == []
    assert "未有完成場次" in tracking.section(tmp_path, date(2026, 11, 11))


def test_dead_heat_winner_counted(tmp_path):
    meeting = _meeting(tmp_path, '2026-11-12_ShaTin', {2: 1, 1: 2, 3: 3, 4: 4},
                       [(1, '1 平頭馬', 3), (2, '1 平頭馬', 2), (3, 3, 4), (4, 4, 5)])
    assert tracking.race_rows(meeting)[0]['top_won']


def test_reused_number_rejected(tmp_path):
    meeting = _meeting(tmp_path, '2026-11-12_ShaTin', {1: 1, 2: 2, 3: 3, 4: 4},
                       [(1, 1, 2), (2, 2, 3), (3, 3, 4), (4, 4, 5)])
    path = next(meeting.glob('*全日賽果.json'))
    result = json.loads(path.read_text())
    result['1']['results'][0]['horse_name'] = 'Reserve'
    path.write_text(json.dumps(result))
    assert tracking.race_rows(meeting) == []


def test_missing_winner_does_not_count(tmp_path):
    meeting = _meeting(tmp_path, '2026-11-12_ShaTin', {n: n for n in range(1, 6)},
                       [(1, '2 平頭馬', 2), (2, '2 平頭馬', 3), (3, 4, 4), (4, 5, 5), (5, 6, 6)])
    assert tracking.race_rows(meeting) == []


@pytest.mark.parametrize('status,top,expected', [
    ('PU', 1, (False, False, True)), ('ur', 2, (True, False, False)), ('DISQ', 2, (True, False, False)),
    ('WV', 1, None), ('unknown', 1, None), ('---', 1, None),
])
def test_unplaced_starter_keeps_its_market_price(tmp_path, status, top, expected):
    ranks = {1: 1 if top == 1 else 2, 2: 2 if top == 1 else 1, 3: 3, 4: 4, 5: 5}
    meeting = _meeting(tmp_path, '2026-11-12_ShaTin', ranks,
                       [(1, status, 1.5), (2, 1, 2), (3, 2, 4), (4, 3, 5), (5, 4, 6)])
    rows = tracking.race_rows(meeting)
    if expected is None:
        assert not rows
    else:
        row, = rows
        assert (row['top_won'], row['fav_placed'], row['same_pick']) == expected
        assert row['top_placed'] == row['top_won'] and not row['fav_won']
        assert tracking.race_rows(meeting) == rows


def test_nonfinisher_does_not_replace_one_of_four_required_finishers(tmp_path):
    meeting = _meeting(tmp_path, '2026-11-12_ShaTin', {n: n for n in range(1, 5)},
                       [(1, 1, 2), (2, 2, 3), (3, 3, 4), (4, 'PU', 1.5)])
    assert tracking.race_rows(meeting) == []


@pytest.mark.parametrize('odds', [None, '---', 'NaN', 'Infinity', 0, -1])
def test_nonfinishing_top_without_a_usable_price_is_not_newly_counted(tmp_path, odds):
    meeting = _meeting(tmp_path, '2026-11-12_ShaTin', {n: n for n in range(1, 6)},
                       [(1, 'PU', odds), (2, 1, 2), (3, 2, 4), (4, 3, 5), (5, 4, 6)])
    assert tracking.race_rows(meeting) == []
