"""每週 review 嘅配備變動追蹤（EXP-20261111-15）：只做診斷，壞咗就少一段。"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hkjc_daily_schedule as schedule  # noqa: E402
import hkjc_gear_tracking as tracking  # noqa: E402


def _run(day: int, placing: int, gear: str, odds: float = 8.0) -> dict:
    return {"race_date_full": f"2026/01/{day:02d}", "race_no": 1, "placing": placing,
            "margin_numeric": float(placing), "_win_odds": odds, "gear": gear}


def _cache(tmp_path: Path, horses: dict, meeting: str = "2026-01-10_ShaTin") -> Path:
    folder = tmp_path / meeting / ".hkjc_cache"
    folder.mkdir(parents=True)
    (folder / "profile_cache.json").write_text(json.dumps(
        {hid: {"_ts": 1, "data": {"entries": entries}} for hid, entries in horses.items()}), encoding="utf-8")
    return folder / "profile_cache.json"


def _corpus() -> dict:
    horses = {}
    for i in range(60):   # control：冇任何變動
        horses[f"C{i}"] = [_run(1, 5, "TT"), _run(8, 1 + i % 6, "TT"), _run(15, 1 + (i * 5) % 6, "TT")]
    for i in range(12):   # 初出戴 B1，之後除去再重戴
        horses[f"G{i}"] = [_run(1, 9, "B1"), _run(8, 2 + i % 5, "B-"), _run(15, 4 + i % 5, "B2/TT1")]
    return horses


def test_debut_first_time_marker_is_not_a_gear_change(tmp_path):
    _cache(tmp_path, _corpus())
    result = tracking.measure(tmp_path, min_cell=5, n_boot=50)
    cells = {(c["gear"], c["event"]): c for c in result["cells"]}
    assert ("B", "1") not in cells                 # 初出嗰個 B1 冇上仗，唔算換配備
    assert cells[("B", "-")]["n"] == 12
    assert cells[("B", "2")]["n"] == 12
    assert cells[("TT", "1")]["n"] == 12
    assert cells[(tracking.ANY, "2")]["n"] == 12   # 同一仗 B2/TT1 喺「任何重戴」只計一次
    assert result["control"] == 120
    assert cells[("B", "-")]["vs_market"] is not None


def test_removed_marker_is_not_worn_and_suffix_is_stripped():
    assert tracking.parse_gear("CP-/B1/TT2/XB") == [("CP", "-"), ("B", "1"), ("TT", "2"), ("XB", "")]
    assert tracking.parse_gear("--") == []


def test_broken_cache_file_is_skipped(tmp_path):
    good = _cache(tmp_path, _corpus())
    bad = tmp_path / "2026-01-17_HappyValley" / ".hkjc_cache"
    bad.mkdir(parents=True)
    (bad / "profile_cache.json").write_text('{"X1": {"_ts": 2, "data": {"entr', encoding="utf-8")
    assert len(tracking.load_profiles([bad / "profile_cache.json", good])) == 72


def test_section_text_and_ledger(tmp_path, monkeypatch):
    _cache(tmp_path, _corpus())
    monkeypatch.setattr(tracking, "MIN_CELL", 5)
    monkeypatch.setattr(tracking, "N_BOOT", 50)
    monkeypatch.setattr(schedule, "HK_RACING", tmp_path)
    text = schedule.gear_tracking_section()
    assert "配備變動追蹤（只做診斷，唔入分）" in text
    assert "除去 n=12" in text and "重戴 n=12" in text
    ledger = tmp_path / tracking.LEDGER_NAME
    tracking.record(tracking.measure(tmp_path, min_cell=5, n_boot=50), ledger, date(2026, 1, 20))
    tracking.record(tracking.measure(tmp_path, min_cell=5, n_boot=50), ledger, date(2026, 1, 20))
    lines = ledger.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[-1])["date"] == "2026-01-20"   # 今日一行 + 同日重跑只留一行


def test_empty_root_reports_no_data_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(tracking, "ROOT", tmp_path / "no-repo")
    text = tracking.section(tmp_path, write_ledger=True)
    assert "未夠數據" in text
    assert not (tmp_path / tracking.LEDGER_NAME).exists()


def test_section_failure_is_non_blocking(monkeypatch):
    def boom(*_a, **_k):
        raise OSError("disk gone")

    monkeypatch.setattr(tracking, "section", boom)
    assert schedule.gear_tracking_section() == ""
