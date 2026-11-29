"""補返賽果檔缺咗嘅 course／going（2024-09 → 2026-10-07 冇寫，EXP-20261127-80）。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from backfill_course_going import fill_file, fill_race  # noqa: E402


def race(course_cell, **extra):
    return {"race_no": 1, "venue": "沙田", "results": [],
            "sectional_times": [["第 1 場 (1)"], ["第四班 - 1200米 - (60-40)", "場地狀況 :", "好地"],
                                ["讓賽", "賽道 :", course_cell]], **extra}


def test_fills_turf_and_awt_from_header():
    turf, awt = race('草地 - "C+3" 賽道'), race("全天候跑道")
    assert fill_race(turf) == {"course": '草地 - "C+3" 賽道', "going": "好地"}
    assert fill_race(awt)["course"] == "全天候跑道"


def test_existing_values_are_never_overwritten():
    r = race("全天候跑道", course="人手寫嘅", going="快地")
    assert fill_race(r) == {} and r["course"] == "人手寫嘅" and r["going"] == "快地"


def test_file_rewrite_is_idempotent_and_backed_up(tmp_path):
    root = tmp_path / "db"; f = root / "hkjc results 2024 25" / "2024-09-08" / "full_day_results.json"
    f.parent.mkdir(parents=True)
    f.write_text(json.dumps({"1": race("全天候跑道"), "2": race('草地 - "A" 賽道')}, ensure_ascii=False))
    backup = tmp_path / "bak"
    assert fill_file(f, backup_dir=backup, root=root) == {"races": 2, "filled": 2, "awt": 1}
    data = json.loads(f.read_text(encoding="utf-8"))
    assert data["1"]["course"] == "全天候跑道" and data["2"]["going"] == "好地"
    # 備份係改之前嘅原檔
    assert "course" not in json.loads((backup / f.relative_to(root)).read_text(encoding="utf-8"))["1"]
    # 再跑一次冇嘢改
    assert fill_file(f, backup_dir=backup, root=root)["filled"] == 0


def test_dry_run_changes_nothing(tmp_path):
    f = tmp_path / "x.json"; f.write_text(json.dumps({"1": race("全天候跑道")}, ensure_ascii=False))
    before = f.read_text(encoding="utf-8")
    assert fill_file(f, dry_run=True)["filled"] == 1 and f.read_text(encoding="utf-8") == before
