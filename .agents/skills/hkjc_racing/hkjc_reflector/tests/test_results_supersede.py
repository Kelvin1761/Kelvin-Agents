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
    original = day(1, 2, 3, 5, **{"6": race(6, ())})            # 缺 R4（例如抽取斷線）、R6 冇賽果
    original["5"]["extra_only_in_original"] = True
    assert db.install_results(target, original)
    old_bytes = target.read_bytes()
    refetch = day(1, 4, **{"1": race(1, extra_only_in_refetch=True)})  # 有 R4；R1 附加資料唔同
    assert db.install_results(target, refetch)

    merged = json.loads(target.read_text(encoding="utf-8"))
    assert list(merged) == ["1", "2", "3", "4", "5"]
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
    source.write_text(json.dumps({str(n): {**race(n), "racedate": "2026-08-30"} for n in (1, 2)}), encoding="utf-8")
    sync.sync_meeting_results(folder)
    stored = db_root / "hkjc results 2026 27" / "2026-08-30" / "full_day_results.json"  # 8 月屬新季
    first = stored.read_bytes()
    source.write_text(json.dumps({"1": {**race(1), "racedate": "2026-08-30"}}), encoding="utf-8")  # 少咗場：唔准覆寫
    sync.sync_meeting_results(folder)
    assert stored.read_bytes() == first


def test_sync_reports_only_installed_json(tmp_path, monkeypatch):
    import sync_hkjc_results_database as sync
    monkeypatch.setattr(sync, "ensure_results_database_dirs", lambda: {"root": tmp_path / "db"})
    folder = tmp_path / DAY
    folder.mkdir()
    (folder / f"{DAY}_全日賽果.json").write_text(json.dumps(day(1)), encoding="utf-8")
    assert len(sync.sync_meeting_results(folder)) == 1
    assert sync.sync_meeting_results(folder) == []


def test_identity_and_partial_merge(tmp_path):
    target = tmp_path / DAY / f"{DAY}_全日賽果.json"
    chinese = day(1)
    chinese['1']['venue'] = '沙田'
    assert db.install_results(target, chinese)
    assert db.install_results(target, day(2, **{'3': race(3, ('1', '2'))}))
    assert set(json.loads(target.read_text())) == {'1', '2'}
    before = target.read_bytes()
    wrong = day(4)
    wrong['4']['racedate'] = '2026-11-15'
    with pytest.raises(ValueError):
        db.install_results(target, wrong)
    assert target.read_bytes() == before


@pytest.mark.parametrize('bad', ['[1]', '{'])
def test_corrupt_original_can_be_replaced(tmp_path, bad):
    target = tmp_path / DAY / f"{DAY}_全日賽果.json"
    target.parent.mkdir()
    target.write_text(bad)
    assert db.install_results(target, day(1))
    assert list((target.parent / db.SUPERSEDED_DIR).iterdir())[0].read_text() == bad


@pytest.mark.parametrize('which,field,value', [
    ('old', 'racedate', '2026-11-15'), ('old', 'venue', 'HappyValley'),
    ('new', 'racedate', '2026-11-15'), ('new', 'venue', 'HappyValley'),
    ('new', 'race_no', 9), ('new', 'venue', None),
])
def test_identity_conflicts_leave_original_untouched(tmp_path, which, field, value):
    target = tmp_path / DAY / f'{DAY}_全日賽果.json'
    target.parent.mkdir()
    old, new = day(1), day(2)
    (old if which == 'old' else new)['1' if which == 'old' else '2'][field] = value
    target.write_text(json.dumps(old))
    before = target.read_bytes()
    with pytest.raises(ValueError, match='身份不符'):
        db.install_results(target, new)
    assert target.read_bytes() == before
    assert not (target.parent / db.SUPERSEDED_DIR).exists()


def test_chinese_venue_is_confirmed_for_benter():
    from hkjc_result_position import is_confirmed_race
    result = race(1)
    result['venue'] = '沙田'
    assert is_confirmed_race(result, DAY[:10], 'ShaTin', 1)


def test_existing_standard_name_is_preserved_and_invalid_old_race_dropped(tmp_path):
    folder = tmp_path / DAY
    folder.mkdir()
    standard = folder / f'{DAY}_全日賽果.json'
    standard.write_text(json.dumps(day(1, **{'2': race(2, ('1', '2'))})))
    assert db.install_results(folder / '全日賽果.json', day(3))
    assert official(folder) == [standard]
    assert set(json.loads(standard.read_text())) == {'1', '3'}
    assert not db.install_results(standard, day(3))


def test_no_valid_first_results_is_an_error(tmp_path):
    with pytest.raises(ValueError, match='有效'):
        db.install_results(tmp_path / DAY / '全日賽果.json', day(1, **{'1': race(1, ('1', '2'))}))


def test_ambiguous_venue_rejected(tmp_path):
    from hkjc_result_position import is_confirmed_race
    bad = race(1, venue='沙田/跑馬地')
    assert not is_confirmed_race(bad, DAY[:10], 'ShaTin', 1)
    with pytest.raises(ValueError, match='身份不符'):
        db.install_results(tmp_path / DAY / '全日賽果.json', {'1': bad})


def test_empty_unpublished_results_are_noop(tmp_path):
    assert not db.install_results(tmp_path / DAY / '全日賽果.json', {}, day=DAY[:10], venue='ShaTin')


def test_alias_output_never_removes_standard(tmp_path):
    folder = tmp_path / DAY
    standard = folder / f'{DAY}_全日賽果.json'
    assert db.install_results(standard, day(1))
    assert db.install_results(folder / f'{DAY[:10]}_沙田_全日賽果.json', day(2))
    assert official(folder) == [standard]
    assert set(json.loads(standard.read_text())) == {'1', '2'}
    assert not db.install_results(folder / '全日賽果.json', day(2))


@pytest.mark.parametrize('alias', ['hv', 'happyvalley', 'HV', 'Happy_Valley'])
def test_venue_aliases_accepted(tmp_path, alias):
    result = race(1, venue=alias)
    assert db.install_results(tmp_path / '2026-11-14_HappyValley' / '全日賽果.json', {'1': result}, venue=alias)


def test_underscore_folder_venue():
    from pit_sources import venue_key
    assert venue_key('2026-11-14_Sha_Tin') == '沙田'


def test_case_variant_legacy_name_does_not_remove_replacement(tmp_path):
    folder = tmp_path / DAY
    folder.mkdir()
    legacy = folder / f'{DAY[:10]}_shatin_全日賽果.json'
    standard = folder / f'{DAY}_全日賽果.json'
    legacy.write_text(json.dumps(day(1)), encoding='utf-8')
    if not standard.exists():
        pytest.skip('需要大小寫不敏感檔案系統')
    assert legacy.samefile(standard)
    assert db.install_results(standard, day(2))
    assert len(official(folder)) == 1
    assert set(json.loads(standard.read_text())) == {'1', '2'}
    assert not db.install_results(standard, day(2))
    assert len(list((folder / db.SUPERSEDED_DIR).iterdir())) == 1


def test_changed_official_placing_raises_and_preserves_original(tmp_path):
    target = tmp_path / DAY / f'{DAY}_全日賽果.json'
    assert db.install_results(target, day(1))
    before = target.read_bytes()
    changed = day(1, 2, **{'1': race(1, ('2', '1', '3', '4'))})
    with pytest.raises(ValueError, match='名次.*衝突'):
        db.install_results(target, changed)
    assert target.read_bytes() == before
    assert not (target.parent / db.SUPERSEDED_DIR).exists()


def test_unchanged_missing_and_provisional_results_do_not_signal_conflict(tmp_path):
    target = tmp_path / DAY / f'{DAY}_全日賽果.json'
    assert db.install_results(target, day(1))
    before = target.read_bytes()
    assert not db.install_results(target, day(1))  # rerun
    partial = day(1)
    partial['1']['results'] = partial['1']['results'][:3]
    assert not db.install_results(target, partial)
    provisional = day(1, **{'1': race(1, ('2', '1', '3'), provisional=True)})
    assert not db.install_results(target, provisional)
    assert target.read_bytes() == before


def test_conflict_without_new_race_and_dead_heat_equivalence(tmp_path):
    target = tmp_path / DAY / f'{DAY}_全日賽果.json'
    original = day(1, **{'1': race(1, ('1', '2 平頭馬', '2 平頭馬', '4'))})
    assert db.install_results(target, original)
    same = day(1, **{'1': race(1, ('1', '2 DH', '2 DH', '4'))})
    assert not db.install_results(target, same)
    changed = day(1, **{'1': race(1, ('2 平頭馬', '1', '2 平頭馬', '4'))})
    with pytest.raises(ValueError, match='名次.*衝突'):
        db.install_results(target, changed)
