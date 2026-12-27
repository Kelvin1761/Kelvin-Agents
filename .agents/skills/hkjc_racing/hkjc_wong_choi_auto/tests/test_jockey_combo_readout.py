"""人馬紀錄顯示唔可以張冠李戴（2026-12-01：鋼鐵安防換上紀仁安，讀數寫咗黃寶妮嘅 4 仗）。"""
from __future__ import annotations

from datetime import date

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
AUTO = ROOT / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
sys.path.insert(0, str(AUTO))

from hkjc_racing_engine.engine_core import RacingEngine  # noqa: E402
from hkjc_racing_engine.jockey_history import prior_rides_with_horse  # noqa: E402
from hkjc_racing_engine.tags import _first_ride_tag  # noqa: E402

BLOCK = """人馬組合統計 [V5.3 近2季]:**
  今場騎師: {jockey}
  📊 騎師×此馬歷史 (近2季 11 場: 04/02/26 → 11/11/26):
  | 騎師 | 場次 | 勝 | 入Q | 上名 | 平均名次 | 勝率 | 位率 |
  |------|------|---|-----|------|----------|------|------|
  | 黃寶妮 | 4 | 0 | 1 | 1 | 6.8 | 0.0% | 25.0% |
  | 梁家俊 | 4 | 0 | 0 | 0 | 9.8 | 0.0% | 0.0% |
  | 周俊樂 | 1 | 0 | 0 | 1 | 3.0 | 0.0% | 100.0% |
  近6場騎師歷史:
  | # | 日期 | 騎師 | 名次 | 備注 |
  |---|------|------|------|------|
  | 1 | 11/11/26 | 周俊樂 | 3 |  |
  | 2 | 21/10/26 | 黃寶妮 | 9 | ← 換騎 |
"""


def _horse(jockey: str, prior: int | None = None, note: str | None = None) -> dict:
    data = {"jockey_combo_block": BLOCK.format(jockey=jockey)}
    if prior is not None:
        data["jockey_prior_rides"] = prior
        data["jockey_prior_rides_for"] = jockey
    if note is not None:
        data["jockey_change_note"] = note
    return {"horse_name": "鋼鐵安防", "jockey": jockey, "trainer": "徐雨石", "_data": data}


def _reason(jockey: str, prior: int | None = None, note: str | None = None) -> str:
    horse = _horse(jockey, prior, note)
    engine = RacingEngine(horse, {"venue": "跑馬地", "distance": "1200m"})
    rows = engine._data_readout({}, {"race_shape": 60.0, "trainer_signal": 60.0})
    return next(r["reason"] for r in rows if "／" in str(r.get("value", "")) and "徐雨石" in str(r.get("value", "")))


def test_new_jockey_without_record_does_not_borrow_another_jockeys_row() -> None:
    reason = _reason("紀仁安", prior=0)
    assert "4仗" not in reason and "黃寶妮" not in reason
    assert "首次策騎此駒" in reason


def test_rode_before_two_seasons_is_not_called_first() -> None:
    reason = _reason("紀仁安", prior=3)
    assert "首次" not in reason and "近兩季未有合作（曾策此駒3次）" in reason


def test_one_standard_structured_field_or_legacy_note() -> None:
    assert prior_rides_with_horse(_horse("紀仁安", prior=0)) == 0
    assert prior_rides_with_horse(_horse("紀仁安", note="今仗轉用騎師紀仁安（與此駒首次合作）")) == 0
    assert prior_rides_with_horse(_horse("紀仁安", note="今仗轉用騎師紀仁安（曾策此駒2次，1勝）")) == 2
    assert prior_rides_with_horse(_horse("紀仁安")) is None


def test_first_ride_label_is_unscored_note() -> None:
    tags = _first_ride_tag(_horse("紀仁安", prior=0))
    assert [t["label"] for t in tags] == ["首次策騎"]
    assert tags[0]["scored"] is False and "未入分" in tags[0]["why"]
    assert _first_ride_tag(_horse("紀仁安", prior=2)) == []
    assert _first_ride_tag(_horse("紀仁安")) == []


def test_returning_jockey_still_shows_own_record() -> None:
    reason = _reason("黃寶妮")
    assert "4仗0勝1上名" in reason


def test_stale_table_header_and_partial_name_do_not_match():
    horse = _horse("紀仁安 (-3)")
    horse["_data"]["jockey_combo_block"] = BLOCK.format(jockey="黃寶妮")
    engine = RacingEngine(horse, {})
    assert engine._jockey_combo_detail()["row"] is None
    horse["jockey"] = "黃寶"
    assert RacingEngine(horse, {})._jockey_combo_detail()["row"] is None
    horse["jockey"] = "黃寶妮 (-3)"
    assert RacingEngine(horse, {})._jockey_combo_detail()["row"]["jockey"] == "黃寶妮"


def test_old_rider_values_and_notes_are_not_reused():
    horse = _horse("黃寶妮", prior=0, note="今仗轉用騎師紀仁安（與此駒首次合作）")
    horse["_data"]["jockey_prior_rides_for"] = "紀仁安"
    assert prior_rides_with_horse(horse) is None
    assert _first_ride_tag(horse) == []
    del horse["_data"]["jockey_prior_rides_for"]
    assert prior_rides_with_horse(horse) is None


def test_rescore_clears_old_change_when_rider_returns(monkeypatch):
    import hkjc_auto_orchestrator as auto
    horse = _horse("黃寶妮", prior=0, note="今仗轉用騎師紀仁安（與此駒首次合作）")
    horse["_data"]["jockey_prior_rides_for"] = "紀仁安"
    horse["trackwork"] = {"horseid": "A123"}
    monkeypatch.setattr(auto, "_get_profile_scraper", lambda: lambda _: {"entries": [{"jockey": "黃寶妮"}]})
    auto._enrich_profile_history({"1": horse})
    assert all(k not in horse["_data"] for k in ("jockey_prior_rides", "jockey_prior_rides_for", "jockey_change_note"))
    assert _first_ride_tag(horse) == []


def test_profile_history_uses_racecard_id_without_trackwork(monkeypatch):
    import hkjc_auto_orchestrator as auto
    seen = []
    def scrape(hid):
        seen.append(hid)
        return {'entries': [{'date': '14/11/2026', 'venue_track': '沙田草地'}]}
    monkeypatch.setattr(auto, '_get_profile_scraper', lambda: scrape)
    horse = {'hkjc_horse_id': 'HK_2026_M123'}
    auto._enrich_profile_history({'1': horse}, as_of_date=date(2026, 12, 3))
    assert seen == ['HK_2026_M123']
    assert horse['_data']['hk_history'][0]['surface'] == '田草'


def test_claiming_jockey_matches_recent_and_legacy_records():
    horse = _horse("周俊樂 (-2)")
    engine = RacingEngine(horse, {})
    assert engine._current_jockey_horse_record()["starts"] == 1
    assert not engine._is_jockey_changed()
    horse["_data"]["jockey_combo_block"] = BLOCK.split("  近6場騎師歷史:")[0].format(jockey="周俊樂 (-2)")
    assert RacingEngine(horse, {})._current_jockey_horse_record()["starts"] == 1



def test_legacy_rows_merge_claim_variants():
    horse = _horse("周俊樂 (-2)")
    horse["_data"]["jockey_combo_block"] = """| 周俊樂 | 2 | 1 | 1 | 1 | 4.0 | 50% | 50% |
| 周俊樂 (-2) | 1 | 0 | 1 | 1 | 7.0 | 0% | 100% |"""
    record = RacingEngine(horse, {})._current_jockey_horse_record()
    assert record["starts"] == 3 and record["wins"] == 1 and record["places"] == 2
    assert record["avg_finish"] == 5
    assert abs(record["place_rate"] - 200 / 3) < 1e-9


def test_exclusion_removes_actual_best_and_claim_variant():
    horse = _horse("周俊樂")
    horse["_data"]["jockey_combo_block"] = """| 黃寶妮 | 2 | 2 | 2 | 2 | 1 | 100% | 100% |
| 黃寶妮 (-2) | 1 | 1 | 1 | 1 | 1 | 100% | 100% |
| 黃寶 | 1 | 0 | 0 | 0 | 5 | 0% | 0% |"""
    engine = RacingEngine(horse, {})
    assert engine._best_jockey_for_horse()["jockey"] == "黃寶妮"
    assert engine._best_jockey_for_horse(exclude=[" 黃寶妮 (-3) "])["jockey"] == "黃寶"


def test_overlay_normalizes_top_table_and_both_riders(monkeypatch):
    from datetime import date
    from hkjc_racing_engine import overlays
    monkeypatch.setattr(overlays, "_jockey_wins_by_day", lambda _: {
        date(2026, 11, 1): {"周俊樂": 3, "周俊樂 (-2)": 2, "黃寶妮": 1}})
    horse = _horse("周俊樂 (-2)")
    engine = RacingEngine(horse, {"race_date": "2026-12-01"})
    result = overlays.evaluate_overlays(engine)
    assert result["top_jockey_today"]["value"] == 1
    assert "5 勝" in result["top_jockey_today"]["evidence"]
    assert result["top_jockey_upgrade"]["value"] == 0


def test_rating_snapshot_identity_chronology_and_clearing(monkeypatch):
    from datetime import date
    import hkjc_auto_orchestrator as auto
    hid = 'HK_2020_A123'
    entries = [{'date': f'{d:02}/11/2026', 'race_date_full': f'2026/11/{d:02}', 'placing_raw': '2', 'rating': d} for d in range(1, 11)]
    entries += [{'date': '20/12/2026', 'placing_raw': '1', 'rating': 99}] * 2
    entries += [{'date': '19/12/2026', 'placing_raw': 'WV', 'rating': 99}]
    profile = {'horse_id': hid, 'entries': entries}
    monkeypatch.setattr(auto, '_get_profile_scraper', lambda: lambda _: profile)
    horse = {'hkjc_horse_id': hid, 'trackwork': {'horseid': hid}, '_data': {}}
    auto._enrich_profile_history({'1': horse}, as_of_date=date(2026, 12, 20))
    snapshot = horse['_data']['rating_history']
    assert snapshot['horse_id'] == hid
    assert [r['rating'] for r in snapshot['entries']] == list(range(10, 2, -1))
    entries.append(entries[0].copy())
    auto._enrich_profile_history({'1': horse}, as_of_date=date(2026, 12, 20))
    assert 'rating_history' not in horse['_data']
    entries.pop()
    profile['horse_id'] = 'HK_2021_B123'
    auto._enrich_profile_history({'1': horse}, as_of_date=date(2026, 12, 20))
    assert 'rating_history' not in horse['_data']
