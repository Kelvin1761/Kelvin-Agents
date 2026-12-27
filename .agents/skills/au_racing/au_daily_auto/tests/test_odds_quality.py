"""Incident regressions: 2026-10-16 Gatton/Penola false success."""
import json
import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S
import au_healthcheck as H
from odds_quality import dashboard_odds_issues, has_snapshot, snapshot_day


def test_empty_placeholder_and_nonfinite_prices_do_not_prove_capture():
    key = "2026-10-16T10:00:00|morning-refresh"
    for prices in ({}, {"1": ["W", "P"]}, {"1": ["NaN", "1.4"]},
                   {str(n): ["3", "Infinity"] for n in range(1, 6)},   # 5 匹場要位置價；≤4 匹獨贏就算（has_prices）
                    {"1": [True, "1.4"]},
                   {str(n): ["3", "-"] for n in range(1, 6)}, [], None):
        assert not has_snapshot({key: prices}, day="2026-10-16")
    assert has_snapshot({key: {"1": ["3", "1.4"]}}, day="2026-10-16")


def test_tag_cannot_override_date_or_malformed_timestamp():
    for key in ("2026-10-15T10:00:00|morning-refresh", "bad|morning-refresh"):
        assert not H.is_current_day_odds_snapshot(key, "2026-10-16")
    assert snapshot_day("2026-10-15T14:00:00+00:00|analysis") == "2026-10-16"


def test_missing_prices_are_visible_before_morning_deadline(tmp_path):
    folder = tmp_path / "2026-10-16 Gatton Race 1-1"
    folder.mkdir()
    (folder / "odds_history.json").write_text('{"1":{"2026-10-16T00:00:00|analysis":{}}}')
    issues = H.local_quality_issues("2026-10-16", root=tmp_path, require_morning=False)
    assert any("win/place odds" in issue for issue in issues)
    assert not any("11:00" in issue for issue in issues)


def test_refresh_call_without_prices_is_still_failed(tmp_path):
    folder = tmp_path / "2026-10-16 Penola Race 1-1"
    folder.mkdir()
    (folder / "10-16 Race 1 Racecard.md").write_text("card")
    runlog = MagicMock()
    with patch.object(S, "api_next_events", return_value=[]), patch.object(
        S, "events_by_day", return_value={"2026-10-16": {"Penola": {}}}
    ), patch.object(S, "refresh_one_meeting", return_value=False):
        assert not S.refresh_fill_today_odds(runlog, [folder], date(2026, 10, 16))


def test_missing_odds_change_success_exit_and_later_recovery_clears_it():
    runlog = MagicMock()
    runlog.data = {"meetings_processed": [], "steps": [
        {"step": "odds-snapshot", "meeting": "Gatton", "status": "missing"}]}
    with patch.object(S, "close_browser"):
        assert S.finish_run(runlog, True, False) == S.EXIT_TEMPORARY
        runlog.finish.assert_called_with("partial")
        runlog.data["steps"].append(
            {"step": "odds-snapshot", "meeting": "Gatton", "status": "ok"})
        assert S.finish_run(runlog, True, False) == S.EXIT_OK


def test_unopened_venue_is_exempt_only_for_exact_day_and_venue(tmp_path):
    sandown = "2026-12-02 Sandown Race 1-8"
    runlog = MagicMock()
    runlog.data = {"meetings_processed": [], "steps": [
        {"step": "odds-snapshot", "meeting": sandown, "status": "missing"}],
        "dashboard_validation": {"odds_not_open": ["2026-12-02|Sandown"]}}
    with patch.object(S, "close_browser"):
        assert S.finish_run(runlog, True, False) == S.EXIT_OK
        runlog.data["dashboard_validation"]["odds_not_open"] = ["2026-12-01|Sandown"]
        assert S.finish_run(runlog, True, False) == S.EXIT_TEMPORARY
    folder = tmp_path / sandown
    folder.mkdir()
    (folder / "12-02 Race 1 Racecard.md").write_text("card")
    runlog.data["dashboard_validation"]["odds_not_open"] = ["2026-12-02|Sandown"]
    with patch.object(S, "api_next_events") as api:
        assert S.refresh_fill_today_odds(runlog, [folder], date(2026, 12, 2))
        api.assert_not_called()


def test_unopened_exemption_does_not_swallow_partial_capture():
    """Sol 12-03：今次影到部分場次價 = 已開盤；dashboard 舊卡零價都唔准豁免。"""
    gosford = "2026-12-03 Gosford Race 1-8"
    runlog = MagicMock()
    runlog.data = {"meetings_processed": [], "steps": [
        {"step": "odds-snapshot", "meeting": gosford, "status": "partial"}],
        "dashboard_validation": {"odds_not_open": ["2026-12-03|Gosford"]}}
    with patch.object(S, "close_browser"):
        assert S.finish_run(runlog, True, False) == S.EXIT_TEMPORARY


def test_unopened_exemption_ignores_later_missing_after_partial():
    """Sol 12-03 r2：早更 partial、之後補價覆核寫 missing —— 曾經有價就唔准豁免。"""
    gosford = "2026-12-03 Gosford Race 1-8"
    runlog = MagicMock()
    runlog.data = {"meetings_processed": [], "steps": [
        {"step": "odds-snapshot", "meeting": gosford, "status": "partial"},
        {"step": "odds-snapshot", "meeting": gosford, "status": "missing"}],
        "dashboard_validation": {"odds_not_open": ["2026-12-03|Gosford"]}}
    with patch.object(S, "close_browser"):
        assert S.finish_run(runlog, True, False) == S.EXIT_TEMPORARY


def test_dashboard_checks_prices_per_race_and_runner():
    payload = {"meetings": [{"date": "2026-10-16", "venue": "Gatton", "region": "au"}],
               "races": {"2026-10-16|Gatton": {"races_by_analyst": {"Kelvin": [
                   {"race_number": 1, "horses": [{"market_win_odds": 3, "market_place_odds": 1.5}, {}]},
                   {"race_number": 2, "horses": [{}]}]}}}}
    issues = dashboard_odds_issues(payload, "2026-10-16")
    assert len(issues) == 2 and "1/2" in issues[0] and "0/1" in issues[1]
    assert dashboard_odds_issues(payload, "2026-10-17") == []


def test_live_odds_failure_is_not_reported_as_healthy():
    with patch.object(H, "read_live_dashboard", return_value=None):
        assert H.live_odds_issues("2026-10-16")


def _payload(meetings):
    """meetings = {venue: [[(win, place), ...] per race]}"""
    out = {"meetings": [], "races": {}}
    for venue, races in meetings.items():
        out["meetings"].append({"region": "AU", "date": "2026-11-25", "venue": venue})
        out["races"][f"2026-11-25|{venue}"] = {"races_by_analyst": {"auto": [
            {"race_number": i + 1, "horses": [{"market_win_odds": w, "market_place_odds": p} for w, p in race]}
            for i, race in enumerate(races)]}}
    return out


def test_unopened_meeting_is_not_a_real_issue():
    """2026-11-25：晚更睇下一日、細郊區場冇定額盤 —— 成個場次 0 價、其他場次正常 = 未開盤，唔令 run partial。"""
    from odds_quality import split_unopened_markets
    p = _payload({"Wyong": [[(3.0, 1.5), (5.0, 2.0), (6.0, 2.2), (8.0, 2.6), (11.0, 3.0)]],   # 證明場要 >4 匹
                  "Geelong": [[(None, None), (None, None)], [(None, None)]]})
    real, unopened = split_unopened_markets(p)
    assert unopened == ["2026-11-25|Geelong"] and real == []


def test_partly_priced_race_and_all_unpriced_stay_real():
    from odds_quality import split_unopened_markets
    partial = _payload({"Wyong": [[(3.0, 1.5), (None, None)]], "Geelong": [[(None, None)]]})
    real, unopened = split_unopened_markets(partial)
    assert unopened == [] and len(real) == 2            # 冇一個場次全部有價 → 唔可以證明抓價正常
    broken = _payload({"Wyong": [[(None, None)]], "Geelong": [[(None, None)]]})
    real, unopened = split_unopened_markets(broken)
    assert unopened == [] and len(real) == 2            # 全部冇價 = 抓價壞咗，照報


def test_four_runners_win_only_is_ok_but_five_runners_missing_place_still_fails():
    """澳洲 ≤4 匹冇位置盤（Sportsbet 唔開 Fixed Place），只要有獨贏就唔算問題；>4 匹缺位置照報。"""
    from odds_quality import split_unopened_markets
    four = _payload({"Sunshine Coast": [[(2.1, None), (3.5, None), (5.0, None), (8.0, None)]]})
    assert dashboard_odds_issues(four) == []
    assert split_unopened_markets(four) == ([], [])

    five = _payload({"Sunshine Coast": [[(2.1, 1.2), (3.5, 1.5), (5.0, 2.0), (8.0, 2.8), (11.0, None)]]})
    issues = dashboard_odds_issues(five)
    assert len(issues) == 1 and "4/5 runners" in issues[0]
    real, unopened = split_unopened_markets(five)
    assert real == issues and unopened == []


def test_abandoned_venue_is_exempted_while_other_venues_still_checked():
    """AllRacing 標記全場取消嘅 venue 唔報缺價；其他 venue 照驗，預設 abandoned=() 行為不變。"""
    from odds_quality import split_unopened_markets
    p = _payload({
        "Grafton": [[(3.0, 1.5), (None, None)]],
        "Wyong": [[(4.0, 1.8), (None, None)]],
    })
    assert len(dashboard_odds_issues(p)) == 2
    assert len(split_unopened_markets(p)[0]) == 2

    issues = dashboard_odds_issues(p, abandoned=["Grafton"])
    assert len(issues) == 1 and "Wyong" in issues[0]
    real, unopened = split_unopened_markets(p, abandoned=["Grafton"])
    assert real == issues and unopened == []

    all_zero_abandoned = _payload({
        "Grafton": [[(None, None), (None, None)]],
        "Wyong": [[(3.0, 1.5), (5.0, 2.0)]],
    })
    assert split_unopened_markets(all_zero_abandoned, abandoned=["Grafton"]) == ([], [])


def test_identity_miss_is_never_reported_as_unopened():
    """I353（2026-12-26 Morphettville／Esperance）：抓價時場名身份配唔到嘅場次 0 價，唔可以當未開盤。"""
    from odds_quality import split_unopened_markets
    wyong = [[(3.0, 1.5), (5.0, 2.0), (6.0, 2.2), (8.0, 2.6), (11.0, 3.0)]]
    p = _payload({"Wyong": wyong, "Morphettville": [[(None, None)], [(None, None)]],
                  "Geelong": [[(None, None)]]})
    assert split_unopened_markets(p)[1] == ["2026-11-25|Geelong", "2026-11-25|Morphettville"]
    real, unopened = split_unopened_markets(p, identity_missed=["2026-11-25|Morphettville"])
    assert unopened == ["2026-11-25|Geelong"]                        # 真未開盤照豁免
    assert real[0] == "2026-11-25|Morphettville: Sportsbet 場名身份配唔到（唔係未開盤）"
    assert sum(r.startswith("2026-11-25|Morphettville R") for r in real) == 2
    # 另一日嘅身份記錄唔影響今日
    assert split_unopened_markets(p, identity_missed=["2026-11-24|Morphettville"])[1] == \
        ["2026-11-25|Geelong", "2026-11-25|Morphettville"]


def test_dated_abandoned_only_exempts_that_day():
    """"日期|venue" 只豁免嗰日；同名馬場另一日照驗（排程傳嘅係呢個格式）。"""
    from odds_quality import split_unopened_markets
    p = _payload({"Grafton": [[(3.0, 1.5), (None, None)]]})
    day = p["meetings"][0]["date"]
    assert split_unopened_markets(p, abandoned=[f"{day}|Grafton"]) == ([], [])
    assert len(split_unopened_markets(p, abandoned=["1999-01-01|Grafton"])[0]) == 1


def test_has_prices_accepts_win_only_for_small_fields():
    """≤4 匹冇位置盤：快照有獨贏就算有價；5 匹以上照要贏＋位。"""
    from odds_quality import has_prices
    four = {"1": [2.0, None], "2": [3.0, None], "3": [5.0, None], "4": [9.0, None]}
    assert has_prices(four, field_size=4)
    assert not has_prices(four)                          # 唔知馬數 → 照舊要贏＋位
    assert not has_prices({str(n): [2.0 + n, None] for n in range(1, 6)}, field_size=5)
    assert has_prices({str(n): [2.0 + n, 1.5] for n in range(1, 6)}, field_size=5)
    # 稀疏快照：5 匹場只記到 1 匹獨贏（快照只寫有價嘅馬）→ 唔可以當 ≤4 匹
    assert not has_prices({"1": [2.0, None]}, field_size=5)


def test_small_field_only_meeting_does_not_prove_place_prices_work():
    """淨係細場獨贏齊嘅場次唔可以證明抓價冇壞，令大場全缺位置價被當未開盤。"""
    from odds_quality import split_unopened_markets
    p = _payload({
        "Tiny": [[(2.0, None), (3.0, None), (5.0, None)]],
        "Big": [[(2.0, None), (3.0, None), (5.0, None), (8.0, None), (12.0, None)]],
    })
    real, unopened = split_unopened_markets(p)
    assert unopened == [] and len(real) == 1 and "Big" in real[0]


def test_starter_count_excludes_scratched(tmp_path):
    """Racecard 列 8 匹、4 匹 status:Scratched → 實際 4 匹（2026-11-29 Sunshine Coast R2）。"""
    from odds_quality import starter_count
    card = "\n".join(
        f"{n}. Horse {n}" + (" - status:Scratched" if n in (1, 2, 4, 8) else f" ({n})")
        for n in range(1, 9))
    (tmp_path / "2026-11-29 Sunshine Coast Race 2 Racecard.md").write_text(card + "\n", encoding="utf-8")
    assert starter_count(tmp_path, 2) == 4
    assert starter_count(tmp_path, 3) is None
    from unittest.mock import patch as _patch
    with _patch("pathlib.Path.read_text", side_effect=PermissionError("denied")):
        assert starter_count(tmp_path, 2) is None       # 讀唔到 → 唔知馬數，唔中止掃描


def test_partial_outcome_records_every_reason():
    """Sol 2026-11-30 (c2)：job_freshness 只豁免淨係 odds 嘅 partial，所以 producer 要明寫全部原因。"""
    def partial_reasons(runlog, hard):
        with patch.object(S, "close_browser"):
            S.finish_run(runlog, True, hard)
        calls = [c for c in runlog.step.call_args_list if c.args[:2] == ("outcome", "partial")]
        return calls[-1].kwargs["reasons"]

    def log(**extra):
        rl = MagicMock()
        rl.data = {"meetings_processed": [], "steps": [
            {"step": "odds-snapshot", "meeting": "Gatton", "status": "missing"}], **extra}
        return rl

    assert partial_reasons(log(), False) == ["odds_missing"]
    assert partial_reasons(log(), True) == ["hard_temporary", "odds_missing"]
    assert partial_reasons(log(publication_rejected=["x"]), False) == ["odds_missing", "publication_rejected"]


def test_win_only_large_field_is_not_unopened():
    from odds_quality import split_unopened_markets
    p = _payload({"Healthy": [[(3, 1.5)] * 5], "MissingPlace": [[(3, None)] * 5]})
    real, unopened = split_unopened_markets(p)
    assert unopened == []
    assert any("MissingPlace" in issue for issue in real)


def test_ingest_from_date_rolling_window_and_override():
    from types import SimpleNamespace
    from datetime import date as _date
    import au_daily_schedule as sched

    day = _date(2026, 12, 2)
    assert sched.ingest_from_date(SimpleNamespace(ingest_from_date=None), day) == "2026-10-18"
    assert sched.ingest_from_date(SimpleNamespace(ingest_from_date="2026-07-01"), day) == "2026-07-01"
    assert sched.ingest_from_date(SimpleNamespace(), day) == "2026-10-18"


def test_identity_miss_only_applies_to_affected_race():
    from odds_quality import split_unopened_markets
    wyong = [[(3.0, 1.5)] * 5]
    p = _payload({'Wyong': wyong, 'Esperance': [[(3.0, 1.5)], [(None, None)]]})
    real, _ = split_unopened_markets(p, identity_missed=['2026-11-25|Esperance|R1'])
    assert not any('身份配唔到' in item for item in real)
    assert any('Esperance R2' in item for item in real)
    real, _ = split_unopened_markets(p, identity_missed=['2026-11-25|Esperance|R2'])
    assert any('身份配唔到' in item for item in real)
