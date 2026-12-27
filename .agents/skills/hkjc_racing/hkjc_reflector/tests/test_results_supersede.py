"""K221：同一賽日只有一份正式賽果檔；補抓更齊先原子取代，舊檔入 `_superseded/`。

逐場判有效（頭三完整、非 provisional）；一場唔齊只係嗰場唔算，唔會擋同日其他場。
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
# 私有名載入：`hkjc_results_db` 喺唔同 checkout 撞名（見 test_results_db_sync.py）
_spec = importlib.util.spec_from_file_location("_hkjc_results_db_supersede", SCRIPTS / "hkjc_results_db.py")
db = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(db)

DAY = "2026-11-14_ShaTin"


def race(number, positions=("1", "2", "3", "4"), **extra):
    rows = [{"horse_no": str(n), "horse_name": f"R{number}馬{n}", "pos": pos}
            for n, pos in enumerate(positions, 1)]
    return {"racedate": DAY[:10], "venue": "ShaTin", "race_no": number, "results": rows, **extra}


def day(*numbers, **overrides):
    payload = {str(n): race(n) for n in numbers}
    payload.update(overrides)
    return payload


def official(folder):
    return sorted(folder.glob(db.MEETING_RESULTS_GLOB))


def test_per_race_validity_uses_existing_rules():
    payload = {
        "1": race(1),
        "2": race(2, ("1", "2 平頭馬", "2 平頭馬", "4")),          # 平頭照算
        "3": race(3, ("1", "2", "3", "WV", "---", "退出", "PU")),   # 退出、未完成唔影響頭三
        "4": race(4, ("1", "2")),                                   # 頭三唔齊
        "5": race(5, ("1", "2 平頭馬", "3", "4")),                  # 平頭標記唔夾
        "6": {"results": []},                                       # 2026-11-14 R6 冇賽果
        "7": race(7, provisional=True),
    }
    assert db.valid_races(payload) == {"1", "2", "3"}


def test_name_mismatch_does_not_block_the_day():
    """賽果同排位表馬名唔夾只係逐場讀者自己剔嗰場；正式檔有效性只睇名次。"""
    payload = day(1, 2)
    payload["2"]["results"][0]["horse_name"] = "後備頂替"
    assert db.valid_races(payload) == {"1", "2"}


def test_first_write_creates_one_canonical_file(tmp_path):
    target = tmp_path / DAY / f"{DAY}_全日賽果.json"
    assert db.install_results(target, day(1, 2))
    assert official(target.parent) == [target]
    assert not (target.parent / db.SUPERSEDED_DIR).exists()


def test_more_complete_refetch_replaces_and_keeps_old_races(tmp_path):
    folder = tmp_path / DAY
    target = folder / f"{DAY}_全日賽果.json"
    original = day(1, 2, 3, 5, **{"6": {"results": []}})            # 缺 R4（例如抽取斷線）、R6 冇賽果
    original["5"]["extra_only_in_original"] = True
    assert db.install_results(target, original)
    old_bytes = target.read_bytes()
    refetch = day(1, 4, **{"1": race(1, ("1", "2", "3", "5"))})    # 有 R4；R1 唔同；冇 R2、R3、R5、R6
    assert db.install_results(target, refetch)

    merged = json.loads(target.read_text(encoding="utf-8"))
    assert list(merged) == ["1", "2", "3", "4", "5", "6"]
    assert merged["1"] == original["1"]                             # 原件有效場次唔郁
    assert merged["4"] == refetch["4"]
    assert merged["5"]["extra_only_in_original"] is True             # 原件有、補抓冇：照留
    assert official(folder) == [target]
    kept = list((folder / db.SUPERSEDED_DIR).iterdir())
    assert len(kept) == 1 and kept[0].read_bytes() == old_bytes
    assert not kept[0].name.endswith(".json")                        # 任何 *.json／*全日賽果.json 讀者都掃唔到
    assert not list(folder.rglob(db.MEETING_RESULTS_GLOB))[1:]


def test_refetch_not_more_complete_leaves_original_untouched(tmp_path):
    folder = tmp_path / DAY
    target = folder / f"{DAY}_全日賽果.json"
    db.install_results(target, day(1, 2, 3))
    before = target.read_bytes()
    assert not db.install_results(target, day(1, 2))                         # 少咗
    assert not db.install_results(target, day(1, 2, 3, **{"4": race(4, ("1", "2"))}))  # 多咗但唔有效
    assert not db.install_results(target, {})
    assert target.read_bytes() == before
    assert not (folder / db.SUPERSEDED_DIR).exists()


def test_legacy_name_is_replaced_by_canonical_name(tmp_path):
    folder = tmp_path / DAY
    folder.mkdir()
    legacy = folder / "全日賽果.json"
    legacy.write_text(json.dumps(day(1)), encoding="utf-8")
    target = folder / f"{DAY}_全日賽果.json"
    assert db.install_results(target, day(2))
    assert official(folder) == [target]
    assert set(json.loads(target.read_text(encoding="utf-8"))) == {"1", "2"}


def test_two_official_files_fail_loudly(tmp_path):
    folder = tmp_path / DAY
    folder.mkdir()
    for name in ("全日賽果.json", f"{DAY}_全日賽果.json"):
        (folder / name).write_text(json.dumps(day(1)), encoding="utf-8")
    with pytest.raises(ValueError, match="多份賽果檔"):
        db.install_results(folder / f"{DAY}_全日賽果.json", day(1, 2))


def test_database_copy_follows_the_superseded_local_file(tmp_path, monkeypatch):
    db_root = tmp_path / "db"
    monkeypatch.setattr(db, "get_results_database_root", lambda: db_root)
    folder = tmp_path / "meetings" / DAY
    target = folder / f"{DAY}_全日賽果.json"
    db.install_results(target, day(1, 2))
    assert db.sync_meeting_results(folder)["copied"] == 1
    assert db.sync_meeting_results(folder)["status"] == "already_present"
    db.install_results(target, day(3))
    out = db.sync_meeting_results(folder)
    assert out["status"] == "ok" and out["copied"] == 1               # 有新場次 → 統計會重建
    season = db_root / db.season_folder_name(DAY[:10])
    stored = season / DAY[:10] / db.CANONICAL_RESULTS_NAME
    assert set(json.loads(stored.read_text(encoding="utf-8"))) == {"1", "2", "3"}
    # 索引、騎師統計等 rglob 讀者每日只見一份
    assert [p for p in season.rglob(db.CANONICAL_RESULTS_NAME)] == [stored]
    assert db.build_results_index([season]) == {DAY[:10]: stored}
    assert db.build_results_index([]) == {}                           # 空清單唔再靜靜變全掃


def test_sync_script_no_longer_overwrites_json_and_uses_one_season_rule(tmp_path, monkeypatch):
    import sync_hkjc_results_database as sync
    db_root = tmp_path / "db"
    monkeypatch.setattr(sync, "ensure_results_database_dirs", lambda: {"root": db_root})
    folder = tmp_path / "2026-08-30_ShaTin"
    folder.mkdir()
    source = folder / "2026-08-30_ShaTin_全日賽果.json"
    source.write_text(json.dumps(day(1, 2)), encoding="utf-8")
    sync.sync_meeting_results(folder)
    stored = db_root / "hkjc results 2026 27" / "2026-08-30" / "full_day_results.json"  # 8 月屬新季
    first = stored.read_bytes()
    source.write_text(json.dumps(day(1)), encoding="utf-8")                # 少咗場：唔准覆寫
    sync.sync_meeting_results(folder)
    assert stored.read_bytes() == first
