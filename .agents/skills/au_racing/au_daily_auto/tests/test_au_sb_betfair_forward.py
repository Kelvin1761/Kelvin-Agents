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
    (folder / "Race_5_Logic.json").write_text(json.dumps({"horses": {
        str(n): {"python_auto": {"ability_score": score}} for n, score in [(8, 70), (3, 60), (5, 50)]}}))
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


def test_blended_race_still_uses_the_engine_top_two(tmp_path):
    """混合將 5 號推上頭位：呢個測試照用混合之前嘅頭兩選；冇混合就同以前一樣讀分析檔。"""
    folder = _meeting(tmp_path, {}, {})
    engine = {"8": ("Graffiti Tycoon", 66.0), "3": ("Iron Rebel", 63.0), "5": ("Nobody", 60.0)}
    path = folder / "Race_5_Logic.json"

    def write(delta):
        path.write_text(json.dumps({"horses": {n: {"horse_name": name, "python_auto": {
            "ability_score": raw + delta.get(n, 0), **({"model_blend_delta": delta[n]} if delta else {})}} for n, (name, raw) in engine.items()}}))
    write({})
    assert F.top_two(folder, 5) == F.B.top_two(folder, 5) == [(8, "Graffiti Tycoon"), (3, "Iron Rebel")]
    write({"8": -5.0, "3": -4.0, "5": 9.0})
    (folder / "Race_5_Auto_Analysis.md").write_text(RANK.replace("| 1 | 8 | Graffiti Tycoon |", "| 1 | 5 | Nobody |"))
    assert F.B.top_two(folder, 5)[0] == (5, "Nobody") and F.top_two(folder, 5) == [(8, "Graffiti Tycoon"), (3, "Iron Rebel")]


def test_missing_logic_does_not_freeze_unverified_markdown(tmp_path):
    (tmp_path / 'Race_5_Auto_Analysis.md').write_text(RANK)
    assert F.top_two(tmp_path, 5) == []


def test_applied_blend_with_no_deltas_cannot_fallback_to_markdown(tmp_path):
    folder = _meeting(tmp_path, {}, {})
    path = folder / 'Race_5_Logic.json'
    doc = json.loads(path.read_text())
    doc['python_auto_model_blend'] = {'applied': True}
    path.write_text(json.dumps(doc))
    assert F.top_two(folder, 5) == []
