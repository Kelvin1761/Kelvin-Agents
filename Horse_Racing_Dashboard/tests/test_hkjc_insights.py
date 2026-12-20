"""HKJC 即場形勢 tables: placings only, parsed from the saved full-day results."""
import json
from datetime import date
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from services.hkjc_insights import build_insights, run_style, draw_bucket


def runner(pos, jockey, trainer, draw, running):
    return {'pos': pos, 'horse_name': f'馬{draw}(A{draw:03d})', 'jockey': jockey, 'trainer': trainer,
            'draw': str(draw), 'running_positions': running}


def meeting(root, day, venue, races, awt=()):
    folder = root / 'hkjc results 2026 27' / day
    folder.mkdir(parents=True)
    course = lambda n: '全天候跑道' if n in awt else '草地 - "C+3" 賽道'
    payload = {str(n): {'racedate': day, 'race_no': n, 'venue': venue, 'results': rows,
                        'sectional_times': [['第 1 場'], ['第四班 - 1200米 - (60-40)', '場地狀況 :', '好地'],
                                            ['讓賽', '賽道 :', course(n)]]}
               for n, rows in enumerate(races, 1)}
    (folder / 'full_day_results.json').write_text(json.dumps(payload, ensure_ascii=False))


def test_race_day_standings_rank_by_placings_and_ignore_withdrawn(tmp_path):
    meeting(tmp_path, '2026-10-25', '沙田', [[runner('1', '舊', 'T9', 1, '1 1 1')]])
    meeting(tmp_path, '2026-10-28', '跑馬地', [
        [runner('1', '甲', 'T1', 1, '1 1 1'), runner('2', '乙', 'T2', 5, '4 3 2'),
         runner('3', '丙', 'T1', 10, '9 8 3'), runner('WV', '丁', 'T2', 2, '')],
        [runner('1', '乙', 'T2', 9, '8 6 1'), runner('2', '甲', 'T1', 2, '2 2 2'), runner('PU', '丙', 'T1', 3, '3 9')],
    ])
    data = build_insights(tmp_path, today=date(2026, 10, 28))
    day = data['meetings'][0]
    assert data['latest_is_today'] and day['day'] == '2026-10-28' and day['venue'] == 'HV'
    # Only the newest meeting is kept: 10-25 is gone, not just a second page.
    assert [m['day'] for m in data['meetings']] == ['2026-10-28']
    # Only that day counts: 舊's win on 10-25 is not in 10-28's table.
    assert all(r['name'] != '舊' for r in day['jockeys'])
    # 甲 and 乙 both 1 冠 1 亞 from 2 starts; 丙 only a 季, so last; 丁 withdrew.
    assert sorted(r['name'] for r in day['jockeys'][:2]) == ['乙', '甲'] and day['jockeys'][2]['name'] == '丙'
    assert day['jockeys'][0]['w'] == [1, 1, 0, 0] and day['jockeys'][2]['starts'] == 2
    assert all(r['name'] != '丁' for r in day['jockeys'])
    assert next(r for r in day['combos'] if r['name'] == ['甲', 'T1'])['w'][:2] == [1, 1]
    # 第 2 場頭馬 9 檔：而家屬中檔（1–4／5–9／10+）
    assert day['bias']['draw']['inner']['w'][0] == 1 and day['bias']['draw']['middle']['w'][0] == 1
    # 跑法用 Wong Choi 唯一標準（第一個沿途位 ÷ 完成匹數，≤30% 放頭、≤60% 守中）：3 匹嘅場領放 = 33% → 守中。
    assert day['bias']['style']['middle']['w'][0] == 1 and day['bias']['style']['back']['w'][0] == 1
    assert [r['race'] for r in day['races']] == [1, 2] and day['races'][0]['distance'] == 1200 and day['races'][0]['rail'] == 'C+3'
    assert 'win_odds' not in json.dumps(data) and 'profit' not in json.dumps(data)


def test_style_and_draw_buckets():
    assert run_style(2, 12) == 'front' and run_style(9, 12) == 'back' and run_style(6, 12) == 'middle'
    assert run_style(None, 12) is None
    # 檔位段同全 Wong Choi 一個標準：1–4 內、5–9 中、10+ 外（Kelvin 2026-11-17）
    assert draw_bucket(4) == 'inner' and draw_bucket(5) == 'middle' and draw_bucket(9) == 'middle' and draw_bucket(10) == 'outer'
    assert draw_bucket(None) is None


def test_missing_database_is_unavailable(tmp_path):
    assert build_insights(tmp_path)['status'] == 'unavailable'


def test_live_capture_feeds_tonight_and_canonical_wins_per_race(tmp_path):
    meeting(tmp_path, '2026-11-04', '跑馬地', [[runner('1', '正式', 'T1', 1, '1 1 1'), runner('2', '乙', 'T2', 5, '4 3 2'), runner('3', '丙', 'T1', 9, '9 8 3')]])
    live = tmp_path / '_live'
    live.mkdir()
    race = lambda n, winner: {'racedate': '2026-11-04', 'race_no': n, 'venue': '跑馬地', 'results': [
        runner('1', winner, 'T1', 2, '2 2 1'), runner('2', '乙', 'T2', 6, '5 4 2'), runner('3', '丙', 'T1', 10, '10 9 3')]}
    (live / '2026-11-04.json').write_text(json.dumps({'1': race(1, '即場版'), '2': race(2, '即場'), }, ensure_ascii=False))
    (live / '2026-11-04.state.json').write_text('{"1": {"captured_at": "x"}}')
    day = build_insights(tmp_path, today=date(2026, 11, 4))['meetings'][0]
    assert [r['race'] for r in day['races']] == [1, 2]
    names = {r['name'] for r in day['jockeys']}
    assert '正式' in names and '即場' in names and '即場版' not in names


def card(root, folder, rows):
    path = root / folder
    path.mkdir(parents=True)
    lines = ['race_number,horse_number,horse_name,jockey,trainer,rank'] + [f'{r},{i},馬{i},{j},{t},1' for i, (r, j, t) in enumerate(rows, 1)]
    (path / 'HKJC_Auto_Scoring.csv').write_text('\n'.join(lines), encoding='utf-8')


def test_analysed_meeting_shows_at_zero_before_any_result(tmp_path):
    results, racing = tmp_path / 'db', tmp_path / 'racing'
    meeting(results, '2026-11-01', '跑馬地', [[runner('1', '舊', 'T9', 1, '1 1 1')]])
    card(racing, '2026-11-04_HappyValley', [(1, '甲', 'T1'), (1, '乙', 'T2'), (2, '甲', 'T2')])
    (racing / '2026-11-05_ShaTin').mkdir()  # facts only, analysis not made yet
    data = build_insights(results, card_root=racing, today=date(2026, 11, 4))
    # The analysed card replaces 11-01's results; 11-05 has facts but no analysis, so it does not.
    assert [m['day'] for m in data['meetings']] == ['2026-11-04'] and data['latest_is_today']
    day = data['meetings'][0]
    assert day['venue'] == 'HV' and day['scheduled'] == 2 and day['races'] == []
    assert [(r['name'], r['w'], r['starts'], r['rides']) for r in day['jockeys']] == [('甲', [0, 0, 0, 0], 0, 2), ('乙', [0, 0, 0, 0], 0, 1)]
    assert {tuple(r['name']) for r in day['combos']} == {('甲', 'T1'), ('乙', 'T2'), ('甲', 'T2')}
    assert day['bias']['draw']['inner']['starts'] == 0


def test_results_replace_the_card_race_by_race(tmp_path):
    results, racing = tmp_path / 'db', tmp_path / 'racing'
    meeting(results, '2026-11-04', '跑馬地', [[runner('1', '甲', 'T1', 1, '1 1 1'), runner('2', '乙', 'T2', 5, '4 3 2')]])
    card(racing, '2026-11-04_HappyValley', [(1, '甲', 'T1'), (1, '乙', 'T2'), (1, '退出', 'T3'), (2, '甲', 'T2'), (2, '丙', 'T3')])
    day = build_insights(results, card_root=racing, today=date(2026, 11, 4))['meetings'][0]
    assert day['scheduled'] == 2 and [r['race'] for r in day['races']] == [1]
    jockeys = {r['name']: r for r in day['jockeys']}
    # 甲 won race 1 and still rides race 2; 丙 only rides race 2; race 1's scratched name drops out.
    assert jockeys['甲']['w'] == [1, 0, 0, 0] and jockeys['甲']['starts'] == 1 and jockeys['甲']['rides'] == 2
    assert jockeys['丙']['starts'] == 0 and '退出' not in jockeys
    assert [r['name'] for r in day['jockeys']] == ['甲', '乙', '丙']


def test_mixed_turf_and_awt_day_keeps_bias_apart(tmp_path):
    """沙田草泥混合日：草地同全天候嘅偏差分開計，唔會撈埋（Kelvin 2026-11-27）。"""
    meeting(tmp_path, '2026-11-29', '沙田', [
        [runner('1', '甲', 'T1', 1, '1 1 1'), runner('2', '乙', 'T2', 12, '9 8 2'), runner('3', '丙', 'T3', 6, '5 5 3')],
        [runner('1', '乙', 'T2', 13, '1 1 1'), runner('2', '甲', 'T1', 2, '3 2 2'), runner('3', '丙', 'T3', 7, '2 3 3')],
        [runner('1', '丙', 'T3', 3, '3 3 1'), runner('2', '甲', 'T1', 11, '1 1 2'), runner('3', '乙', 'T2', 5, '2 2 3')],
    ], awt={2})
    day = build_insights(tmp_path, today=date(2026, 11, 29))['meetings'][0]
    split = day['bias_by_surface']
    assert set(split) == {'turf', 'awt'} and split['turf']['races'] == 2 and split['awt']['races'] == 1
    # 全天候第 2 場外檔頭馬只入全天候表；草地兩場頭馬都係內檔
    assert split['awt']['draw']['outer']['w'][0] == 1 and split['awt']['draw']['inner']['w'][0] == 0
    assert split['turf']['draw']['inner']['w'][0] == 2 and split['turf']['draw']['outer']['w'][0] == 0
    # 全日表照舊係兩者相加
    assert day['bias']['draw']['inner']['w'][0] == 2 and day['bias']['draw']['outer']['w'][0] == 1
    assert day['races'][1]['rail'] == 'AWT'


def test_turf_only_day_has_one_surface(tmp_path):
    meeting(tmp_path, '2026-11-26', '跑馬地', [[runner('1', '甲', 'T1', 1, '1 1 1')]])
    day = build_insights(tmp_path, today=date(2026, 11, 26))['meetings'][0]
    assert list(day['bias_by_surface']) == ['turf']


def _mixed_results(root, *, day="2026-11-04", venue="跑馬地"):
    live = root / "_live"
    live.mkdir(exist_ok=True, parents=True)
    first = [runner(str(i), name, "T1", i, "1 2 3") for i, name in enumerate("甲乙丙", 1)]
    second = [runner(str(i), name, "T2", i, "") for i, name in enumerate("戊己庚", 1)]
    second.append(runner("", "未確認", "T9", 4, ""))
    payload = {"1": dict(racedate=day, venue=venue, race_no=1, results=first),
               "2": dict(racedate=day, venue=venue, race_no=2, provisional=True, results=second)}
    path = live / f"{day}.json"
    path.write_text(json.dumps(payload))
    return path, payload


def test_provisional_places_but_no_invented_starts_or_bias(tmp_path):
    path, payload = _mixed_results(tmp_path)
    data = build_insights(tmp_path)
    day = data["meetings"][0]
    assert day["scheduled"] == 2
    r1, r2 = day["races"]
    assert r2["provisional"] and not r1["provisional"]
    assert len(r2["placed"]) == 3 and r2["field"] is None and r1["field"] == 3
    assert all(p["style"] is None for p in r2["placed"])
    assert {r["name"] for r in day["jockeys"]} == set("甲乙丙")
    assert [r["name"] for r in day["trainers"]] == ["T1"]
    assert len(day["combos"]) == 3
    assert day["bias"]["draw"]["inner"]["starts"] == 3
    assert day["bias_by_surface"]["turf"]["races"] == 1
    payload["2"].update(provisional=False, results=[runner(str(i), name, "T2", i, "1 2 3")
                                                    for i, name in enumerate("己庚戊", 1)])
    path.write_text(json.dumps(payload))
    fresh = build_insights(tmp_path)
    from services.hkjc_insights import select_insights
    assert select_insights(fresh, data) == fresh
    day = fresh["meetings"][0]
    assert not day["races"][1]["provisional"] and day["bias_by_surface"]["turf"]["races"] == 2
    assert day["races"][1]["placed"][0]["jockey"] == "己"
    assert day["bias"]["draw"]["inner"]["starts"] == 6
    for older in (None, {"status": "unavailable"}, data):
        fallback = select_insights(older, fresh)
        assert fallback["stale"] and not fallback["latest_is_today"] and fallback["meetings"] == [day]
    assert "stale" not in fresh
    assert select_insights(None, {"status": "valid", "meetings": [day]})["status"] == "unavailable"


def test_invalid_canonical_does_not_hide_newer_full_result(tmp_path):
    _mixed_results(tmp_path)
    meeting(tmp_path, "2026-11-04", "跑馬地", [[]])
    live = build_insights(tmp_path)
    assert len(live["meetings"][0]["races"]) == 2
    path = next(tmp_path.rglob("full_day_results.json"))
    cache = json.loads(path.read_text())
    cache["1"].update(provisional=True, results=[runner("1", "過期", "T3", 1, "")])
    path.write_text(json.dumps(cache))
    assert build_insights(tmp_path)["meetings"] == live["meetings"]


def test_bad_live_identity_or_status_cannot_create_starts(tmp_path):
    path, payload = _mixed_results(tmp_path)
    for bad in (dict(race_no=2), dict(racedate="2026-11-05"), dict(provisional="False"),
                dict(provisional=None), dict(venue=""), dict(results=[None])):
        path.write_text(json.dumps({"1": {**payload["1"], **bad}}))
        assert build_insights(tmp_path)["status"] == "unavailable"
    path.write_text(json.dumps({"1": payload["1"], "2": {**payload["2"], "venue": "沙田"}}))
    assert build_insights(tmp_path)["status"] == "unavailable"
    card(tmp_path, "2026-11-04_HappyValley", [(1, "甲", "T1"), (2, "丁", "T2")])
    assert len(build_insights(tmp_path, card_root=tmp_path)["meetings"][0]["races"]) == 1


def test_fallback_never_uses_incomplete_or_older_schema_documents(tmp_path):
    from services.hkjc_insights import select_insights
    _mixed_results(tmp_path)
    actual = build_insights(tmp_path)
    for meetings in (None, [], ["bad"], [{"day": "not a date"}],
                     [{**actual["meetings"][0], "races": [{"race": "1", "provisional": "False"}]}]):
        assert select_insights(None, {**actual, "meetings": meetings}) == {"status": "unavailable"}
    next_day = {**actual, "meetings": [{**actual["meetings"][0], "day": "2026-11-05", "races": []}]}
    assert select_insights(next_day, actual) == next_day
    assert select_insights(actual, next_day)["stale"]


def test_over_eighty_partnerships_reconcile_with_all_starts(tmp_path):
    meeting(tmp_path, "2026-11-04", "跑馬地",
            [[runner(str(n), f"J{n}", f"T{race}", n, "1 2 3") for n in range(1, 13)] for race in range(9)])
    day = build_insights(tmp_path)["meetings"][0]
    assert len(day["combos"]) == 108
    for key in ("jockeys", "trainers", "combos"):
        assert sum(r["starts"] for r in day[key]) == 108
        assert sum(r["top3"] for r in day[key]) == 27


def test_do_not_treat_unconfirmed_scratched_or_unplaced_card_as_confirmed_starts(tmp_path):
    codes = ["1", "2 平頭馬", "2 平頭馬", "PU", "TNP", "SCR", "WXNR", "WV-A", "VOID", "退出", "", "1??"]
    meeting(tmp_path, "2026-11-04", "跑馬地", [
        [runner(code, f"J{i}", "T1", i, "") for i, code in enumerate(codes, 1)]])
    day = build_insights(tmp_path)["meetings"][0]
    assert day["races"][0]["field"] == 4
    assert [row["pos"] for row in day["races"][0]["placed"]] == [1, 2, 2]
    assert sum(row["starts"] for row in day["jockeys"]) == 4


def test_temporarily_missing_provisional_or_split_card_cannot_look_current(tmp_path):
    from copy import deepcopy
    from services.hkjc_insights import select_insights
    _mixed_results(tmp_path)
    cached = build_insights(tmp_path)
    old = deepcopy(cached)
    shorter = deepcopy(cached)
    shorter["meetings"][0]["races"].pop()
    assert select_insights(shorter, cached)["stale"]
    assert cached == old
    additional = deepcopy(cached)
    additional["meetings"][0]["scheduled"] = 3
    assert select_insights(cached, additional)["stale"]
    official = deepcopy(shorter)
    first = official["meetings"][0]
    first["races"].append({**first["races"][0], "race": 3})
    partial = select_insights(official, additional)
    assert partial["incomplete"] and not partial["latest_is_today"]
    assert partial["missing_races"] == [2]
    assert partial["meetings"][0]["scheduled"] == 3 and first["scheduled"] == 2
    assert select_insights(official, partial) == partial
    first["scheduled"] = 3
    assert select_insights(official, partial)["incomplete"]
    first["races"].insert(1, old["meetings"][0]["races"][1])
    assert select_insights(official, partial) == official
    assert select_insights(cached, official)["stale"]


def test_malformed_cached_table_cannot_break_rendering(tmp_path):
    from copy import deepcopy
    from services.hkjc_insights import select_insights
    _mixed_results(tmp_path)
    fresh = build_insights(tmp_path)
    for keys, invalid in [
            (("day",), "2026-02-30"), (("scheduled",), True), (("trainers",), {}),
            (("jockeys", 0, "w"), [True, 0, 0, 0]), (("combos", 0, "name"), "xx"),
            (("races", 0, "placed"), None), (("races", 0, "placed", 0, "horse"), 42),
            (("races", 0, "placed", 0, "style"), "<script>"), (("races", 1, "race"), 1),
            (("bias", "style"), {}), (("bias_by_surface", "turf", "draw", "inner"), None)]:
        broken = deepcopy(fresh)
        row = broken["meetings"][0]
        for k in keys[:-1]:
            row = row[k]
        row[keys[-1]] = invalid
        assert select_insights(broken, None) == {"status": "unavailable"}, keys
        assert select_insights(None, broken) == {"status": "unavailable"}, keys
        assert select_insights(broken, fresh)["stale"], keys


def test_generate_static_selects_insights_and_drops_old_cache(tmp_path):
    from unittest.mock import patch
    dashboard_dir = Path(__file__).resolve().parents[1]
    if str(dashboard_dir) not in sys.path:
        sys.path.insert(0, str(dashboard_dir))
    import generate_static

    _mixed_results(tmp_path)
    fresh = build_insights(tmp_path)
    old_cache = {"status": "valid", "meetings": fresh["meetings"]}
    feed = {"schema_version": 2, "validation_status": "valid", "sports": {}}

    with patch.object(generate_static, "build_multisport_feed", return_value=feed):
        for outcome in ({"status": "unavailable"}, RuntimeError("boom")):
            data = {"meetings": [], "races": {}, "consensus": {}, "roi": {}, "hkjc_insights": dict(old_cache)}
            kwargs = {"side_effect": outcome} if isinstance(outcome, Exception) else {"return_value": outcome}
            with patch.object(generate_static, "export_hkjc_insights", **kwargs):
                generate_static.generate_html(data)
            assert data["hkjc_insights"] == {"status": "unavailable"}

        data = {"meetings": [], "races": {}, "consensus": {}, "roi": {}, "hkjc_insights": dict(old_cache)}
        with patch.object(generate_static, "export_hkjc_insights", return_value=fresh):
            generate_static.generate_html(data)
        assert data["hkjc_insights"] == fresh

        data = {"meetings": [], "races": {}, "consensus": {}, "roi": {}, "hkjc_insights": fresh}
        with patch.object(generate_static, "export_hkjc_insights", side_effect=RuntimeError("boom")):
            generate_static.generate_html(data)
        assert data["hkjc_insights"]["stale"] and not data["hkjc_insights"]["latest_is_today"]
        assert data["hkjc_insights"]["meetings"] == fresh["meetings"]
