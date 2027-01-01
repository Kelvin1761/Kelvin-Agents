"""即場賽果: fetch each race 5 minutes after its start, retry 1 then 2 minutes apart, give up at 90."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import hkjc_live_results as live  # noqa: E402
import hkjc_daily_schedule as schedule  # noqa: E402

HK = live.HK
START = datetime(2026, 11, 4, 18, 40, tzinfo=HK)


def _meeting(root: Path) -> Path:
    meeting = root / "2026-11-04_HappyValley"
    meeting.mkdir(parents=True)
    for race, clock in ((1, "18:40"), (2, "19:10")):
        (meeting / f"11-04 Race {race} 排位表.md").write_text(
            f"場次: 第{race}場\n日期: 2026-11-04\n地點: 跑馬地\n時間: {clock}\n", encoding="utf-8")
    return meeting


def _official(race):
    return {"racedate": "2026-11-04", "race_no": race, "venue": "跑馬地", "results": [
        {"pos": str(p), "jockey": f"J{p}", "trainer": "T", "draw": str(p), "running_positions": f"{p} {p}"}
        for p in range(1, 6)]}


def _run(root, now, fetch, deploy, provisional=lambda day, race, venue, meeting_dir: None):
    with mock.patch.object(live, "HK_RACING", root), mock.patch.object(live, "log"):
        return live.tick(now, fetch=fetch, deploy=deploy, provisional=provisional)


def test_waits_five_minutes_then_retries_one_then_two_minutes_apart(tmp_path):
    _meeting(tmp_path)
    calls, deploys = [], []
    fetch = lambda day, race, venue: calls.append((race, venue)) or None
    deploy = lambda: deploys.append(1) or 0
    _run(tmp_path, START + timedelta(minutes=4), fetch, deploy)
    assert calls == []                                         # not yet: start + 5
    for minute in range(5, 15):                                # every minute until start + 15
        _run(tmp_path, START + timedelta(minutes=minute), fetch, deploy)
    assert [c for c in calls if c[0] == 1] == [(1, "跑馬地")] * 10
    calls.clear()
    for minute in range(15, 22):                               # then every two minutes: 16, 18, 20
        _run(tmp_path, START + timedelta(minutes=minute), fetch, deploy)
    assert len([c for c in calls if c[0] == 1]) == 3
    assert deploys == []                                       # nothing captured, nothing deployed


def test_capture_writes_live_file_once_and_deploys(tmp_path):
    _meeting(tmp_path)
    deploys = []
    deploy = lambda: deploys.append(1) or 0
    summary = _run(tmp_path, START + timedelta(minutes=6), lambda d, r, v: _official(r), deploy)
    assert summary["captured"] == ["2026-11-04 R1"] and summary["deployed"] and deploys == [1]
    saved = json.loads((tmp_path / "HKJC_Race_Results_Database/_live/2026-11-04.json").read_text())
    assert list(saved) == ["1"] and saved["1"]["results"][0]["jockey"] == "J1"
    # Captured races are never fetched again.
    again = _run(tmp_path, START + timedelta(minutes=8), lambda d, r, v: (_ for _ in ()).throw(AssertionError(r)), deploy)
    assert again["captured"] == [] and deploys == [1]


def test_unofficial_page_is_not_a_result_and_late_races_are_handed_to_postrace(tmp_path):
    _meeting(tmp_path)
    provisional = {"results": [{"pos": "1", "running_positions": ""}]}
    summary = _run(tmp_path, START + timedelta(minutes=5), lambda d, r, v: provisional, lambda: 0)
    assert summary["captured"] == [] and summary["pending"] == ["2026-11-04 R1"]
    late = _run(tmp_path, START + timedelta(minutes=91), lambda d, r, v: None, lambda: 0)
    assert "2026-11-04 R1" in late["gave_up"]
    state = json.loads((tmp_path / "HKJC_Race_Results_Database/_live/2026-11-04.state.json").read_text())
    assert state["1"]["gave_up"]


def test_intraday_shadow_reads_live_capture_instead_of_refetching(tmp_path):
    live_dir = tmp_path / "HKJC_Race_Results_Database" / "_live"
    live_dir.mkdir(parents=True)
    (live_dir / "2026-11-04.json").write_text(json.dumps({"1": _official(1), "2": _official(2), "4": _official(4)}))
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        prefix = schedule.live_results_prefix(datetime(2026, 11, 4).date())
    assert list(prefix) == ["1", "2"]                          # contiguous from R1 only


def test_intraday_prefix_skips_a_race_the_poller_gave_up_on(tmp_path):
    """2026-11-14 沙田 R6 取消：之後 R7–R11 照跑，intraday 唔可以喺 R6 停低。"""
    live_dir = tmp_path / "HKJC_Race_Results_Database" / "_live"
    live_dir.mkdir(parents=True)
    (live_dir / "2026-11-14.json").write_text(json.dumps({str(r): _official(r) for r in (1, 2, 3, 4, 5, 7, 8)}))
    (live_dir / "2026-11-14.state.json").write_text(json.dumps({"6": {"gave_up": "2026-11-14T16:30:00+11:00"}}))
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        assert list(schedule.live_results_prefix(datetime(2026, 11, 14).date())) == ["1", "2", "3", "4", "5", "7", "8"]
    # 仲等緊（未放棄）嘅場次照舊係終點
    (live_dir / "2026-11-14.state.json").write_text(json.dumps({"6": {"attempts": 2}}))
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        assert list(schedule.live_results_prefix(datetime(2026, 11, 14).date())) == ["1", "2", "3", "4", "5"]


# HKJC 2026-11-04 R1 about ten minutes after the race: only the top four, four columns.
PROVISIONAL_HTML = """<table><tr><td>第 1 場 (158)</td></tr><tr><td>第五班 - 1000米 - (40-0)</td><td>場地狀況 :</td><td>好地</td></tr>
<tr><td>加寧讓賽</td><td>賽道 :</td><td>草地 - "A" 賽道</td></tr></table>
<table class="f_tac table_bd"><tr><td>名次</td><td>馬號</td><td>馬名</td><td>騎師</td></tr>
<tr><td>1</td><td>2</td><td>燊輝之星 (L067)</td><td>鍾易禮</td></tr><tr><td>2</td><td>7</td><td>喆喆友福 (J345)</td><td>周俊樂</td></tr>
<tr><td>3</td><td>10</td><td>飈誌 (J504)</td><td>奧爾民</td></tr><tr><td>4</td><td>1</td><td>天下寵兒 (J359)</td><td>袁幸堯</td></tr></table>"""
CARD = {"1": {"horse_name": "天下寵兒", "jockey": "袁幸堯", "trainer": "廖康銘", "barrier": 7},
        "2": {"horse_name": "燊輝之星", "jockey": "鍾易禮", "trainer": "告東尼", "barrier": 3},
        "7": {"horse_name": "喆喆友福", "jockey": "周俊樂"},
        "10": {"horse_name": "飈誌", "jockey": "奧爾民"},
        "5": {"horse_name": "第五", "jockey": "潘頓", "trainer": "呂健威", "barrier": 1}}


def test_provisional_top_four_takes_trainer_and_draw_from_the_card():
    rows = live.parse_provisional(PROVISIONAL_HTML, CARD)
    assert [(r["pos"], r["horse_no"], r["jockey"]) for r in rows[:4]] == [
        ("1", "2", "鍾易禮"), ("2", "7", "周俊樂"), ("3", "10", "奧爾民"), ("4", "1", "袁幸堯")]
    assert rows[0]["trainer"] == "告東尼" and rows[0]["draw"] == "3" and rows[1]["trainer"] == ""
    # An unmentioned card runner is not evidence that the horse started.
    assert len(rows) == 4 and all(r["running_positions"] == "" for r in rows)
    assert live.parse_provisional("<table><tr><td>派彩</td></tr></table>", CARD) is None


@pytest.mark.parametrize("html,card", [
    (PROVISIONAL_HTML.replace('<td>7</td><td>喆喆友福 (J345)</td>', '<td>2</td><td>燊輝之星 (L067)</td>'), CARD),
    (PROVISIONAL_HTML.replace('<td>2</td><td>7</td>', '<td>3</td><td>7</td>'), CARD),
    (PROVISIONAL_HTML.replace('<td>3</td><td>10</td>', '<td>4</td><td>10</td>'), CARD),
    (PROVISIONAL_HTML.replace('燊輝之星 (L067)', '其他馬 (L067)'), CARD),
    (PROVISIONAL_HTML, {k: v for k, v in CARD.items() if k != '7'}),
    (PROVISIONAL_HTML, {**CARD, '2': {**CARD['2'], 'scratched': True}}),
    (PROVISIONAL_HTML, {**CARD, '2': {**CARD['2'], 'horse_name': '燊輝之星（退出）'}}),
    (PROVISIONAL_HTML, {**CARD, '2': {**CARD['2'], 'horse_name': '燊輝之星 (L068)'}}),
])
def test_bad_provisional_identity_or_placing_fails_closed(html, card):
    assert live.parse_provisional(html, card) is None


def test_explicit_dead_heat_uses_competition_places_and_both_labels():
    html = PROVISIONAL_HTML.replace('<td>1</td><td>2</td>', '<td>1 平頭馬</td><td>2</td>')
    html = html.replace('<td>2</td><td>7</td>', '<td>1 平頭馬</td><td>7</td>')
    rows = live.parse_provisional(html, CARD)
    assert [r['pos'] for r in rows] == ['1 平頭馬', '1 平頭馬', '3', '4']
    assert live.parse_provisional(html.replace('<td>1 平頭馬</td><td>7</td>', '<td>1</td><td>7</td>'), CARD) is None


def test_provisional_flag_never_becomes_official_even_with_running_positions():
    row = _official(1)
    for flag in (True, 'true', None, 0):
        row['provisional'] = flag
        assert not live.is_official(row)
    row['provisional'] = False
    assert live.is_official(row)
    del row['provisional']
    assert live.is_official(row)


def test_provisional_is_shown_at_once_then_replaced_by_the_full_result(tmp_path):
    _meeting(tmp_path)
    deploys = []
    deploy = lambda: deploys.append(1) or 0
    early = {"racedate": "2026-11-04", "race_no": 1, "venue": "跑馬地", "provisional": True,
             "results": [{"pos": str(p), "jockey": f"J{p}", "running_positions": ""} for p in range(1, 5)]}
    first = _run(tmp_path, START + timedelta(minutes=5), lambda d, r, v: None, deploy, lambda d, r, v, m: early)
    assert first["captured"] == ["2026-11-04 R1"] and first["pending"] == ["2026-11-04 R1"] and deploys == [1]
    path = tmp_path / "HKJC_Race_Results_Database/_live/2026-11-04.json"
    assert json.loads(path.read_text())["1"]["provisional"]
    # Still due: keeps asking for the full table, and does not redeploy the same top four.
    again = _run(tmp_path, START + timedelta(minutes=6), lambda d, r, v: None, deploy,
                 lambda d, r, v, m: (_ for _ in ()).throw(AssertionError("refetched provisional")))
    assert again["pending"] == ["2026-11-04 R1"] and deploys == [1]
    # The intraday shadow never sees a provisional race.
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        assert schedule.live_results_prefix(START.date()) == {}
    full = _run(tmp_path, START + timedelta(minutes=7), lambda d, r, v: _official(r), deploy)
    assert full["captured"] == ["2026-11-04 R1"] and deploys == [1, 1]
    assert "provisional" not in json.loads(path.read_text())["1"]
    state = json.loads((tmp_path / "HKJC_Race_Results_Database/_live/2026-11-04.state.json").read_text())
    assert state["1"]["captured_at"] and state["1"]["provisional_at"]


@pytest.mark.parametrize("notice", ["正在研訊", "抗議中", "本場賽事宣佈無效", "本場賽事取消"])
def test_active_inquiry_is_not_a_publishable_quick_result(notice):
    assert live.parse_provisional(f"<p>{notice}</p>" + PROVISIONAL_HTML, CARD) is None


def test_quick_finish_must_be_in_order_and_names_must_match_both_codes():
    html = PROVISIONAL_HTML.replace(" (L067)", "（L067）")
    card = {**CARD, "2": {**CARD["2"], "horse_name": "燊輝之星 (L067)"}}
    assert live.parse_provisional("<nav>研訊程序</nav>" + html, card)
    assert not live.parse_provisional(html.replace("（L067）", "（L068）"), card)
    assert not live.parse_provisional(html.replace("（L067）", "退出（L067）"), card)
    for value in (1, "False", None):
        assert not live.parse_provisional(html, {**card, "2": {**card["2"], "withdrawn": value}})
    shuffled = html.replace("<td>1</td><td>2", "<td>2</td><td>2").replace(
        "<td>2</td><td>7", "<td>1</td><td>7")
    assert live.parse_provisional(shuffled, card) is None
    assert live.parse_provisional(html.replace("<td>1</td><td>2", "<td>1 平頭馬？</td><td>2"), card) is None


def test_zero_race_is_not_a_missing_schedule(tmp_path, monkeypatch):
    folder = tmp_path / "2026-12-20_ShaTin"
    folder.mkdir()
    (folder / "Test Race 0 排位表.md").write_text("時間: 15:30", encoding="utf8")
    assert not live.race_starts(folder)
    monkeypatch.setattr(live, "_launch_odds", lambda *a, **k: pytest.fail("invalid race queued"))
    live.capture_live_odds(folder, {}, datetime.fromisoformat("2026-12-20T15:20:00+08:00"))


@pytest.mark.parametrize("flag", [None, 0])
def test_non_bool_provisional_flag_still_refetches_and_blocks_prefix(tmp_path, flag):
    _meeting(tmp_path)
    live_dir = tmp_path / "HKJC_Race_Results_Database" / "_live"
    live_dir.mkdir(parents=True)
    stale = {**_official(1), "provisional": flag}
    path = live_dir / "2026-11-04.json"
    path.write_text(json.dumps({"1": stale}))
    with mock.patch.object(schedule, "HK_RACING", tmp_path):
        assert schedule.live_results_prefix(START.date()) == {}
    calls = []
    res = _run(tmp_path, START + timedelta(minutes=5),
               lambda d, r, v: calls.append(r) or None, lambda: 0)
    assert calls == [1] and res["pending"] == ["2026-11-04 R1"]
    state = json.loads((live_dir / "2026-11-04.state.json").read_text())
    assert not state["1"].get("captured_at")
    done = _run(tmp_path, START + timedelta(minutes=6),
                lambda d, r, v: _official(r), lambda: 0)
    assert done["captured"] == ["2026-11-04 R1"]
    assert "provisional" not in json.loads(path.read_text())["1"]
    assert json.loads((live_dir / "2026-11-04.state.json").read_text())["1"]["captured_at"]


def test_successful_dashboard_publication_logs_odds_warnings():
    from contextlib import nullcontext
    from shared_wong_choi import dashboard_publish_lock
    result = mock.Mock(returncode=0, stdout='⚠️ R1 賠率快照無效\n', stderr='')
    with mock.patch.object(dashboard_publish_lock, 'publication_lock', return_value=nullcontext()), \
            mock.patch.object(live.subprocess, 'run', return_value=result), mock.patch.object(live, 'log') as log:
        assert live.deploy_dashboard() == 0
    assert any('賠率快照無效' in call.args[0] for call in log.call_args_list)


def test_race_starts_matches_parse_hkjc_card_for_complete_cards(tmp_path):
    from shared_wong_choi.learning_racing_time import parse_hkjc_card

    meeting = tmp_path / "2026-11-04_HappyValley"
    meeting.mkdir()
    r1 = "場次: 第1場\n日期: 2026-11-04\n地點: 跑馬地\n時間: 18:40\n".encode("utf-8")
    r2 = "場次: 第2場\n日期: 2026-11-04\n地點: 跑馬地\n開跑時間：19:10\n".encode("utf-8")
    (meeting / "11-04 Race 1 排位表.md").write_bytes(r1)
    (meeting / "11-04 Race 2 排位表.md").write_bytes(r2)
    starts = live.race_starts(meeting)
    assert starts == {
        1: parse_hkjc_card(r1, meeting.name, 1).astimezone(HK),
        2: parse_hkjc_card(r2, meeting.name, 2).astimezone(HK),
    }
    assert starts[1] == datetime(2026, 11, 4, 18, 40, tzinfo=HK)
    assert starts[2] == datetime(2026, 11, 4, 19, 10, tzinfo=HK)


@pytest.mark.parametrize("bad_card", [
    "場次: 第1場\n日期: 2026-11-04\n時間: 18:40\n",
    "場次: 第1場\n日期: 2026-11-05\n地點: 跑馬地\n時間: 18:40\n",
    "場次: 第1場\n日期: 2026-11-04\n地點: 沙田\n時間: 18:40\n",
    "場次: 第2場\n日期: 2026-11-04\n地點: 跑馬地\n時間: 18:40\n",
    "場次: 第1場\n日期: 2026-11-04\n地點: 跑馬地\n時間: 待定\n",
    "場次: 第1場\n日期: 2026-11-04\n地點: 跑馬地\n時間: 18:40\n開跑時間: 19:00\n",
    "場次: 第1場\n日期: 2026-11-04\n地點: 跑馬地\n時間:\n18:40\n",
])
def test_race_starts_rejects_incomplete_or_contradictory_card(tmp_path, capsys, bad_card):
    meeting = tmp_path / "2026-11-04_HappyValley"
    meeting.mkdir()
    (meeting / "11-04 Race 1 排位表.md").write_text(bad_card, encoding="utf-8")
    (meeting / "11-04 Race 2 排位表.md").write_text(
        "場次: 第2場\n日期: 2026-11-04\n地點: 跑馬地\n時間: 19:10\n", encoding="utf-8")
    assert live.race_starts(meeting) == {2: datetime(2026, 11, 4, 19, 10, tzinfo=HK)}
    assert "R1" in capsys.readouterr().err


def test_race_starts_rejects_duplicate_corrupt_or_symlink_cards(tmp_path, capsys):
    meeting = tmp_path / "2026-11-04_HappyValley"
    meeting.mkdir()
    valid = "場次: 第{n}場\n日期: 2026-11-04\n地點: 跑馬地\n時間: 18:40\n"
    (meeting / "11-04 Race 1 排位表.md").write_text(valid.format(n=1), encoding="utf-8")
    (meeting / "copy Race 1 排位表.md").write_text(valid.format(n=1), encoding="utf-8")
    (meeting / "11-04 Race 2 排位表.md").write_bytes(b"\xff\xfe\x00")
    target = tmp_path / "outside.md"
    target.write_text(valid.format(n=3), encoding="utf-8")
    (meeting / "11-04 Race 3 排位表.md").symlink_to(target)
    (meeting / "11-04 Race 4 排位表.md").write_text(valid.format(n=4), encoding="utf-8")
    assert live.race_starts(meeting) == {4: datetime(2026, 11, 4, 18, 40, tzinfo=HK)}
    err = capsys.readouterr().err
    assert "R1" in err and "R2" in err and "R3" in err


def test_unparsed_expected_race_is_recorded_and_night_is_partial(tmp_path):
    import hkjc_forward_tracker as tracker
    meeting = _meeting(tmp_path)
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 2, 'racecards_valid': 2}))
    (meeting / 'duplicate Race 2 排位表.md').write_text((meeting / '11-04 Race 2 排位表.md').read_text())
    with mock.patch.object(live, 'HK_RACING', tmp_path), mock.patch.object(live, 'log'):
        live.tick(START + timedelta(minutes=120), fetch=lambda d, r, v: _official(r), deploy=lambda: 0,
                  provisional=lambda *args: None, queue_odds=False)
    state = json.loads((tmp_path / 'HKJC_Race_Results_Database/_live/2026-11-04.state.json').read_text())
    assert state['2']['unparsed_start']
    assert tracker._live_nights(tmp_path) == (0, 1)


def test_unparsed_race_resolves_on_repair_and_rerun(tmp_path):
    import hkjc_forward_tracker as tracker
    meeting = _meeting(tmp_path)
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 2}))
    duplicate = meeting / 'extra Race 2 排位表.md'
    duplicate.write_text((meeting / '11-04 Race 2 排位表.md').read_text())
    with mock.patch.object(live, 'HK_RACING', tmp_path), mock.patch.object(live, 'log'):
        for _ in range(2):
            live.tick(START + timedelta(minutes=40), fetch=lambda d, r, v: _official(r), deploy=lambda: 0,
                      provisional=lambda *args: None, queue_odds=False)
        assert tracker._live_nights(tmp_path) == (0, 1)
        duplicate.unlink()
        live.tick(START + timedelta(minutes=41), fetch=lambda d, r, v: _official(r), deploy=lambda: 0,
                  provisional=lambda *args: None, queue_odds=False)
    assert tracker._live_nights(tmp_path) == (1, 0)


def test_unreadable_existing_results_never_overwritten(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 2}))
    (meeting / 'extra Race 2 排位表.md').write_text((meeting / '11-04 Race 2 排位表.md').read_text())
    directory = tmp_path / 'HKJC_Race_Results_Database/_live'
    directory.mkdir(parents=True)
    path = directory / '2026-11-04.json'
    original = json.dumps({'1': _official(1), '2': _official(2)})
    path.write_text(original)
    (directory / '2026-11-04.state.json').write_text(json.dumps({'1': {'captured_at': 'x'}, '2': {'captured_at': 'x'}}))
    original_read = Path.read_text
    def fail_results(self, *args, **kwargs):
        if self == path:
            raise OSError('temporary read failure')
        return original_read(self, *args, **kwargs)
    with monkeypatch.context() as m:
        m.setattr(Path, 'read_text', fail_results)
        _run(tmp_path, START + timedelta(minutes=120), lambda *a: None, lambda: 0)
    assert path.read_text() == original


def test_unreadable_existing_progress_never_overwritten(tmp_path, monkeypatch):
    meeting = _meeting(tmp_path)
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 2}))
    (meeting / 'extra Race 2 排位表.md').write_text((meeting / '11-04 Race 2 排位表.md').read_text())
    directory = tmp_path / 'HKJC_Race_Results_Database/_live'
    directory.mkdir(parents=True)
    results = directory / '2026-11-04.json'
    results.write_text(json.dumps({'1': _official(1), '2': _official(2)}))
    state = directory / '2026-11-04.state.json'
    original = json.dumps({'1': {'captured_at': 'old', 'attempts': 3}, '2': {'captured_at': 'old2'}})
    state.write_text(original)
    read = Path.read_text
    def failing(self, *args, **kwargs):
        if self == state:
            raise OSError('temporary read failure')
        return read(self, *args, **kwargs)
    with monkeypatch.context() as m:
        m.setattr(Path, 'read_text', failing)
        _run(tmp_path, START + timedelta(minutes=120), lambda *a: None, lambda: 0)
    assert state.read_text() == original


@pytest.mark.parametrize('invalid', ['{', '[]', '{"1": null}'])
def test_invalid_existing_progress_never_overwritten_and_recovers(tmp_path, invalid):
    _meeting(tmp_path)
    directory = tmp_path / 'HKJC_Race_Results_Database/_live'
    directory.mkdir(parents=True)
    state = directory / '2026-11-04.state.json'
    state.write_text(invalid)
    _run(tmp_path, START + timedelta(minutes=6), lambda d, r, v: _official(r), lambda: 0)
    assert state.read_text() == invalid
    state.write_text('{}')
    _run(tmp_path, START + timedelta(minutes=6), lambda d, r, v: _official(r), lambda: 0)
    saved = json.loads(state.read_text())
    assert saved['1']['captured_at'] == (START + timedelta(minutes=6)).isoformat()
    _run(tmp_path, START + timedelta(minutes=7), lambda *a: pytest.fail('captured race fetched again'), lambda: 0)
    assert json.loads(state.read_text()) == saved


def test_captured_race_not_rechecked_when_card_unreadable_next_day(tmp_path):
    import hkjc_forward_tracker as tracker
    meeting = _meeting(tmp_path)
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 2}))
    with mock.patch.object(live, 'HK_RACING', tmp_path), mock.patch.object(live, 'log'):
        live.tick(START + timedelta(minutes=40), fetch=lambda d, r, v: _official(r), deploy=lambda: 0,
                  provisional=lambda *args: None, queue_odds=False)
        assert tracker._live_nights(tmp_path) == (1, 0)
        card = meeting / '11-04 Race 2 排位表.md'
        card.write_text('時間: 壞咗\n', encoding='utf-8')       # 翌日暫時讀唔到時間
        live.tick(datetime(2026, 11, 5, 23, 59, tzinfo=HK), fetch=lambda *a: pytest.fail('refetched'),
                  deploy=lambda: 0, provisional=lambda *args: None, queue_odds=False)
    state = json.loads((tmp_path / 'HKJC_Race_Results_Database/_live/2026-11-04.state.json').read_text())
    assert 'unparsed_start' not in state['2']
    assert tracker._live_nights(tmp_path) == (1, 0)


def test_single_race_reextract_uses_sealed_full_meeting_inventory(tmp_path):
    import hashlib
    import hkjc_forward_tracker as tracker
    meeting = _meeting(tmp_path)
    full = {'meeting_date': '2026/11/04', 'expected_races': 2,
            'races': [{'race': 1}, {'race': 2}]}
    snapshot = meeting / 'Prediction_Snapshots' / '20261104T180000'
    snapshot.mkdir(parents=True)
    raw = json.dumps(full).encode()
    (snapshot / 'Extraction_Readiness.json').write_bytes(raw)
    (snapshot / 'manifest.json').write_text(json.dumps({
        'immutable_prediction_snapshot': True,
        'files': [{'name': 'Extraction_Readiness.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}))
    readiness = meeting / 'Extraction_Readiness.json'
    readiness.write_text(json.dumps(full))
    with mock.patch.object(live, 'HK_RACING', tmp_path), mock.patch.object(live, 'log'):
        live.tick(START + timedelta(minutes=40), fetch=lambda d, r, v: _official(r),
                  deploy=lambda: 0, provisional=lambda *args: None, queue_odds=False)
        assert tracker._live_nights(tmp_path) == (1, 0)
        readiness.write_text(json.dumps({'meeting_date': '2026/11/04', 'expected_races': 1,
                                         'races': [{'race': 2}]}))
        live.tick(START + timedelta(minutes=41), fetch=lambda *args: None,
                  deploy=lambda: 0, provisional=lambda *args: None, queue_odds=False)
        assert tracker._live_nights(tmp_path) == (1, 0)


def test_partial_inventory_without_sealed_copy_stays_unverified(tmp_path):
    import hkjc_meeting_inventory as inventory
    meeting = _meeting(tmp_path)
    readiness = meeting / 'Extraction_Readiness.json'
    with pytest.raises(OSError):
        inventory.expected_races(meeting)
    readiness.write_text(json.dumps({'expected_races': 1, 'races': [{'race': 2}]}))
    with pytest.raises(ValueError):
        inventory.expected_races(meeting)
    readiness.write_text(json.dumps({'expected_races': 1, 'races': [{'race': 1}]}))
    with pytest.raises(ValueError):
        inventory.expected_races(meeting)
    readiness.write_text(json.dumps({'expected_races': 2, 'races': [{'race': 1}, {'race': 2}]}))
    assert inventory.expected_races(meeting) == 2


def test_partial_inventory_rejects_tampered_or_contradictory_snapshot(tmp_path):
    import hashlib
    import hkjc_meeting_inventory as inventory
    meeting = _meeting(tmp_path)
    readiness = meeting / 'Extraction_Readiness.json'
    readiness.write_text(json.dumps({'expected_races': 1, 'races': [{'race': 2}]}))
    snapshot = meeting / 'Prediction_Snapshots' / 'one'
    snapshot.mkdir(parents=True)
    raw = json.dumps({'meeting_date': '2026/11/04', 'expected_races': 2,
                      'races': [{'race': 1}, {'race': 2}]}).encode()
    (snapshot / 'Extraction_Readiness.json').write_bytes(raw)
    manifest = snapshot / 'manifest.json'
    def seal(digest):
        manifest.write_text(json.dumps({'immutable_prediction_snapshot': True,
            'files': [{'name': 'Extraction_Readiness.json', 'sha256': digest}]}))
    seal('0' * 64)
    with pytest.raises(inventory.InventoryReadFailure):
        inventory.expected_races(meeting)
    seal(hashlib.sha256(raw).hexdigest())
    assert inventory.expected_races(meeting) == 2
    readiness.write_text(json.dumps({'expected_races': 1, 'races': [{'race': 3}]}))
    with pytest.raises(ValueError):
        inventory.expected_races(meeting)


def test_successful_capture_clears_old_unparsed_without_inventory(tmp_path):
    meeting = _meeting(tmp_path)
    directory = tmp_path / 'HKJC_Race_Results_Database/_live'
    directory.mkdir(parents=True)
    state = directory / '2026-11-04.state.json'
    state.write_text(json.dumps({'1': {'unparsed_start': 'earlier'}}))
    with mock.patch.object(live, 'HK_RACING', tmp_path), mock.patch.object(live, 'log'), \
         mock.patch.object(live, 'expected_races', side_effect=OSError('temporary')):
        live.tick(START + timedelta(minutes=40), fetch=lambda d, r, v: _official(r),
                  deploy=lambda: 0, provisional=lambda *args: None, queue_odds=False)
    saved = json.loads(state.read_text())
    assert saved['1']['captured_at'] and 'unparsed_start' not in saved['1']


def test_intraday_pending_and_expired_provisional_never_enter_prefix(tmp_path, monkeypatch):
    _meeting(tmp_path)
    monkeypatch.setattr(schedule, 'HK_RACING', tmp_path)
    monkeypatch.setattr(live, 'HK_RACING', tmp_path)
    provisional = {**_official(1), 'provisional': True}
    live_dir = live.live_dir()
    live_dir.mkdir(parents=True, exist_ok=True)
    capture = live_dir / '2026-11-04.json'
    capture.write_text(json.dumps({'1': provisional, '2': _official(2)}))
    for elapsed, expected in [(live.GIVE_UP, []), (live.GIVE_UP + timedelta(seconds=1), ['2'])]:
        _run(tmp_path, START + elapsed, lambda *args: None, lambda: 0)
        assert list(schedule.live_results_prefix(START.date())) == expected
    capture.write_text(json.dumps({'1': _official(1), '2': _official(2)}))
    assert list(schedule.live_results_prefix(START.date())) == ['1', '2']


def test_unrecognised_live_row_with_timeout_is_still_an_unresolved_gap(tmp_path, monkeypatch):
    monkeypatch.setattr(schedule, 'HK_RACING', tmp_path)
    folder = tmp_path / 'HKJC_Race_Results_Database/_live'
    folder.mkdir(parents=True)
    (folder / '2026-11-04.json').write_text(json.dumps({'1': {'provisional': 'false'}, '2': _official(2)}))
    (folder / '2026-11-04.state.json').write_text(json.dumps({'1': {'gave_up': START.isoformat()}}))
    assert schedule.live_results_prefix(START.date()) == {}
