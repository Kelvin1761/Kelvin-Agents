"""Race results have to reach the database the priors are built from.

The reflector wrote `<date>_<venue>_全日賽果.json` into every meeting folder,
but the only writer into `HKJC_Race_Results_Database` was a one-off migration
script. Measured 2026-09-04: five meetings had results on disk and no database
entry -- including the most recent one -- and the season roots were a hardcoded
pair that did not include the season starting 2026-09-06.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

# Load by explicit file path under a private name. `hkjc_results_db` is a
# top-level module name shared by every checkout on this machine, so whichever
# test imports it first wins for the whole pytest session -- run beside the
# other reflector tests, this file was asserting against a copy from somewhere
# else and failed with "no attribute season_folder_name" while passing alone.
_spec = importlib.util.spec_from_file_location(
    "_hkjc_results_db_under_test", SCRIPTS / "hkjc_results_db.py")
db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(db)
assert Path(db.__file__).resolve() == (SCRIPTS / "hkjc_results_db.py").resolve()


@pytest.mark.parametrize("day,expected", [
    ("2026-09-06", "hkjc results 2026 27"),   # season opener
    ("2026-07-12", "hkjc results 2025 26"),   # last meeting of the old season
    ("2026-08-15", "hkjc results 2026 27"),   # no racing in August; new season
    ("2026-01-01", "hkjc results 2025 26"),   # mid-season
    ("2025-09-07", "hkjc results 2025 26"),
])
def test_season_folder_follows_the_hk_calendar(day, expected):
    assert db.season_folder_name(day) == expected
    assert db.season_folder_name(date.fromisoformat(day)) == expected


def test_season_roots_are_discovered_not_hardcoded(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "get_results_database_root", lambda: tmp_path)
    for name in ("hkjc results 2024 25", "hkjc results 2025 26",
                 "hkjc results 2026 27", "comprehensive_stats", "notes"):
        (tmp_path / name).mkdir()
    assert [p.name for p in db.get_season_results_roots()] == [
        "hkjc results 2024 25", "hkjc results 2025 26", "hkjc results 2026 27"]


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hkjc_daily_auto" / "tests"))
from verified_fixture import official_meeting  # noqa: E402

ROWS = [{"pos": str(n), "horse_no": str(n), "horse_name": f"馬{n}"} for n in (1, 2, 3)]


def _meeting(tmp_path, name, payload=None):
    folder = tmp_path / "meetings" / name
    official_meeting(folder, {2: ROWS}, name=f"{name}_全日賽果.json")
    if payload is not None:
        (folder / f"{name}_全日賽果.json").write_text(json.dumps(payload), encoding="utf-8")
    return folder


def test_results_land_in_the_season_folder_under_the_canonical_name_only(tmp_path, monkeypatch):
    # Two names per day made `*/*.json` readers count every race twice (EXP-20261110-07).
    db_root = tmp_path / "db"
    monkeypatch.setattr(db, "get_results_database_root", lambda: db_root)
    folder = _meeting(tmp_path, "2026-09-06_ShaTin")
    out = db.sync_meeting_results(folder)
    assert out["status"] == "ok" and out["copied"] == 1
    target = db_root / "hkjc results 2026 27" / "2026-09-06"
    assert sorted(p.name for p in target.iterdir()) == ["full_day_results.json"]


def test_running_twice_does_not_duplicate_or_overwrite(tmp_path, monkeypatch):
    db_root = tmp_path / "db"
    monkeypatch.setattr(db, "get_results_database_root", lambda: db_root)
    folder = _meeting(tmp_path, "2026-09-06_ShaTin")
    db.sync_meeting_results(folder)
    again = db.sync_meeting_results(folder)
    assert again["status"] == "already_present" and again["copied"] == 0


def test_changed_placings_against_database_are_a_conflict_not_overwrite(tmp_path, monkeypatch):
    db_root = tmp_path / "db"
    monkeypatch.setattr(db, "get_results_database_root", lambda: db_root)
    folder = _meeting(tmp_path, "2026-09-06_ShaTin")
    db.sync_meeting_results(folder)
    stored_path = db_root / "hkjc results 2026 27" / "2026-09-06" / "full_day_results.json"
    before = stored_path.read_bytes()
    local = folder / "2026-09-06_ShaTin_全日賽果.json"
    payload = json.loads(local.read_text())
    payload["2"]["results"][0]["pos"], payload["2"]["results"][1]["pos"] = "2", "1"
    local.write_text(json.dumps(payload, ensure_ascii=False))
    out = db.sync_meeting_results(folder, overwrite=True)
    assert out["status"] == "conflict" and out["copied"] == 0
    assert stored_path.read_bytes() == before


def test_partial_database_copy_is_kept_and_complete_version_added(tmp_path, monkeypatch):
    """資料庫舊檔未齊（冇 R2）：唔覆寫，另存補抓版本。"""
    db_root = tmp_path / "db"
    monkeypatch.setattr(db, "get_results_database_root", lambda: db_root)
    folder = _meeting(tmp_path, "2026-09-06_ShaTin")
    target = db_root / "hkjc results 2026 27" / "2026-09-06"
    target.mkdir(parents=True)
    partial = json.loads((folder / "2026-09-06_ShaTin_全日賽果.json").read_text())
    del partial["2"]
    (target / "full_day_results.json").write_text(json.dumps(partial, ensure_ascii=False))
    before = (target / "full_day_results.json").read_bytes()
    out = db.sync_meeting_results(folder)
    assert out["status"] == "ok" and out["copied"] == 1
    assert (target / "full_day_results.json").read_bytes() == before
    assert (target / "full_day_results.補抓1.json").read_bytes() == (folder / "2026-09-06_ShaTin_全日賽果.json").read_bytes()
    assert db.sync_meeting_results(folder)["status"] == "already_present"


def test_incomplete_local_results_are_not_stored(tmp_path, monkeypatch):
    db_root = tmp_path / "db"
    monkeypatch.setattr(db, "get_results_database_root", lambda: db_root)
    folder = _meeting(tmp_path, "2026-09-06_ShaTin", {"1": {"results": []}})
    out = db.sync_meeting_results(folder)
    assert out["status"] == "incomplete" and not db_root.exists()


def test_a_meeting_with_no_results_is_reported_not_crashed(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "get_results_database_root", lambda: tmp_path / "db")
    folder = tmp_path / "meetings" / "2026-09-06_ShaTin"
    folder.mkdir(parents=True)
    assert db.sync_meeting_results(folder)["status"] == "no_results"


def test_database_rejects_wrong_content_date(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'get_results_database_root', lambda: tmp_path / 'db')
    folder = _meeting(tmp_path, '2026-09-06_ShaTin')
    local = folder / '2026-09-06_ShaTin_全日賽果.json'
    payload = json.loads(local.read_text())
    payload['1']['racedate'] = '2026-09-05'
    local.write_text(json.dumps(payload, ensure_ascii=False))
    out = db.sync_meeting_results(folder)
    assert out['status'] == 'conflict' and '日期' in out['reason']


def test_database_rejects_multiple_sources(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'get_results_database_root', lambda: tmp_path / 'db')
    folder = _meeting(tmp_path, '2026-09-06_ShaTin')
    (folder / '2026-09-05_ShaTin_全日賽果.json').write_text('{}')
    out = db.sync_meeting_results(folder)
    assert out['status'] == 'conflict' and '多份' in out['reason']


def test_corrupt_local_result_is_not_reported_as_stored(tmp_path, monkeypatch):
    # 新規則：讀唔到嘅賽果回 conflict status，唔拋錯，亦唔入庫。
    monkeypatch.setattr(db, 'get_results_database_root', lambda: tmp_path / 'db')
    folder = _meeting(tmp_path, '2026-09-06_ShaTin')
    next(folder.glob('*全日賽果.json')).write_text('{')
    out = db.sync_meeting_results(folder)
    assert out['status'] == 'conflict' and out['copied'] == 0
    assert not (tmp_path / 'db').exists()


def test_canonical_result_without_local_copy_is_already_present(tmp_path, monkeypatch):
    root = tmp_path / 'db'
    monkeypatch.setattr(db, 'get_results_database_root', lambda: root)
    folder = _meeting(tmp_path, '2026-09-06_ShaTin')
    local = folder / '2026-09-06_ShaTin_全日賽果.json'
    target = root / 'hkjc results 2026 27' / '2026-09-06' / 'full_day_results.json'
    target.parent.mkdir(parents=True)
    target.write_bytes(local.read_bytes())
    local.unlink()
    assert db.sync_meeting_results(folder)['status'] == 'already_present'
    # 新規則：資料庫檔損壞回 conflict status，唔拋錯，亦唔另存。
    target.write_text('{')
    out = db.sync_meeting_results(folder)
    assert out['status'] == 'conflict' and out['copied'] == 0
    assert sorted(p.name for p in target.parent.iterdir()) == ['full_day_results.json']


def test_local_canonical_copy_must_be_imported(tmp_path, monkeypatch):
    root = tmp_path / 'db'
    monkeypatch.setattr(db, 'get_results_database_root', lambda: root)
    meeting = tmp_path / '2026-09-06_ShaTin'
    local = official_meeting(meeting, {2: ROWS}, name='full_day_results.json')
    assert db.sync_meeting_results(meeting)['status'] == 'ok'
    stored = root / 'hkjc results 2026 27' / '2026-09-06' / 'full_day_results.json'
    assert stored.read_bytes() == local.read_bytes()
    assert db.sync_meeting_results(meeting)['status'] == 'already_present'
