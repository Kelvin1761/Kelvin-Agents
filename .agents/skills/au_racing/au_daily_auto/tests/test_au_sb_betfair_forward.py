"""EXP-20261121-31：Sportsbet 對 Betfair 頭兩選紙上 forward。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_sb_betfair_forward as F  # noqa: E402

RANK = """全場綜合戰力排名
| 排名 | 馬號 | 馬名 |
|---|---|---|
| 1 | 8 | Graffiti Tycoon |
| 2 | 3 | Iron Rebel |
| 3 | 5 | Nobody |
"""


def _meeting(tmp_path, sb, bf):
    folder = tmp_path / "2026-11-21 Kembla Grange Race 1-10"
    folder.mkdir()
    (folder / "Race_5_Auto_Analysis.md").write_text(RANK)
    (folder / "odds_history.json").write_text(json.dumps({"5": sb}))
    (folder / "betfair_odds_history.json").write_text(json.dumps(bf))
    return folder


def test_freezes_first_morning_price_and_pairs_nearest_betfair(tmp_path):
    folder = _meeting(tmp_path, {
        "2026-11-20T22:00:00|analysis": {"8": ["2", "1.2"], "3": ["5", "2"]},
        "2026-11-21T10:17:00|morning-refresh": {"8": ["1.6", "1.06"], "3": ["6", "2.4"]},
        "2026-11-21T13:05:00|morning-refresh": {"8": ["1.5", "1.04"], "3": ["9", "3"]},
    }, {
        "2026-11-21T09:30:00|morning-refresh": {"graffititycoon": [1.7, 1.1]},
        "2026-11-21T10:22:00|morning-refresh": {"graffititycoon": [1.8, 1.15], "ironrebel": [6.4, 2.1]},
    })
    rows = {r["num"]: r for r in F.picks_for_meeting(folder, "2026-11-21")}
    assert set(rows) == {8, 3}                      # 只有頭兩選
    assert rows[8]["sb_key"].startswith("2026-11-21T10:17")   # 第一個早更，唔係最新
    assert rows[8]["bf_key"].startswith("2026-11-21T10:22")   # 最近嗰個 Betfair
    assert (rows[3]["sb_place"], rows[3]["bf_place"]) == (2.4, 2.1)


OLD_RANK = RANK.replace("| 1 | 8 | Graffiti Tycoon |", "| 1 | 5 | Nobody |") \
               .replace("| 2 | 3 | Iron Rebel |", "| 2 | 8 | Graffiti Tycoon |")
LATER_RANK = RANK.replace("| 1 | 8 | Graffiti Tycoon |", "| 1 | 3 | Iron Rebel |") \
                 .replace("| 2 | 3 | Iron Rebel |", "| 2 | 5 | Nobody |")
PRICE = {"2026-11-21T10:17:00|morning-refresh": {"8": ["1.6", "1.06"], "3": ["6", "2.4"], "5": ["9", "3"]}}


def _seal(folder, name, created_at, analysis, *, tamper=False):
    """最細嘅封存快照：manifest 列 SHA、created_at 有時區。"""
    import hashlib
    snap = folder / "_prediction_snapshots" / name
    snap.mkdir(parents=True)
    files = {"Race_5_Logic.json": b"{}", "Race_5_Auto_Analysis.md": analysis.encode()}
    for fname, raw in files.items():
        (snap / fname).write_bytes(raw)
    entries = [{"name": n, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)} for n, raw in files.items()]
    (snap / "manifest.json").write_text(json.dumps(
        {"created_at": created_at, "append_only": True, "domain": "au", "event_id": folder.name, "files": entries}))
    if tamper:
        (snap / "Race_5_Auto_Analysis.md").write_text(analysis + "\n改過")
    return snap


def test_i363_uses_ranking_in_force_when_price_appeared(tmp_path):
    """排名重出之後（現行分析檔 = 8、3），要配價出現嗰刻（10:17）用緊嗰份快照（5、8），唔係之後嗰份。"""
    folder = _meeting(tmp_path, PRICE, {})
    _seal(folder, "night", "2026-11-20T21:00:00+11:00", OLD_RANK)
    _seal(folder, "morning", "2026-11-21T10:05:00+11:00", OLD_RANK)
    _seal(folder, "midday", "2026-11-21T12:00:00+11:00", LATER_RANK)      # 價之後先重出，唔准用
    rows = F.picks_for_meeting(folder, "2026-11-21")
    assert [(r["rank"], r["num"]) for r in rows] == [(1, 5), (2, 8)]
    assert all(r["rank_verified"] is True and r["rank_check"] == "morning" for r in rows)
    assert (rows[0]["sb_place"], rows[1]["sb_place"]) == (3.0, 1.06)


def test_i363_manifest_time_not_folder_name_or_mtime(tmp_path):
    """資料夾名／mtime 唔算數：只睇 manifest created_at（UTC 寫法都要識換算）。"""
    folder = _meeting(tmp_path, PRICE, {})
    _seal(folder, "20261121T120000+1100", "2026-11-20T23:00:00+00:00", OLD_RANK)   # = 悉尼 10:00，價之前
    rows = F.picks_for_meeting(folder, "2026-11-21")
    assert [r["num"] for r in rows] == [5, 8] and rows[0]["rank_verified"] is True


def test_i363_unprovable_keeps_old_method_and_flags_it(tmp_path):
    """證明唔到 → 照舊用現行分析檔（8、3），唔剔走，但標 rank_verified=False 同原因。"""
    cases = {
        "no_snapshot": lambda f: None,
        "no_snapshot_before_price": lambda f: _seal(f, "late", "2026-11-21T12:00:00+11:00", LATER_RANK),
        "snapshot_corrupt:": lambda f: _seal(f, "bad", "2026-11-21T09:00:00+11:00", OLD_RANK, tamper=True),
        "manifest_time_unreadable:": lambda f: (f / "_prediction_snapshots" / "nomanifest").mkdir(parents=True),
    }
    for i, (reason, build) in enumerate(cases.items()):
        (tmp_path / str(i)).mkdir()
        folder = _meeting(tmp_path / str(i), PRICE, {})
        build(folder)
        rows = F.picks_for_meeting(folder, "2026-11-21")
        assert [(r["rank"], r["num"]) for r in rows] == [(1, 8), (2, 3)], reason
        assert all(r["rank_verified"] is False and r["rank_check"].startswith(reason) for r in rows), reason


def test_i363_staging_snapshot_dir_is_not_a_snapshot(tmp_path):
    """封存器先寫 `.snapshot-*.tmp` 再原子改名：途中／中斷遺留嘅暫存目錄唔係快照，唔可以令已核實排名退回現行分析檔。"""
    folder = _meeting(tmp_path, PRICE, {})
    _seal(folder, "morning", "2026-11-21T10:05:00+11:00", OLD_RANK)
    (folder / "_prediction_snapshots" / ".snapshot-sim.tmp").mkdir()            # 未寫 manifest
    rows = F.picks_for_meeting(folder, "2026-11-21")
    assert [(r["rank"], r["num"]) for r in rows] == [(1, 5), (2, 8)]
    assert all(r["rank_verified"] is True and r["rank_check"] == "morning" for r in rows)
    _seal(folder, ".snapshot-late.tmp", "2026-11-21T10:10:00+11:00", LATER_RANK)  # 已寫 manifest、未改名
    rows = F.picks_for_meeting(folder, "2026-11-21")
    assert [r["num"] for r in rows] == [5, 8] and rows[0]["rank_check"] == "morning"


def test_i363_frozen_races_never_gain_other_picks(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    folder = _meeting(tmp_path, PRICE, {})
    _seal(folder, "morning", "2026-11-21T10:05:00+11:00", OLD_RANK)
    saved = tmp_path / "picks.jsonl"
    for old in ([{"meeting": folder.name, "day": "2026-11-21", "race": 5, "num": 8, "rank": 1}],
                [{"meeting": folder.name, "day": "2026-11-21", "race": 5, "num": n, "rank": rank}
                 for rank, n in ((1, 8), (2, 3))]):
        original = "".join(json.dumps(row) + "\n" for row in old)
        saved.write_text(original)
        assert F.freeze(saved, until="2026-11-21") == 0
        assert F.freeze(saved, until="2026-11-21") == 0
        assert saved.read_text() == original


def test_i363_snapshot_directory_io_failure_falls_back(tmp_path, monkeypatch):
    folder = _meeting(tmp_path, PRICE, {})
    _seal(folder, "morning", "2026-11-21T10:05:00+11:00", OLD_RANK)
    original = Path.iterdir
    def broken(path):
        if path.name == "_prediction_snapshots":
            raise PermissionError("測試")
        return original(path)
    monkeypatch.setattr(Path, "iterdir", broken)
    rows = F.picks_for_meeting(folder, "2026-11-21")
    assert [r["num"] for r in rows] == [8, 3]
    assert all(r["rank_verified"] is False for r in rows)


def test_i363_parses_verified_bytes_without_second_read(tmp_path, monkeypatch):
    folder = _meeting(tmp_path, PRICE, {})
    snap = _seal(folder, "morning", "2026-11-21T10:05:00+11:00", OLD_RANK)
    original = Path.read_text
    def changed(path, *args, **kwargs):
        if path.parent == snap and path.name.endswith("Auto_Analysis.md"):
            return LATER_RANK
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, "read_text", changed)
    rows = F.picks_for_meeting(folder, "2026-11-21")
    assert [r["num"] for r in rows] == [5, 8]
    assert all(r["rank_verified"] is True for r in rows)


def test_i363_read_failure_and_equal_time(tmp_path, monkeypatch):
    folder = _meeting(tmp_path, PRICE, {})
    snap = _seal(folder, "same", "2026-11-21T10:17:00+11:00", OLD_RANK)
    assert [r["num"] for r in F.picks_for_meeting(folder, "2026-11-21")] == [5, 8]
    original = Path.read_bytes
    def broken(path):
        if path.parent == snap and path.name.endswith("Auto_Analysis.md"):
            raise OSError("測試")
        return original(path)
    monkeypatch.setattr(Path, "read_bytes", broken)
    rows = F.picks_for_meeting(folder, "2026-11-21")
    assert [r["num"] for r in rows] == [8, 3]
    assert all(not r["rank_verified"] and r["rank_check"].startswith("snapshot_corrupt:") for r in rows)


def test_i363_new_race_freezes_both_picks_once(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    folder = _meeting(tmp_path, PRICE, {})
    _seal(folder, "morning", "2026-11-21T10:05:00+11:00", OLD_RANK)
    saved = tmp_path / "picks.jsonl"
    assert F.freeze(saved, until="2026-11-21") == 2
    assert [(r["rank"], r["num"]) for r in map(json.loads, saved.read_text().splitlines())] == [(1, 5), (2, 8)]
    assert F.freeze(saved, until="2026-11-21") == 0


def test_betfair_place_above_win_is_bad_data(tmp_path):
    folder = _meeting(tmp_path, {"2026-11-21T10:00:00|morning-refresh": {"8": ["1.6", "1.06"], "3": ["6", "2"]}},
                      {"2026-11-21T10:05:00|morning-refresh": {"graffititycoon": [1.12, 2.34]}})
    row = next(r for r in F.picks_for_meeting(folder, "2026-11-21") if r["num"] == 8)
    assert row["bf_bad"] and row["bf_place"] is None


def test_no_pair_outside_window(tmp_path):
    folder = _meeting(tmp_path, {"2026-11-21T10:00:00|morning-refresh": {"8": ["1.6", "1.06"], "3": ["6", "2"]}},
                      {"2026-11-21T11:00:00|morning-refresh": {"graffititycoon": [1.8, 1.15]}})
    assert all(r["bf_key"] is None for r in F.picks_for_meeting(folder, "2026-11-21"))


def _settled(day, overlay, placed, price=2.0):
    return {"day": day, "overlay": overlay, "placed": placed, "won": False,
            "sb_place": price, "bf_place": price / (1.2 if overlay else 1.0),
            "sb_win": None, "place_return": price if placed else 0.0, "win_return": 0.0}


def test_evaluate_pass_needs_both_overlay_profit_and_gap():
    rows = []
    for d in range(30):
        day = f"2026-12-{d + 1:02d}"
        rows += [_settled(day, True, True), _settled(day, True, True), _settled(day, True, False)]   # +33%
        rows += [_settled(day, False, True), _settled(day, False, False), _settled(day, False, False)]  # −33%
    ev = F.evaluate(rows)
    assert ev["verdict"] == "PASS" and ev["overlay"]["place_roi_ci"][0] > 0 and ev["diff_ci"][0] > 0
    flat = [dict(r, overlay=not r["overlay"]) for r in rows]
    assert F.evaluate(flat)["verdict"] == "REJECT"


def test_status_is_blind_until_target_then_frozen(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    picks = tmp_path / "picks.jsonl"
    picks.write_text("")
    status_path = tmp_path / "status.json"
    rows = [_settled(f"2026-12-{d % 28 + 1:02d}", True, d % 2 == 0) for d in range(F.TARGET - 1)]
    monkeypatch.setattr(F, "settle", lambda _rows, _folders: rows)
    st = F.status(picks, status_path)
    assert "evaluation" not in st and "place_roi" not in json.dumps(st)   # 盲測：未夠數冇 ROI
    rows.append(_settled("2026-12-01", True, True))
    st = F.status(picks, status_path)
    first = st["evaluation"]
    rows.extend(_settled("2026-12-02", True, False) for _ in range(500))
    assert F.status(picks, status_path)["evaluation"] == first           # 判咗就凍結


def test_persistence_needs_a_later_snapshot_and_terms_match(tmp_path, monkeypatch):
    """Astra 2026-11-25：幾十秒後嘅 rebuild 唔算「之後」；位置規則唔同要標出嚟。"""
    import json as _json
    import au_sb_betfair_forward as F
    folder = tmp_path / "2026-11-24 Tamworth Race 1-8"
    folder.mkdir()
    hist = {"1": {"2026-11-24T10:05:00|morning-refresh": {"3": [3.0, 1.5]},
                  "2026-11-24T10:05:40|morning-rebuild": {"3": [3.0, 1.5]},
                  "2026-11-24T10:40:00|morning-refresh": {"3": [2.6, 1.3]}}}
    (folder / "odds_history.json").write_text(_json.dumps(hist))
    monkeypatch.setattr(F, "_PLACE_TERMS", {("2026-11-24", "tamworth", 1): 2})
    r = {"meeting": folder.name, "day": "2026-11-24", "race": 1, "num": 3,
         "sb_key": "2026-11-24T10:05:00|morning-refresh", "sb_place": 1.5, "bf_place": 1.3}
    e = F.execution_fields(folder, r, pays=3)
    assert e["sb_place_next"] == 1.3          # 跳過 40 秒後嘅 rebuild，攞 35 分鐘後嗰張
    assert e["persisted"] is False            # 1.3 / 1.3 < 1.10
    assert e["terms_match"] is False and e["bf_place_winners"] == 2


def test_new_year_live_archive_and_status_share_meeting_calendar(tmp_path, monkeypatch):
    import wongchoi_paths as paths
    monkeypatch.setattr(paths, "AU_RACING", tmp_path)
    old = tmp_path / "Archive" / "2026-12-31 Sample Race 1-7"
    new = tmp_path / "2027-01-01_Sample_Race_1"
    for folder in (old, new, tmp_path / "2027-01-02 Future", tmp_path / "2026-11-16 Before",
                   tmp_path / "2026-12-32 Invalid", tmp_path / "2026-12-31x"):
        folder.mkdir(parents=True)
    monkeypatch.setattr(F, "picks_for_meeting",
                        lambda folder, day: [{"meeting": folder.name, "day": day, "race": 1, "num": 3}])
    saved = tmp_path / "picks.jsonl"
    assert F.freeze(saved, until="2026-12-31") == 1
    assert F.freeze(saved, until="2027-01-01") == 1
    assert F.freeze(saved, until="2027-01-01") == 0
    frozen = [json.loads(r)["meeting"] for r in saved.read_text().splitlines()]
    assert frozen == [old.name, new.name]
    found = []
    def settle(rows, folders):
        found.extend(folders[r["meeting"]] for r in rows)
        return []
    monkeypatch.setattr(F, "settle", settle)
    st = F.status(saved, tmp_path / "status.json")
    assert found == [old, new]
    assert "evaluation" not in st


def test_market_files_reused_inside_one_settlement_only(tmp_path, monkeypatch):
    import au_reflect_notify as R
    day = "2027-01-01"
    folder = tmp_path / (day + " Sample Race 1-7")
    folder.mkdir()
    rows = [{"meeting": folder.name, "race": 1, "day": day, "num": n, "sb_win": 3., "sb_place": 1.6,
             "bf_place": 1.4, "sb_key": day + "T10:05:00|morning-refresh"} for n in (3, 7)]
    reads = []
    monkeypatch.setattr(F, "_results", lambda p: {1: {3: 2, 7: 1}})
    monkeypatch.setattr(R, "field_size", lambda p, n: reads.append("size") or 8)
    def terms(days):
        assert days == {day}
        reads.append("terms")
        return {(day, "sample", 1): 3}
    monkeypatch.setattr(F, "_place_terms", terms)
    original = F._sb_history
    monkeypatch.setattr(F, "_sb_history", lambda p: reads.append("history") or original(p))
    for price in (1.3, 1.7):
        hist = {"1": {day + "T10:40:00|morning-refresh": {"3": [3, price], "7": [3, 1.4]}}}
        (folder / "odds_history.json").write_text(json.dumps(hist))
        settled = F.settle(rows, {folder.name: folder})
        assert [x["num"] for x in settled] == [3, 7]
        assert [x["sb_place_next"] for x in settled] == [price, 1.4]
        assert all(x["terms_match"] for x in settled)
        assert sorted(reads) == ["history", "size", "terms"]
        reads.clear()


def test_place_terms_date_filter_and_last_valid_winners(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(F.HERE.parent / "au_wong_choi_auto" / "scripts"))
    import au_bsp
    days = ["2026-12-31", "2027-01-01"]
    for day in days:
        folder = tmp_path / day
        folder.mkdir()
        cat = [{"market": "w", "name": "R1 1100m", "type": "WIN", "event_id": "v", "start": day},
               {"market": "p", "venue": "Sample", "type": "PLACE", "event_id": "v", "start": day}]
        (folder / "catalogue.jsonl").write_text("\n".join(map(json.dumps, cat)))
        (folder / "snapshots.jsonl").write_text(
            '{"market":"p","winners":3}\nbad\n{"market":"p","winners":2}\n{"market":"p","winners":0}\n')
    expected = {(day, "sample", 1): 2 for day in days}
    assert au_bsp.place_terms(tmp_path) == expected
    visited = []
    read = au_bsp._snapshot_winners
    monkeypatch.setattr(au_bsp, "_snapshot_winners", lambda f: visited.append(f.parent.name) or read(f))
    assert au_bsp.place_terms(tmp_path, days={days[1]}) == {(days[1], "sample", 1): 2}
    assert visited == [days[1]]
    assert au_bsp.place_terms(tmp_path, days=set()) == {}
    assert visited == [days[1]]


def test_blend_receipt_does_not_change_this_tests_picks(tmp_path):
    """收據式（K187）：EXP-20261121-31 照讀純引擎分析檔頭兩選；有效收據喺隔籬都唔影響。"""
    import datetime as dt
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "shared_racing/tests"))
    import blend_fixture as BF

    folder = tmp_path / "2026-11-21 Kembla Grange Race 1-1"
    now = dt.datetime(2026, 11, 20, 22, tzinfo=dt.timezone.utc)
    BF.blended_meeting(folder, now=now, start=now + dt.timedelta(hours=3))
    assert BF.R.official(folder, 1).ranks["4"] == 1                 # 收據將 4 號推上首選
    hist = {"1": {"2026-11-21T10:00:00|morning-refresh": {"1": ["2", "1.2"], "4": ["9", "3"]}}}
    (folder / "odds_history.json").write_text(json.dumps(hist))
    (folder / "betfair_odds_history.json").write_text("{}")
    assert F.B.top_two(folder, 1) == [(1, "H1"), (2, "H2")]
    assert [(r["rank"], r["num"]) for r in F.picks_for_meeting(folder, "2026-11-21")] == [(1, 1), (2, 2)]
    assert F.B.official_top_two(folder, 1)[0] == (4, "H4")           # 落注建議跟官方排名；呢個 forward 唔跟


def test_i363_interrupted_write_does_not_freeze_half_a_race(tmp_path, monkeypatch):
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    folder = _meeting(tmp_path, PRICE, {})
    saved = tmp_path / "picks.jsonl"
    original = Path.open

    class Interrupted:
        def __init__(self, handle):
            self.handle = handle
            self.count = 0
        def __enter__(self):
            self.handle.__enter__()
            return self
        def __exit__(self, *args):
            return self.handle.__exit__(*args)
        def write(self, value):
            self.count += 1
            if self.count == 2:
                raise OSError("模擬寫入中斷")
            return self.handle.write(value)

    def broken(path, *args, **kwargs):
        handle = original(path, *args, **kwargs)
        return Interrupted(handle) if path == saved and args and args[0] == "a" else handle

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", broken)
        try:
            F.freeze(saved, until="2026-11-21")
        except OSError:
            pass
    F.freeze(saved, until="2026-11-21")
    assert [r["rank"] for r in map(json.loads, saved.read_text().splitlines())] == [1, 2]
    assert F.freeze(saved, until="2026-11-21") == 0


def test_i363_snapshot_identity_must_match_meeting(tmp_path):
    folder = _meeting(tmp_path, PRICE, {})
    snap = _seal(folder, "morning", "2026-11-21T10:05:00+11:00", OLD_RANK)
    manifest = snap / "manifest.json"
    original = json.loads(manifest.read_text())
    for change in ({"event_id": "另一場"}, {"domain": "hkjc"}, {"event_id": None}):
        manifest.write_text(json.dumps({**original, **change}))
        rows = F.picks_for_meeting(folder, "2026-11-21")
        assert [r["num"] for r in rows] == [8, 3]
        assert all(not r["rank_verified"] for r in rows)
    manifest.write_text(json.dumps(original))
    assert all(r["rank_verified"] for r in F.picks_for_meeting(folder, "2026-11-21"))


def test_i363_atomic_replace_failure_preserves_old_records(tmp_path, monkeypatch):
    import pytest
    import wongchoi_paths
    monkeypatch.setattr(wongchoi_paths, "AU_RACING", tmp_path)
    _meeting(tmp_path, PRICE, {})
    saved = tmp_path / "picks.jsonl"
    old = json.dumps({"meeting": "舊場", "race": 1, "rank": 1}) + "\n"
    saved.write_text(old)
    with monkeypatch.context() as patch:
        def broken(*_args):
            raise OSError("模擬替換失敗")
        patch.setattr(F.os, "replace", broken)
        with pytest.raises(OSError):
            F.freeze(saved, until="2026-11-21")
    assert saved.read_text() == old
    assert not list(tmp_path.glob(".picks.jsonl.*"))
    assert F.freeze(saved, until="2026-11-21") == 2
    assert F.freeze(saved, until="2026-11-21") == 0
    assert saved.read_text().startswith(old)
