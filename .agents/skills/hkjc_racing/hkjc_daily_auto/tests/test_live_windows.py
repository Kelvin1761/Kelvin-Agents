"""Source-time coverage and one-minute jitter, no network."""
from __future__ import annotations

from datetime import datetime, timedelta
from copy import deepcopy
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(ROOT / ".agents/scripts")]
import data_health_daily as health
import hkjc_live_results as live
import hkjc_live_windows as windows
import hkjc_odds_capture as capture

POST = datetime(2026, 12, 20, 13, tzinfo=live.HK)
DAY = POST.date().isoformat()


def meeting(root, second=True):
    folder = root / f"{DAY}_ShaTin"
    folder.mkdir()
    for i in range(1, 3 if second else 2):
        (folder / f"12-20 Race {i} 排位表.md").write_text(
            f"日期: {DAY}\n地點: 沙田\n場次: 第{i}場\n時間: 13:{30*(i-1):02d}\n")
    return folder


def observations(seconds, *, win=True):
    market = ({"pre_race": True, "win_status": "START_SELL", "place_status": "START_SELL",
               "runners": {"1": {"win": 2.3, "place": 1.2}}} if win else {
        k: {"odds": {"01,02": 2.6}, "status": "START_SELL"} for k in ("QIN", "QPL")})
    return [{"captured_at": (POST - timedelta(seconds=s)).isoformat(), "label": "live_t30_R2",
             "races": {"1": deepcopy(market), "2": deepcopy(market)}} for s in seconds]


def check(folder, now):
    records = health.hk_live_price_checks(now.timestamp(), root=folder.parent)
    assert len(records) == 1
    return records[0]


def write(folder, seconds):
    identity = capture.exotic_identity(DAY, "ShaTin", "ST")
    for win, name in ((True, capture.ODDS_HISTORY), (False, capture.EXOTIC_HISTORY)):
        doc = {**identity, "snapshots": observations(seconds, win=win)}
        if win:
            doc["source"] = capture.SOURCE
        if not (folder / "12-20 Race 2 排位表.md").exists():
            for snap in doc["snapshots"]:
                del snap["races"]["2"]
        (folder / name).write_text(json.dumps(doc))


def test_shared_capture_can_cover_two_distinct_windows(tmp_path):
    folder = meeting(tmp_path)
    write(folder, (1800, 697, 323, 95, 95))
    result = check(folder, POST + timedelta(seconds=130))
    stats = result["runtime"]
    assert result["status"] == "warn"
    assert (stats["samples"], stats["matched"]) == (6, 5)
    assert stats["ordinary_missing"] == stats["exotic_missing"] == ["R1/T1"]
    write(folder, (1800, 697, 323, 95, 23))
    assert check(folder, POST + timedelta(seconds=130))["status"] == "ok"
    assert check(folder, POST + timedelta(days=1))["runtime"]["samples"] == 10


def test_future_missing_and_just_open_windows_are_not_alarmable(tmp_path):
    folder = meeting(tmp_path, False)
    assert check(folder, POST - timedelta(minutes=28))["status"] == "ok"
    assert check(folder, POST)["runtime"]["matched"] == 0
    write(folder, (32 * 60, 480, 360, 90, 20))
    assert check(folder, POST - timedelta(seconds=20))["runtime"]["samples"] == 4
    assert check(folder, POST)["status"] == "ok"


@pytest.mark.parametrize("bad", ["venue", "dup", "symlink", "bad_clock", "unlisted", "missing_card"])
def test_bad_evidence_is_never_green(tmp_path, bad):
    folder = meeting(tmp_path)
    write(folder, (1800, 697, 323, 95, 23))
    path = folder / capture.ODDS_HISTORY
    doc = json.loads(path.read_text())
    if bad == "venue":
        doc["venue"] = "HappyValley"
    if bad == "bad_clock":
        doc["snapshots"][0]["captured_at"] = "2026-12-20T12:30:00"
    if bad == "unlisted":
        doc["snapshots"][0]["races"]["3"] = {}
    path.write_text(json.dumps(doc))
    if bad == "dup":
        path.write_text('{"snapshots":[],' + path.read_text()[1:])
    if bad == "symlink":
        path.rename(folder / "wrong")
        path.symlink_to(folder / "wrong")
    if bad == "missing_card":
        (folder / "12-20 Race 2 排位表.md").unlink()
    assert check(folder, POST + timedelta(seconds=130))["status"] == "error"
    assert check(folder, POST - timedelta(hours=1))["status"] == "error"


def test_late_prices_after_start_and_closed_markets_do_not_fill_gaps():
    normal = {"snapshots": observations((700, 319, -1))}
    normal["snapshots"][0]["races"]["1"]["pre_race"] = False
    exotic = {"snapshots": observations((700, 319, -1), win=False)}
    exotic["snapshots"][1]["races"]["1"]["QPL"]["odds"] = {}
    receipt = windows.coverage({1: POST}, normal, exotic, POST + timedelta(seconds=50))
    assert receipt["both"] == 0
    assert receipt["ordinary_missing"] == ["R1/T30", "R1/T10", "R1/T2", "R1/T1"]
    assert receipt["exotic_missing"] == ["R1/T30", "R1/T5", "R1/T2", "R1/T1"]


def test_bad_filename_before_window_has_a_clear_error(tmp_path):
    folder = meeting(tmp_path, False)
    (folder / "12-20 Race abc 排位表.md").write_text("")
    with pytest.raises(ValueError, match="invalid race card name"):
        windows.audit_meeting(folder, POST - timedelta(hours=1))




def test_last_race_missing_and_unverified_total_never_green(tmp_path):
    folder = meeting(tmp_path)
    for i in range(3, 10):
        (folder / f"12-20 Race {i} 排位表.md").write_text(
            f"日期: {DAY}\n地點: 沙田\n場次: 第{i}場\n時間: 15:00\n")
    (folder / "Race_10_Logic.json").write_text("{}")
    assert check(folder, POST)["status"] == "error"
    (folder / "Race_10_Logic.json").unlink()
    result = check(folder, POST)
    assert result["status"] == "warn"  # elapsed windows still have missing prices
    assert "未能核實全日場數" in result["error"]


def test_readiness_eleven_and_missing_last(tmp_path):
    folder = meeting(tmp_path)
    for i in range(3, 12):
        (folder / f"12-20 Race {i} 排位表.md").write_text(
            f"日期: {DAY}\n地點: 沙田\n場次: 第{i}場\n時間: 15:00\n")
    readiness = folder / "Extraction_Readiness.json"
    readiness.write_text(json.dumps({"expected_races": 11, "racecards_valid": 11}))
    result = check(folder, POST - timedelta(hours=1))
    assert result["status"] == "dormant"
    assert result["runtime"]["timetable_verified"] is True
    (folder / "12-20 Race 11 排位表.md").unlink()
    readiness.write_text(json.dumps({"expected_races": 11, "racecards_valid": 10}))
    assert check(folder, POST - timedelta(hours=1))["status"] == "error"


def test_missing_or_invalid_readiness_is_information(tmp_path):
    folder = meeting(tmp_path, False)
    for content, reason in [(None, "missing_readiness"), ('{"expected_races":true}', "invalid_readiness")]:
        if content:
            (folder / "Extraction_Readiness.json").write_text(content)
        result = check(folder, POST - timedelta(hours=1))
        assert result["status"] == "ok"
        assert result["runtime"]["unverified_reason"] == reason
        assert check(folder, POST)["status"] == "warn"
