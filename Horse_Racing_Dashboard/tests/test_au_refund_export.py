import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from services.au_refund_export import build, late_scratched  # noqa: E402

NOW = datetime.fromisoformat("2026-12-22T11:00:00+11:00")


FUTURE = NOW.timestamp() + 3600


def test_sealed_wins_over_preview_and_scratch_updates_field(tmp_path):
    folder = tmp_path / "2026-12-22 Example Race 1-3"
    folder.mkdir()
    (tmp_path / "2026-12-21 Old Race 1-3").mkdir()
    item = {"horse_number": "1", "horse_name": "甲", "price": 2.5, "active_numbers": [str(n) for n in range(1, 9)]}
    write = lambda name, doc: (folder / name).write_text(json.dumps(doc))
    write("Race_Start_Times.json", {"races": {"1": 1, "2": FUTURE, "3": FUTURE, "4": 1}, "abandoned": ["3"]})
    write("AU_Refund_Pick_Preview.json", {"races": {"1": dict(item, price=9), "2": item, "4": item}})
    write("AU_Refund_Pick.json", {"races": {"1": item}})
    write("Odds.json", {"snapshots": [{"captured_at": "2026-12-22T10:50:00", "field": {"1": {"scratched": [8]}, "2": {"scratched": [1]}}}]})
    out = build(tmp_path, tmp_path / "none.json", tier=lambda v: "metro", now=NOW)
    assert [m["venue"] for m in out["meetings"]] == ["Example"] and out["board"] is None
    one, two, three, four = out["meetings"][0]["races"]
    assert one["final"] and one["price"] == 2.5 and one["runners"] == 7 and not one["scratched"]
    assert not two["final"] and two["scratched"]
    assert (one["third_refund"], one["third_refund_edge"]) == (False, False)      # 8 匹退咗一匹 = 只退第 2
    assert three["reason"] == "abandoned"
    assert four["reason"] == "not_sealed"
    write("Race_Start_Times.json", {"races": {"1": 1, "2": None, "3": FUTURE, "4": 1}, "abandoned": ["3"]})
    untimed = build(tmp_path, tmp_path / "none.json", now=NOW)["meetings"][0]["races"][1]
    assert untimed["start_time"] is None and untimed["number"] == "1"  # 冇開跑時間唔好整冧成欄
    assert late_scratched(tmp_path, {"2026-12-22"}) == {("2026-12-22", "Example", "1"): {"8"}, ("2026-12-22", "Example", "2"): {"1"}}
    write("Race_Start_Times.json", {"races": {"1": 1, "2": 1e20, "3": FUTURE, "4": 1}, "abandoned": ["3"]})
    assert build(tmp_path, tmp_path / "none.json", now=NOW)["meetings"][0]["races"][1]["start_time"] is None
    for price in (None, "x", 0):      # 冇價唔可以拖冧成欄，亦唔可以當 0.00 落得
        write("AU_Refund_Pick_Preview.json", {"races": {"2": dict(item, price=price)}})
        row = build(tmp_path, tmp_path / "none.json", now=NOW)["meetings"][0]["races"][1]
        assert row["reason"] == "missing_price" and "number" not in row
    for size, flags in ((9, (True, False)), (8, (True, True)), (7, (False, False))):
        write("AU_Refund_Pick_Preview.json", {"races": {"2": dict(item, active_numbers=[str(n) for n in range(2, size + 2)])}})
        row = build(tmp_path, tmp_path / "none.json", now=NOW)["meetings"][0]["races"][1]
        assert (row["third_refund"], row["third_refund_edge"]) == flags
    write("AU_Refund_Pick_Settlement.json", {"rows": [{"race": "1", "result": "third", "actual_runners": 6}]})
    assert build(tmp_path, tmp_path / "none.json", now=NOW)["meetings"][0]["races"][0]["runners"] == 6
    (folder / "AU_Refund_Pick.json").write_text("{")
    assert build(tmp_path, tmp_path / "none.json", now=NOW)["meetings"][0]["races"][0]["reason"] == "unreadable"
    (folder / ".analysis_pending").touch()
    assert build(tmp_path, tmp_path / "none.json", now=NOW)["meetings"] == []


def test_newest_scratching_list_wins_and_broken_files_only_lose_themselves(tmp_path):
    def odds(folder, snapshots):
        folder.mkdir(parents=True)
        (folder / "Odds.json").write_text(json.dumps({"snapshots": snapshots}))
    snap = lambda at, nums: {"captured_at": at, "field": {"1": {"scratched": nums}}}
    odds(tmp_path / "Archive/2026-12-22 Alpha Race 1-3", [snap("2026-12-22T08:00:00", [1])])
    odds(tmp_path / "2026-12-22 Alpha Race 1-3", [snap("2026-12-22T09:00:00", [])])      # 新快照寫明冇退出
    odds(tmp_path / "Archive/2026-12-22 Beta Race 1-3", [snap("2026-12-22T09:00:00", [2])])
    odds(tmp_path / "2026-12-22 Beta Race 1-3", [snap("2026-12-22T08:00:00", [])])
    odds(tmp_path / "2026-12-22 Gamma Race 1-3", [{"captured_at": "2026-12-22T09:00:00", "field": [1]}, None, snap("2026-12-22T08:00:00", [3])])
    odds(tmp_path / "2026-12-22 Delta Race 1-3", {"a": 1})
    assert late_scratched(tmp_path, {"2026-12-22"}) == {("2026-12-22", "Alpha", "1"): set(), ("2026-12-22", "Beta", "1"): {"2"}, ("2026-12-22", "Gamma", "1"): {"3"}}


def test_scratchings_follow_the_board_not_sydney_midnight(tmp_path):
    """西澳夜場過咗悉尼午夜仲未跑完：退出馬唔可以因為過咗夜就唔見。"""
    folder = tmp_path / "2026-12-22 Pinjarra Race 1-8"
    folder.mkdir()
    (folder / "Odds.json").write_text(json.dumps({"snapshots": [{"captured_at": "2026-12-22T09:00:00", "field": {"8": {"scratched": [4]}}}]}))
    assert late_scratched(tmp_path, {"2026-12-22", "2026-12-23"}) == {("2026-12-22", "Pinjarra", "8"): {"4"}}
    assert late_scratched(tmp_path, {"2026-12-23"}) == {}


def test_newest_snapshot_is_chosen_by_time_not_by_text(tmp_path):
    folder = tmp_path / "2026-12-22 Alpha Race 1-3"
    folder.mkdir()
    snap = lambda at, nums: {"captured_at": at, "field": {"1": {"scratched": nums}}}
    (folder / "Odds.json").write_text(json.dumps({"snapshots": [
        snap("2026-12-22T00:30:00+00:00", [1, 2]),        # 悉尼 11:30，最新；用文字排會輸
        snap("2026-12-22T10:00:00", [1]), snap("唔係時間", [9]), snap(None, [9])]}))
    assert late_scratched(tmp_path, {"2026-12-22"}) == {("2026-12-22", "Alpha", "1"): {"1", "2"}}


def test_refund_latest_archive_and_pending(tmp_path):
    main = tmp_path / "2026-12-22 Alpha Race 1-3"
    archive = tmp_path / "Archive" / main.name
    main.mkdir()
    archive.mkdir(parents=True)
    item = {"horse_number": "1", "price": 2.5, "active_numbers": list(range(1, 9))}
    (main / "Race_Start_Times.json").write_text(json.dumps({"races": {"1": FUTURE}}))
    (main / "AU_Refund_Pick_Preview.json").write_text(json.dumps({"races": {"1": item}}))
    for folder, at, nums in [(main, "09:00:00", []), (archive, "10:00:00", [1])]:
        (folder / "Odds.json").write_text(json.dumps({"snapshots": [{"captured_at": "2026-12-22T" + at, "field": {"1": {"scratched": nums}}}]}))
    row = build(tmp_path, tmp_path / "none", now=NOW)["meetings"][0]["races"][0]
    assert row["scratched"] and row["runners"] == 7
    (main / "Odds.json").unlink()
    (archive / "Odds.json").unlink()
    (main / "AU_Refund_Pick_Settlement.json").write_text(json.dumps({"rows": [{"race": "1", "result": "pending"}]}))
    assert build(tmp_path, tmp_path / "none", now=NOW)["meetings"][0]["races"][0]["reason"] == "unverified_scratches"


def test_invalid_scratch_element_is_not_verified(tmp_path):
    folder = tmp_path / "2026-12-22 Alpha Race 1-3"
    folder.mkdir()
    (folder / "Odds.json").write_text(json.dumps({"snapshots": [{"captured_at": "2026-12-22T10:00:00", "field": {"1": {"scratched": [None]}}}]}))
    assert ("2026-12-22", "Alpha", "1") not in late_scratched(tmp_path, {"2026-12-22"})


def test_unreadable_duplicate_invalidates_only_its_venue(tmp_path):
    for base in (tmp_path, tmp_path / 'Archive'):
        (base / '2026-12-22 Alpha Race 1-3').mkdir(parents=True)
    archive = tmp_path / 'Archive/2026-12-22 Alpha Race 1-3/Odds.json'
    archive.write_text(json.dumps({'snapshots': [{'captured_at': '2026-12-22T09:00:00', 'field': {'1': {'scratched': []}}}]}))
    assert late_scratched(tmp_path, {'2026-12-22'}) == {}


def test_invalid_latest_scratch_list_reports_error_and_canonicalizes(tmp_path):
    folder = tmp_path / '2026-12-22 Alpha Race 1-3'
    folder.mkdir()
    def write(value):
        (folder / 'Odds.json').write_text(json.dumps({'snapshots': [
            {'captured_at': '2026-12-22T09:00:00', 'field': {'1': {'scratched': []}}},
            {'captured_at': '2026-12-22T10:00:00', 'field': {'1': {'scratched': value}}}]}))
    for value in ([None], ['²'], None):
        write(value)
        errors = []
        assert late_scratched(tmp_path, {'2026-12-22'}, errors=errors) == {}
        assert errors
    write(['01'])
    assert late_scratched(tmp_path, {'2026-12-22'}) == {('2026-12-22', 'Alpha', '1'): {'1'}}


def test_build_does_not_read_old_odds(tmp_path, monkeypatch):
    import services.au_refund_export as module
    old = tmp_path / 'Archive/2022-01-01 Old Race 1-3'
    old.mkdir(parents=True)
    (old / 'Odds.json').write_text('{}')
    original = module._read
    seen = []
    def read(path):
        seen.append(path)
        return original(path)
    monkeypatch.setattr(module, '_read', read)
    build(tmp_path, tmp_path / 'none', now=NOW)
    assert old / 'Odds.json' not in seen


def test_latest_race_odds_without_scratchings_invalidates_old_list(tmp_path):
    folder = tmp_path / '2026-12-22 Alpha Race 1-3'
    folder.mkdir()
    path = folder / 'Odds.json'
    snapshots = [
        {'captured_at': '2026-12-22T09:00:00', 'field': {'1': {'scratched': []}, '2': {'scratched': [3]}}},
        {'captured_at': '2026-12-22T10:00:00', 'races': {'1': {'4': 2.5}}},
    ]
    path.write_text(json.dumps({'snapshots': snapshots}))
    assert late_scratched(tmp_path, {'2026-12-22'}) == {('2026-12-22', 'Alpha', '2'): {'3'}}
    snapshots.append({'captured_at': '2026-12-22T11:00:00', 'field': {'1': {'scratched': [4]}}})
    path.write_text(json.dumps({'snapshots': snapshots}))
    assert late_scratched(tmp_path, {'2026-12-22'})[('2026-12-22', 'Alpha', '1')] == {'4'}
