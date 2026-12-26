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
DAY = "2026-12-26"
NAMES = {1: "甲", 2: "乙"}


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    from services import parser_hkjc
    instant = datetime.fromisoformat(f"{DAY}T12:00:00+08:00")
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)
    original = parser_hkjc.prerace_odds
    def fixed(payload, number, *, now=None):
        return original(payload, number, now=now or instant)
    monkeypatch.setattr(live, 'datetime', Clock)
    monkeypatch.setattr(live, 'prerace_odds', fixed)
    monkeypatch.setattr(parser_hkjc, 'prerace_odds', fixed)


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
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)], now=datetime.fromisoformat(f'{DAY}T12:00:00+08:00') + timedelta(days=2))
    assert data == _published()


@pytest.mark.parametrize("name", ["HKJC_Odds_History.json", "Race_1_Auto_Scoring.csv"])
def test_parse_cache_notices_new_prices_and_new_scores(tmp_path, name):
    folder = _card(tmp_path, [])
    meeting = G._hkjc_meeting_from_directory(folder)
    (folder / name).write_text("old")
    before = G._source_fingerprint(meeting)
    (folder / name).write_text("newer value")
    assert G._source_fingerprint(meeting) != before

@pytest.mark.parametrize('bad', ['price', 'flag', 'time'])
def test_malformed_odds_are_rejected_even_without_previous_timestamp(tmp_path, bad):
    snap = _snap(*NEW)
    if bad == 'price': snap['races']['1']['runners']['1']['win'] = '8.2'
    if bad == 'flag': snap['races']['1']['pre_race'] = 'false'
    if bad == 'time': snap['captured_at'] = 'invalid'
    folder = _card(tmp_path, [snap])
    data = _published()
    for h in _horses(data): h['market_odds_captured_at'] = None
    before = copy.deepcopy(data)
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert data == before


def test_parser_rejects_mismatched_horse_and_meeting(tmp_path):
    from services.parser_hkjc import parse_hkjc_analysis
    folder = _card(tmp_path, [_snap(*NEW)], names={1: '丙', 2: '乙'})
    path = folder / 'Race_1_Auto_Analysis.md'
    path.write_text('## 第1場\n\n**【No.1】 甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n內容。\n')
    with pytest.raises(ValueError, match='identity mismatch'):   # 分數檔同報告唔係同一匹馬：成場拒讀，唔出錯分
        parse_hkjc_analysis(str(path))


def test_conflicting_outer_meeting_does_not_refresh(tmp_path):
    folder = _card(tmp_path, [_snap(*NEW)])
    data = _published()
    data['meetings'][0]['venue'] = 'HappyValley'
    before = copy.deepcopy(data)
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert data == before


def test_parser_accepts_matching_card_and_valid_prices(tmp_path):
    from services.parser_hkjc import parse_hkjc_analysis
    folder = _card(tmp_path, [_snap(*NEW)])
    path = folder / 'Race_1_Auto_Analysis.md'
    path.write_text('## 第1場\n\n**【No.1】 甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n內容。\n')
    assert parse_hkjc_analysis(str(path)).horses[0].market_win_odds == 8.2


def test_collect_all_data_reparses_prices_and_rankings(tmp_path):
    folder = _card(tmp_path, [_snap('08:00', {1: (3.5, 1.5), 2: (4.0, 1.7)})])
    path = folder / 'Race_1_Auto_Analysis.md'
    path.write_text('## 第1場\n\n**【No.1】 甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n內容。\n')
    csv = folder / 'Race_1_Auto_Scoring.csv'
    csv.write_text('horse_number,rank,ability_score\n1,1,80\n2,2,70\n')
    meeting = G._hkjc_meeting_from_directory(folder)
    cache = tmp_path / 'cache.json'
    with patch.object(G, 'discover_meetings', return_value=[meeting]), \
            patch.object(G, '_attach_meeting_context'), patch.object(G, 'enrich_race_display_metadata'):
        first = G.collect_all_data(cache)
        csv.write_text('horse_number,rank,ability_score\n1,2,65\n2,1,85\n')
        history = folder / 'HKJC_Odds_History.json'
        data = json.loads(history.read_text())
        data['snapshots'].append(_snap(*NEW))
        history.write_text(json.dumps(data))
        second = G.collect_all_data(cache)
    assert (_horses(first)[0]['rank'], _horses(first)[0]['market_win_odds']) == (1, 3.5)
    assert (_horses(second)[0]['rank'], _horses(second)[0]['market_win_odds']) == (2, 8.2)


@pytest.mark.parametrize('mismatch', ['venue', 'horse'])
def test_incremental_merge_does_not_attach_unverified_prices(tmp_path, mismatch):
    folder = _card(tmp_path, [_snap(*NEW)], **({'venue': '跑馬地'} if mismatch == 'venue' else {'names': {1: '丙', 2: '乙'}}))
    (folder / 'Race_1_Auto_Analysis.md').write_text('## 第1場\n\n**【No.1】 甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n內容。\n')
    data = _published()
    with patch.object(G, '_attach_meeting_context'), patch.object(G, 'enrich_race_display_metadata'):
        if mismatch == 'horse':      # 拒讀會令今次發佈失敗，板上保留上一版
            with pytest.raises(ValueError, match='identity mismatch'):
                G._merge_incremental_meeting(data, folder)
        else:
            G._merge_incremental_meeting(data, folder)
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == 3.5  # 保留原有已發佈價格，唔接錯誤來源


def test_incremental_preserves_newer_published_price(tmp_path):
    folder = _card(tmp_path, [_snap('08:00', {1: (3.5, 1.5), 2: (3.5, 1.5)})])
    (folder / 'Race_1_Auto_Analysis.md').write_text('## 第1場\n\n**【No.1】 甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n內容。\n')
    data = _published(8.2, '08:15')
    with patch.object(G, '_attach_meeting_context'), patch.object(G, 'enrich_race_display_metadata'):
        G._merge_incremental_meeting(data, folder)
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == 8.2


def test_discovery_error_preserves_prices(tmp_path, capsys):
    data = _published()
    def broken():
        raise PermissionError('unreadable folder')
    live.refresh_odds(data, broken)
    assert data == _published()
    assert '賠率冇更新' in capsys.readouterr().out


@pytest.mark.parametrize('contradiction', ['code', 'logic', 'race'])
def test_explicit_identity_conflicts_are_rejected(tmp_path, contradiction):
    folder = _card(tmp_path, [_snap(*NEW)], **({'venue_code': 'HV'} if contradiction == 'code' else {}))
    data = _published()
    if contradiction == 'logic':
        path = folder / 'Race_1_Logic.json'
        logic = json.loads(path.read_text())
        logic['race_analysis'] = {'race_date': '2020-01-01', 'venue': '跑馬地', 'race_number': 2}
        path.write_text(json.dumps(logic))
    if contradiction == 'race':
        data['races'][f'{DAY}|ShaTin']['races_by_analyst']['Kelvin'][0]['venue'] = '跑馬地'
    before = copy.deepcopy(data)
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)], now=datetime.fromisoformat(f'{DAY}T09:00:00+08:00'))
    assert data == before


def test_odds_choose_latest_nonfuture_nonempty_snapshot(tmp_path):
    folder = _card(tmp_path, [_snap(*NEW), _snap('08:00', {1: (3.5, 1.5)})])
    data = _published()
    discover = lambda: [G._hkjc_meeting_from_directory(folder)]
    live.refresh_odds(data, discover, now=datetime.fromisoformat(f'{DAY}T08:01:00+08:00'))
    assert data == _published()
    live.refresh_odds(data, discover, now=datetime.fromisoformat(f'{DAY}T08:15:00+08:00'))
    assert _horses(data)[0]['market_win_odds'] == 8.2
    (folder / 'HKJC_Odds_History.json').write_text(json.dumps({'platform': 'hkjc', 'date': DAY, 'venue': '沙田', 'snapshots': [_snap('08:30', {1: (None, None)})]}))
    before = copy.deepcopy(data)
    live.refresh_odds(data, discover, now=datetime.fromisoformat(f'{DAY}T09:00:00+08:00'))
    assert data == before


@pytest.mark.parametrize('newer_source', [True, False])
def test_incremental_preserves_whole_snapshot_including_missing_prices(tmp_path, newer_source):
    price = _snap('08:15' if newer_source else '08:00', {1: (8.2 if newer_source else 3.5, 2.0), **({} if newer_source else {2: (3.5, 1.5)})})
    folder = _card(tmp_path, [price])
    (folder / 'Race_1_Auto_Analysis.md').write_text('## 第1場\n\n**【No.1】 甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n內容。\n')
    data = _published(3.5 if newer_source else 8.2, '08:00' if newer_source else '08:15')
    if not newer_source:
        for key in ('market_win_odds', 'market_place_odds', 'market_odds_captured_at'):
            _horses(data)[1][key] = None
    with patch.object(G, '_attach_meeting_context'), patch.object(G, 'enrich_race_display_metadata'):
        G._merge_incremental_meeting(data, folder)
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == 8.2
    assert _horses(data)[1]['market_win_odds'] is None


@pytest.mark.parametrize('header', ['第2場 / 沙田', '第1場 / 跑馬地', '2020-01-01 / 第1場 / 沙田'])
def test_report_identity_contradiction_rejects_prices(tmp_path, header):
    from services.parser_hkjc import parse_hkjc_analysis
    folder = _card(tmp_path, [_snap(*NEW)])
    path = folder / 'Race_1_Auto_Analysis.md'
    path.write_text(f'## {header}\n\n**【No.1】 甲** | 騎師:潘頓 | 練馬師:蔡約翰 | 負磅:126 | 檔位:2\n\n內容。\n\n---\n\n**【No.2】 乙** | 騎師:田泰安 | 練馬師:告東尼 | 負磅:124 | 檔位:5\n\n內容。\n')
    assert parse_hkjc_analysis(str(path)).horses[0].market_win_odds is None


@pytest.mark.parametrize('bad', ['8.2', 10**350])
def test_bad_latest_snapshot_warns_and_retains_previous(tmp_path, capsys, bad):
    folder = _card(tmp_path, [_snap('08:05', {1: (4.0, 2.0)}), _snap('08:15', {1: (bad, 2.0)})])
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == 4.0
    assert '⚠️' in capsys.readouterr().out

@pytest.mark.parametrize('venue,expected', [('沙田', 8.2), ('沙田AWT', 8.2), ('跑馬地', 3.5)])
def test_logic_official_track_venue_identity(tmp_path, venue, expected):
    folder = _card(tmp_path, [_snap(*NEW)])
    path = folder / 'Race_1_Logic.json'
    logic = json.loads(path.read_text())
    logic['race_analysis'] = {'venue': venue, 'race_number': 1, 'race_date': DAY}
    path.write_text(json.dumps(logic))
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == expected


@pytest.mark.parametrize('header,expected', [
    ('- 場次: 第 1 場\n- 場地: 沙田草地', 8.2),
    ('- 場次: 第 1 場\n- 場地: 沙田全天候跑道', 8.2),
    ('- 場次: 第 2 場\n- 場地: 沙田草地', 3.5),
    ('- 場次: 第 1 場\n- 場地: 跑馬地草地', 3.5),
])
def test_official_report_header_identity(tmp_path, header, expected):
    folder = _card(tmp_path, [_snap(*NEW)])
    (folder / 'Race_1_Auto_Analysis.md').write_text('## 場次資料\n' + header)
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == expected


@pytest.mark.parametrize('bad', ['flag', 'fields'])
def test_malformed_latest_structure_warns(tmp_path, capsys, bad):
    latest = _snap(*NEW)
    if bad == 'flag':
        latest['races']['1']['pre_race'] = 'false'
    else:
        latest['races']['1']['runners']['1'] = {'new_price': 2.0}
    folder = _card(tmp_path, [_snap('08:05', {1: (4.0, 2.0)}), latest])
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == 4.0
    assert '⚠️' in capsys.readouterr().out


def test_discovery_inner_permission_error_warns(tmp_path, monkeypatch, capsys):
    from services.meeting_detector import discover_meetings
    original = Path.iterdir
    def broken(path):
        if path == tmp_path:
            raise PermissionError('unreadable')
        return original(path)
    monkeypatch.setattr(Path, 'iterdir', broken)
    data = _published()
    live.refresh_odds(data, lambda: discover_meetings(str(tmp_path)))
    assert data == _published()
    assert '⚠️' in capsys.readouterr().out


def test_full_publication_refreshes_cached_odds_after_clock_advances(tmp_path):
    folder = _card(tmp_path, [_snap('08:00', {1: (3.5, 1.5)}), _snap(*NEW)])
    data = _published()
    out = tmp_path / 'full.json'
    argv = ['generate_static.py', '--output-json', str(out), '--output-html', str(tmp_path / 'index.html')]
    feed = {'schema_version': 2, 'validation_status': 'valid', 'sports': {}}
    with patch.object(sys, 'argv', argv), patch.object(G, 'collect_all_data', return_value=data), \
            patch.object(G, 'discover_meetings', return_value=[G._hkjc_meeting_from_directory(folder)]), \
            patch.object(G, 'build_multisport_feed', return_value=feed), \
            patch.object(G, 'export_hkjc_insights', return_value={'status': 'unavailable'}):
        G.main()
    assert _horses(G.load_snapshot(out))[0]['market_win_odds'] == 8.2


@pytest.mark.parametrize('venue,number,expected', [('沙田', 1, 8.2), ('沙田AWT', 1, 8.2), ('跑馬地', 1, 3.5), ('沙田', 2, 3.5)])
def test_rendered_panorama_identity(tmp_path, venue, number, expected, monkeypatch):
    scripts = Path(__file__).resolve().parents[2] / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'
    monkeypatch.syspath_prepend(str(scripts))
    from hkjc_racing_engine.renderer import _render_panorama
    folder = _card(tmp_path, [_snap(*NEW)])
    report = '\n'.join(_render_panorama({'venue': venue, 'race_number': number}, {}, {}))
    (folder / 'Race_1_Auto_Analysis.md').write_text(report)
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == expected


def test_single_missing_pool_replaces_whole_snapshot_and_reruns(tmp_path):
    latest = _snap(*NEW)
    del latest['races']['1']['runners']['2']['place']
    folder = _card(tmp_path, [_snap('08:05', {1: (3.8, 1.5), 2: (4.0, 1.7)}), latest])
    data = _published()
    discover = lambda: [G._hkjc_meeting_from_directory(folder)]
    live.refresh_odds(data, discover)
    assert [h['market_win_odds'] for h in _horses(data)] == [8.2, 4.0]
    assert _horses(data)[1]['market_place_odds'] is None
    before = copy.deepcopy(data)
    live.refresh_odds(data, discover)
    assert data == before


@pytest.mark.parametrize('filename,header', [
    ('Race_01_Auto_Analysis.md', '第2場 / 沙田'),
    ('Heison_Race_1_Auto_Analysis.md', '第2場 / 沙田'),
    ('Race_1_Auto_Analysis.md', '2020-01-01_沙田 第 1 場'),
    ('Race_1_Auto_Analysis.md', '2020-01-01沙田 第 1 場'),
])
def test_report_variants_cannot_attach_contradictory_prices(tmp_path, filename, header):
    folder = _card(tmp_path, [_snap(*NEW)])
    (folder / filename).write_text('## ' + header)
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert data == _published()


@pytest.mark.parametrize('runners', [None, []])
def test_invalid_runner_collection_warns(tmp_path, capsys, runners):
    bad = _snap(*NEW)
    if runners is None:
        del bad['races']['1']['runners']
    else:
        bad['races']['1']['runners'] = runners
    folder = _card(tmp_path, [_snap('08:05', {1: (3.8, 1.5)}), bad])
    data = _published()
    live.refresh_odds(data, lambda: [G._hkjc_meeting_from_directory(folder)])
    assert _horses(data)[0]['market_win_odds'] == 3.8
    assert '賠率快照無效' in capsys.readouterr().out
