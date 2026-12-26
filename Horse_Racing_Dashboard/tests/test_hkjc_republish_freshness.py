"""由已發佈快照再出版（即場賽果、release）嗰陣，HKJC 賠率同即場形勢唔可以停喺舊版。"""
import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import generate_static as G
from services import hkjc_live_odds as live
from services.hkjc_insights import build_insights
from test_hkjc_insights import _mixed_results

HK = timezone(timedelta(hours=8))
DAY = datetime.now(HK).date().isoformat()
NAMES = {1: "甲", 2: "乙"}


def _snap(clock, prices, pre_race=True):
    return {"captured_at": f"{DAY}T{clock}:00+08:00", "races": {"1": {"pre_race": pre_race, "runners": {
        str(n): {"win": w, "place": p} for n, (w, p) in prices.items()}}}}


def _card(tmp_path, snaps, names=NAMES, **identity):
    folder = tmp_path / f"{DAY}_ShaTin"
    folder.mkdir(exist_ok=True)
    (folder / "Race_1_Logic.json").write_text(json.dumps({"horses": {str(n): {"horse_name": x} for n, x in names.items()}}))
    (folder / "HKJC_Odds_History.json").write_text(json.dumps(
        {"platform": "hkjc", "date": DAY, "venue": "沙田", "snapshots": snaps, **identity}))
    return folder


def _published(win=3.5, at="08:00"):
    meeting = {"date": DAY, "venue": "ShaTin", "region": "hkjc"}
    horses = [{"horse_number": n, "horse_name": x, "raw_text": f"{x}嘅分析", "market_win_odds": win, "market_place_odds": 1.5,
               "market_odds_captured_at": f"{DAY}T{at}:00+08:00"} for n, x in NAMES.items()]
    return {"meetings": [meeting], "consensus": {}, "roi": {}, "races": {f"{DAY}|ShaTin": {
        "meeting": dict(meeting), "races_by_analyst": {"Kelvin": [{"race_number": 1, "horses": horses}]}}}}


def _horses(data):
    return data["races"][f"{DAY}|ShaTin"]["races_by_analyst"]["Kelvin"][0]["horses"]


NEW = ("08:15", {1: (8.2, 2.6), 2: (4.0, 1.7)})


def _build(tmp_path, base, folder, insights):
    """行真 main()；只截走要真資料根嘅外部來源。"""
    source, out = tmp_path / "base.json", tmp_path / "out.json"
    if base is not None:
        source.write_text(json.dumps(base, ensure_ascii=False))
    argv = ["generate_static.py", "--from-snapshot", str(source), "--output-json", str(out),
            "--output-html", str(tmp_path / "index.html")]
    feed = {"schema_version": 2, "validation_status": "valid", "sports": {}}
    inlined = {}
    real = G.pack_for_transport

    def keep(data):
        inlined.setdefault("page", copy.deepcopy(data))
        return real(data)

    with patch.object(sys, "argv", argv), patch.object(G, "build_multisport_feed", return_value=feed), \
            patch.object(G, "export_hkjc_insights", return_value=insights), patch.object(G, "pack_for_transport", side_effect=keep), \
            patch.object(G, "discover_meetings", return_value=[G._hkjc_meeting_from_directory(folder)]):
        G.main()
    source.write_bytes(out.read_bytes())       # 下一輪以呢份做底
    return inlined["page"], G.load_snapshot(out)


def test_republish_from_snapshot_shows_the_latest_price_in_html_and_json(tmp_path):
    folder = _card(tmp_path, [_snap("08:00", {1: (3.5, 1.5), 2: (3.5, 1.5)}), _snap(*NEW)])
    page, data = _build(tmp_path, _published(), folder, {"status": "unavailable"})
    for version in (page, data):
        assert [(h["market_win_odds"], h["market_place_odds"]) for h in _horses(version)] == [(8.2, 2.6), (4.0, 1.7)]
        assert _horses(version)[0]["market_odds_captured_at"] == f"{DAY}T08:15:00+08:00"
    assert _horses(data)[0]["raw_text"] == "甲嘅分析"


def test_insights_stay_equal_in_html_and_json_and_do_not_go_backwards(tmp_path):
    results = tmp_path / "results"
    path, payload = _mixed_results(results)
    folder = _card(tmp_path, [])
    today = datetime.fromisoformat("2026-11-04").date()
    page, data = _build(tmp_path, _published(), folder, build_insights(results, today=today))
    full = page["hkjc_insights"]
    assert len(full["meetings"][0]["races"]) == 2 and data["hkjc_insights"] == full

    path.write_text(json.dumps({"1": payload["1"]}))      # 第二輪來源缺一場
    page, data = _build(tmp_path, None, folder, build_insights(results, today=today))
    assert data["hkjc_insights"] == page["hkjc_insights"]
    assert [r["race"] for r in page["hkjc_insights"]["meetings"][0]["races"]] == [1, 2]
    assert page["hkjc_insights"]["stale"] is True


@pytest.mark.parametrize("change", [
    dict(names={1: "甲", 2: "另一匹"}), dict(date="2020-01-01"), dict(venue="跑馬地"), dict(platform="au"),
])
def test_price_is_not_moved_onto_another_card_or_horse(tmp_path, change):
    folder = _card(tmp_path, [_snap(*NEW)], **change)
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert data == _published()


@pytest.mark.parametrize("snaps", [
    [], [_snap("07:30", NEW[1])], [_snap("09:00", NEW[1], pre_race=False)], [_snap("08:15", {1: (8.2, 2.6), 9: (4.0, 1.7)})],
])
def test_older_closed_or_unknown_runner_prices_are_ignored(tmp_path, snaps):
    folder = _card(tmp_path, snaps)
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert data == _published()


def test_runner_without_a_new_price_loses_the_old_one(tmp_path):
    folder = _card(tmp_path, [_snap("08:15", {1: (8.2, 2.6)})])
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[1]["market_win_odds"] is None and _horses(data)[1]["market_odds_captured_at"] is None


def test_broken_or_missing_history_keeps_the_published_price(tmp_path, capsys):
    folder = _card(tmp_path, [])
    data = _published()
    (folder / "HKJC_Odds_History.json").write_text("{")
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert data == _published() and "賠率冇更新" in capsys.readouterr().out
    (folder / "HKJC_Odds_History.json").unlink()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert data == _published()


def test_finished_days_are_left_alone(tmp_path):
    folder = _card(tmp_path, [_snap(*NEW)])
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)], now=datetime.now(timezone.utc) + timedelta(days=2))
    assert data == _published()


@pytest.mark.parametrize("name", ["HKJC_Odds_History.json", "Race_1_Auto_Scoring.csv"])
def test_parse_cache_notices_new_prices_and_new_scores(tmp_path, name):
    folder = _card(tmp_path, [])
    meeting = G._hkjc_meeting_from_directory(folder)
    (folder / name).write_text("old")
    before = G._source_fingerprint(meeting)
    (folder / name).write_text("newer value")
    assert G._source_fingerprint(meeting) != before
