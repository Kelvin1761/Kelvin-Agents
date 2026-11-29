"""Odds-only updates must invalidate cache and leave model outputs intact."""
import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_static as G
from services.au_market_odds import enrich_au_market_odds
from models.race import Region


def test_morning_prices_reach_cards_with_unchanged_analysis(tmp_path):
    report = tmp_path / "Race_1_Auto_Analysis.md"
    report.write_text("unchanged scored report")
    meeting = SimpleNamespace(region=Region.AU, date="2026-10-16", folder_paths={"Kelvin": str(tmp_path)})
    horse = SimpleNamespace(horse_number=1, ability_score=71.2, rank=2,
                            market_win_odds=None, market_place_odds=None,
                            market_win_prob=0.2)
    race = SimpleNamespace(race_number=1, horses=[horse])
    before = G._source_fingerprint(meeting)
    (tmp_path / "odds_history.json").write_text(json.dumps({"1": {
        "2026-10-15T23:00:00|analysis": {"1": ["5", "2"]},
        "2026-10-16T10:00:00|morning-refresh": {"1": ["3", "1.4"], "99": ["2", "1.2"]},
        "2026-10-17T10:00:00|morning-refresh": {"1": ["2", "1.2"]}}}))
    assert G._source_fingerprint(meeting) != before
    enrich_au_market_odds(meeting, {"Kelvin": [race]}, now=datetime(2026, 10, 16, 11, tzinfo=ZoneInfo("Australia/Sydney")))
    assert (horse.market_win_odds, horse.market_place_odds) == (3, 1.4)
    assert (horse.ability_score, horse.rank, horse.market_win_prob) == (71.2, 2, 0.2)
    assert horse.market_odds_captured_at.startswith("2026-10-16T10:00:00")
    assert len(race.horses) == 1 and report.read_text() == "unchanged scored report"


def test_corrupt_odds_history_does_not_erase_existing_report_prices(tmp_path):
    (tmp_path / "odds_history.json").write_text("[]")
    meeting = SimpleNamespace(region=Region.AU, date="2026-10-16", folder_paths={"Kelvin": str(tmp_path)})
    horse = SimpleNamespace(horse_number=1, market_win_odds=3, market_place_odds=1.5)
    enrich_au_market_odds(meeting, {"Kelvin": [SimpleNamespace(race_number=1, horses=[horse])]})
    assert (horse.market_win_odds, horse.market_place_odds) == (3, 1.5)


def test_betfair_display_prices_matched_by_name_and_never_touch_sportsbet(tmp_path):
    from services.au_market_odds import enrich_betfair_odds
    (tmp_path / "betfair_odds_history.json").write_text(json.dumps({
        "2026-10-15T22:00:00|analysis": {"dontbackdown": [9.0, 3.0]},
        "2026-10-16T10:00:00|morning-refresh": {"dontbackdown": [4.2, 1.8], "ironrebel": [None, 2.9]},
        "2026-10-17T10:00:00|morning-refresh": {"dontbackdown": [2.0, 1.1]}}))     # 未來 → 唔用
    meeting = SimpleNamespace(region=Region.AU, date="2026-10-16", folder_paths={"Kelvin": str(tmp_path)})
    a = SimpleNamespace(horse_number=1, horse_name="Don't Back Down", horse_name_en=None,
                        market_win_odds=5.0, market_place_odds=2.0)
    b = SimpleNamespace(horse_number=2, horse_name="鐵叛", horse_name_en="Iron Rebel",
                        market_win_odds=None, market_place_odds=None)
    c = SimpleNamespace(horse_number=3, horse_name="Nobody", horse_name_en=None)
    before = G._source_fingerprint(meeting)
    enrich_betfair_odds(meeting, {"Kelvin": [SimpleNamespace(race_number=1, horses=[a, b, c])]},
                        now=datetime(2026, 10, 16, 11, tzinfo=ZoneInfo("Australia/Sydney")))
    assert (a.betfair_win_odds, a.betfair_place_odds) == (4.2, 1.8)
    assert a.betfair_odds_captured_at.startswith("2026-10-16T10:00:00")
    assert (b.betfair_win_odds, b.betfair_place_odds) == (None, 2.9)
    assert not hasattr(c, "betfair_win_odds")
    assert (a.market_win_odds, a.market_place_odds) == (5.0, 2.0)          # Sportsbet 照舊
    (tmp_path / "betfair_odds_history.json").write_text("{}")
    assert G._source_fingerprint(meeting) != before                         # 新 Betfair 價會令 cache 失效


def test_misfiled_snapshot_is_skipped_and_previous_price_shown(tmp_path):
    """2026-11-21 Kembla Grange R5：早更快照其實係另一場嘅價（raceId 次序 ≠ 場號）。
    馬號大多唔喺出賽名單 = 入錯場 → dashboard 唔揀，退返上一個合格快照（同落注單同一個守衛）。"""
    meeting = SimpleNamespace(region=Region.AU, date="2026-11-21", folder_paths={"Kelvin": str(tmp_path)})
    horses = [SimpleNamespace(horse_number=n, market_win_odds=None, market_place_odds=None) for n in (1, 2, 8)]
    race = SimpleNamespace(race_number=5, horses=horses)
    (tmp_path / "odds_history.json").write_text(json.dumps({"5": {
        "2026-11-20T22:00:00|analysis": {"1": ["4", "1.8"], "2": ["6", "2.2"], "8": ["1.6", "1.06"]},
        "2026-11-21T09:00:00|morning-refresh": {"8": ["11", "3.4"], "10": ["3", "1.5"],
                                                "11": ["5", "2"], "12": ["7", "2.5"]}}}))
    enrich_au_market_odds(meeting, {"Kelvin": [race]}, now=datetime(2026, 11, 21, 12, tzinfo=ZoneInfo("Australia/Sydney")))
    assert (horses[2].market_win_odds, horses[2].market_place_odds) == (1.6, 1.06)
    assert horses[2].market_odds_captured_at.startswith("2026-11-20T22:00:00")


def test_small_field_writes_win_odds_without_place_while_larger_field_skips(tmp_path):
    """澳洲 ≤4 匹冇位置盤：4 匹場照寫獨贏同時間、位置留 None；8 匹場缺位置兩個都唔寫。"""
    now = datetime(2026, 11, 29, 11, tzinfo=ZoneInfo("Australia/Sydney"))

    small_dir = tmp_path / "small"
    small_dir.mkdir()
    small_horses = [SimpleNamespace(horse_number=n, market_win_odds=None, market_place_odds=None)
                    for n in range(1, 5)]
    (small_dir / "odds_history.json").write_text(json.dumps({
        "2": {"2026-11-29T10:00:00|morning-refresh": {
            str(n): [str(2.0 + n), None] for n in range(1, 5)
        }}
    }))
    small_meeting = SimpleNamespace(region=Region.AU, date="2026-11-29", folder_paths={"auto": str(small_dir)})
    enrich_au_market_odds(small_meeting, {"auto": [SimpleNamespace(race_number=2, horses=small_horses)]}, now=now)
    assert [(h.market_win_odds, h.market_place_odds) for h in small_horses] == [
        (3.0, None), (4.0, None), (5.0, None), (6.0, None)
    ]
    assert all(h.market_odds_captured_at.startswith("2026-11-29T10:00:00") for h in small_horses)

    big_dir = tmp_path / "big"
    big_dir.mkdir()
    big_horses = [SimpleNamespace(horse_number=n, market_win_odds=None, market_place_odds=None)
                  for n in range(1, 9)]
    (big_dir / "odds_history.json").write_text(json.dumps({
        "3": {"2026-11-29T10:00:00|morning-refresh": {
            str(n): [str(2.0 + n), None] for n in range(1, 9)
        }}
    }))
    big_meeting = SimpleNamespace(region=Region.AU, date="2026-11-29", folder_paths={"auto": str(big_dir)})
    enrich_au_market_odds(big_meeting, {"auto": [SimpleNamespace(race_number=3, horses=big_horses)]}, now=now)
    assert all(h.market_win_odds is None and h.market_place_odds is None for h in big_horses)
    assert all(not hasattr(h, "market_odds_captured_at") for h in big_horses)
