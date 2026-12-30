"""EXP-20261118-03：回放馬匹頁往績改讀存檔 —— 行原版 enrich、as-of、唔留低 horseid、唔上網。"""
from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
sys.path.insert(0, str(HERE.parents[1] / "hkjc_wong_choi_auto" / "scripts"))

import hkjc_auto_orchestrator as orch  # noqa: E402
import hkjc_history_replay_profile as rp  # noqa: E402


def _install(monkeypatch, entries, index):
    monkeypatch.setattr(rp, "_archive", lambda: entries)
    monkeypatch.setattr(rp, "_name_index", lambda: index)
    # Register the original values before install mutates the shared module.
    monkeypatch.setattr(orch, "_enrich_profile_history", orch._enrich_profile_history)
    monkeypatch.setattr(orch, "_get_profile_scraper", orch._get_profile_scraper)
    rp.install()


def test_replay_enrich_builds_history_as_of_and_restores(monkeypatch):
    entries = {"C127": [
        {"date": "05/02/2023", "venue_track": "沙田草地", "distance": 1400, "class_grade": "4", "placing": 2, "jockey": "A", "weight_carried": 120, "rating": 50},
        {"date": "15/01/2023", "venue_track": "跑馬地草地", "distance": 1200, "class_grade": "4", "placing": 5, "jockey": "A", "weight_carried": 120, "rating": 50},
        {"date": "01/01/2023", "venue_track": "沙田全天候跑道", "distance": 1650, "class_grade": "4", "placing": 1, "jockey": "B", "weight_carried": 118, "rating": 48},
    ]}
    horses = {"1": {"horse_name": "跑得威", "jockey": "A", "trackwork": {"x": 1}}, "2": {"horse_name": "冇紀錄", "jockey": "C"}}
    _install(monkeypatch, entries, {"跑得威": [("2023-01-15", "C127")]})
    orch._enrich_profile_history(horses, as_of_date=date(2023, 2, 1))
    hist = horses["1"]["_data"]["hk_history"]
    assert [h["date"] for h in hist] == ["2023-01-15", "2023-01-01"]       # 02-05 係之後，唔准見到
    assert [h["surface"] for h in hist] == ["谷草", "泥地"]
    assert horses["1"]["_data"]["prev_distance"] == 1200
    assert horses["1"]["trackwork"] == {"x": 1}                              # horseid 已還原
    assert "trackwork" not in horses["2"] and "_data" not in horses["2"]


def test_replay_scraper_never_uses_network(monkeypatch):
    import requests

    def boom(*a, **k):
        raise AssertionError("回放唔准上網")
    monkeypatch.setattr(requests, "get", boom)
    monkeypatch.setattr(rp, "_archive", lambda: {"C1": []})
    assert rp._scraper("C1")["entries"] == []


def test_card_ids_work_without_result_lookup_for_nonfinishers(monkeypatch):
    entries = {code: [{"date": "01/01/2024", "venue_track": "沙田全天候跑道",
                       "distance": 1200, "placing": 2}] for code in ("H227", "J120")}
    _install(monkeypatch, entries, {})
    def no_result_lookup():
        raise AssertionError("existing card ID must not depend on the result")
    monkeypatch.setattr(rp, "_name_index", no_result_lookup)
    for day, code in ((date(2024, 1, 24), "H227"), (date(2024, 7, 6), "J120")):
        horses = {"1": {"hkjc_horse_id": f"HK_2020_{code}"}}
        orch._enrich_profile_history(horses, as_of_date=day)
        assert horses["1"]["_data"]["hk_history"][0]["surface"] == "泥地"


def test_result_fallback_only_uses_strictly_earlier_races():
    index = {"跑得威": [("2021-01-01", "OLD1"), ("2023-01-15", "C127"), ("2023-02-01", "TODAY")]}
    assert rp._prior_id(index, "跑得威", "2023-02-01") == "C127"
    assert rp._prior_id(index, "跑得威", "2021-01-01") is None and rp._prior_id(index, "冇", "2023-02-01") is None


def test_archive_exposes_the_same_recorded_fields_as_live(tmp_path, monkeypatch):
    import gzip
    import json
    row = dict(date='01/01/2024', venue_track='沙田草地', pos='3 DH', draw='9',
               rating='75', actual_wt='126', lbw='1-1/2', win_odds='12.5',
               trainer='練', going='好', running_pos='3 2 3', finish_time='1.22.36',
               body_wt='1080', gear='B', distance='1400')
    path = tmp_path / 'dev.gz'
    with gzip.open(path, 'wt') as out:
        out.write(json.dumps(dict(horse_id='HK_2020_A001', runs=[row, dict(row, date='01/12/2023', pos='WX', win_odds='---')]))+'\n')
    monkeypatch.setattr(rp, 'ARCHIVE', path)
    rp._archive.cache_clear()
    try:
        a, w = rp._scraper('A001')['entries']
        assert (a['placing'], a['margin_raw'], a['barrier'], a['_win_odds']) == (3, '1-1/2', 9, 12.5)
        assert (a['trainer'], a['running_positions_raw'], a['gear']) == ('練', '3 2 3', 'B')
        assert w['placing_raw'] == 'WX' and w['_win_odds'] is None
    finally:
        rp._archive.cache_clear()
