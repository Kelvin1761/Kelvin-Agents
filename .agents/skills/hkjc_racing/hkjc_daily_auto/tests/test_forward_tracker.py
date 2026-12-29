"""Forward 測試追蹤表：夠數提一次、冇累積要報、預先登記 A/B 只判一次、永遠唔改模型。"""
from __future__ import annotations

import json
import sys
import pytest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hkjc_forward_tracker as tracker  # noqa: E402
_real_registered_child = tracker._registered_child


@pytest.fixture(autouse=True)
def isolate_registered_discovery(monkeypatch):
    # Ordinary tracker tests must never query the live registry or wait 600s.
    monkeypatch.setattr(tracker, '_registered_child', lambda timeout: ({}, [], {}))


def _meeting(root: Path, name: str, races: int, awt: set[int] = frozenset(), trackwork: bool = False,
             group: set[int] = frozenset()) -> None:
    m = root / name
    m.mkdir()
    payload = {str(i): {"results": [{"pos": "1"}]} for i in range(1, races + 1)}
    (m / f"{name}_全日賽果.json").write_text(json.dumps(payload), encoding="utf-8")
    for i in range(1, races + 1):
        surface = "全天候跑道" if i in awt else "草地"
        klass = "二級賽" if i in group else "第三班"
        (m / f"{name[5:10]} Race {i} 排位表.md").write_text(f"場地: {surface}\n班次: {klass}\n", encoding="utf-8")
    if trackwork:
        (m / f"{name[:10]} Race 1 晨操.json").write_text("{}", encoding="utf-8")


def _ledger(path: Path, summary: dict, rows: list[dict]) -> Path:
    path.write_text(json.dumps({"summary": summary, "rows": rows}), encoding="utf-8")
    return path


def _test(key):
    return next(t for t in tracker.FORWARD_TESTS if t.key == key)


def _open_group_test():
    """group_model_shadow 2026-12-23 已停；用佢未停時嘅設定測分級賽計數機制。"""
    from dataclasses import replace
    return replace(_test("group_model_shadow"), decided="")


def test_debut_trainer_extension_preserves_old_verdict_and_judges_at_200(tmp_path, monkeypatch):
    old = _test("debut_trainer_post_live")
    new = _test("debut_trainer_post_live_200")
    assert old.decided and new.minimum == 200 and new.since == old.since
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (old, new))
    count = [199]
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: count[0])
    previous = {"line": "70 場舊判決", "count": 70}
    state = {tracker.STATE_KEY: {"judged": {old.key: previous.copy()}}}
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        if "run" in cmd:
            out.write_text("".join(json.dumps({"meeting": "m", "race": i}) + "\n" for i in range(200)))
        else:
            out.write_text(json.dumps({"races": 200, "races_with_ranking_change": 0, "verdict": {"detail": {
                "primary": {"gold": {"delta": 0, "ci_low": 0, "ci_high": 0}, "good_positional": {"delta": 0, "ci_low": 0, "ci_high": 0}},
                "ranking": {"ndcg_at5": {"delta": 0, "ci_low": 0, "ci_high": 0}}}}}))
        return 0, "ok"

    kwargs = dict(root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                  out_dir=tmp_path / "out", stamp=lambda: "now")
    assert tracker.judge_ready(state, **kwargs) == [] and not calls
    count[0] = 200
    assert tracker.judge_ready(state, **kwargs)
    assert state[tracker.STATE_KEY]["judged"][old.key] == previous
    assert state[tracker.STATE_KEY]["judged"][new.key]["count"] == 200
    assert tracker.judge_ready(state, **kwargs) == [] and len(calls) == 3


def test_foreign_scored_counts_only_finished_recorded_visitors(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-13_ShaTin'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': [
        {'horse_no': '1', 'pos': '1'}, {'horse_no': '2', 'pos': 'WV'},
        {'horse_no': '3', 'pos': '2'}]}}))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'hkjc_wong_choi_auto' / 'scripts'))
    import hkjc_shadow_monitor
    snapshot = meeting / 'snapshot'
    snapshot.mkdir()
    (snapshot / 'Race_1_Logic.json').write_text(json.dumps({'foreign_scored': {
        'horses': {'1': {}, '2': {}}}}))
    (meeting / 'Race_1_Logic.json').write_text(json.dumps({'foreign_scored': {
        'horses': {'3': {}}}}))
    monkeypatch.setattr(hkjc_shadow_monitor, '_prerace_snapshot', lambda _: (snapshot, {}))
    from dataclasses import replace
    test = _test('foreign_scored')
    assert test.minimum == 40 and 'D20' in test.decided   # 已判：總板顯示已判，計數函數照舊
    test = replace(test, decided='')
    assert tracker.progress(test, root=tmp_path, ledger={}, state={})['count'] == 1
    def invalid_snapshot(_):
        raise RuntimeError('hash mismatch')
    monkeypatch.setattr(hkjc_shadow_monitor, '_prerace_snapshot', invalid_snapshot)
    assert tracker.progress(test, root=tmp_path, ledger={}, state={})['count'] == 0


def test_shadow_profile_ready_collecting_and_stalled(tmp_path):
    ledger = tracker._ledger_summary(_ledger(tmp_path / "l.json", {
        "race_shape_legacy_unbounded": {"active_races": 81, "races": 90},
        "race_shape_st_draw70": {"active_races": 59, "races": 60},
        "trainer_recency_st_early90": {"active_races": 0, "races": 30},
    }, [{"profile": "race_shape_st_draw70"}] * 25))
    get = lambda key: tracker.progress(_test(key), root=tmp_path, ledger=ledger, state={})
    assert get("race_shape_legacy_unbounded")["status"] == "ready"
    assert get("race_shape_st_draw70")["status"] == "decided"
    assert get("trainer_recency_st_early90")["status"] == "decided"
    # t02 2026-11-23 Stage 4 review 判咗（REJECT）→ 只顯示結論
    assert get("weight_refit_t02")["status"] == "decided"
    # 人手判咗嘅 rollback 對照只顯示結論，唔再提醒
    assert get("race_shape_v2_legacy_hv")["status"] == "decided"
    assert get("pre_race_draw_context_v1_generic")["status"] == "decided"


def test_stopped_shadows_do_not_remind_when_ready(tmp_path, monkeypatch):
    names = ("race_shape_st_draw70", "trainer_recency_st_early90")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", tuple(_test(name) for name in names))
    ledger_path = _ledger(tmp_path / "l.json", {name: {"active_races": 100} for name in names}, [])
    sent = []
    state = {}
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=lambda message: sent.append(message) or True)
    assert not sent
    assert all(tracker.progress(_test(name), root=tmp_path, ledger=tracker._ledger_summary(ledger_path), state=state)["status"] == "decided" for name in names)


def test_race_awt_and_trackwork_counts_respect_since(tmp_path):
    _meeting(tmp_path, "2026-10-07_HappyValley", 9, trackwork=True)
    _meeting(tmp_path, "2026-10-11_ShaTin", 10, trackwork=True)
    _meeting(tmp_path, "2026-10-28_ShaTin", 9, awt=set(range(1, 10)))
    assert tracker._race_count(tmp_path, "2026-10-11") == 19
    assert tracker._awt_race_count(tmp_path, "2026-10-28") == 9
    assert tracker._awt_race_count(tmp_path, "2026-10-29") == 0
    assert tracker._trackwork_meetings(tmp_path) == 2


def test_rail_ledger_needs_both_venues(tmp_path):
    test = _test("rail_bias")
    get = lambda: tracker.progress(test, root=tmp_path, ledger={}, state={})
    assert get()["status"] == "unknown"  # ledger 未有
    rows = [{"meeting": f"2026-{i:03d}_ShaTin", "venue": "沙田", "race": r} for i in range(60) for r in (1, 2)]
    rows += [{"meeting": f"2026-{i:03d}_HappyValley", "venue": "跑馬地", "race": 1} for i in range(59)]
    path = tmp_path / tracker.RAIL_LEDGER_NAME
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    item = get()
    assert (item["count"], item["status"]) == (59, "collecting")  # 逐場行唔係逐日；跑馬地差一日
    assert "沙田 60" in item["note"] and "跑馬地 59" in item["note"]
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"meeting": "2026-999_HappyValley", "venue": "跑馬地", "race": 1}) + "\n")
    assert get()["status"] == "ready"


def test_remind_sends_once_per_status(tmp_path):
    ledger_path = _ledger(tmp_path / "l.json", {"race_shape_legacy_unbounded": {"active_races": 81}}, [])
    sent: list[str] = []
    state: dict = {}
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=lambda m: sent.append(m) or True)
    assert len(sent) == 1 and "夠數" in sent[0] and "EXP-20261008-03" in sent[0]
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=lambda m: sent.append(m) or True)
    assert len(sent) == 1


def test_failed_telegram_is_not_marked(tmp_path):
    ledger_path = _ledger(tmp_path / "l.json", {"race_shape_legacy_unbounded": {"active_races": 81}}, [])
    state: dict = {}
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=lambda m: False)
    assert "race_shape_legacy_unbounded" not in state[tracker.STATE_KEY]["notified"]


def _fake_run(deltas, bounds=None):
    bounds = bounds or [(v, v) for v in deltas]
    calls = []

    def run(cmd, *, timeout=0, env_overlay=None):
        calls.append(cmd)
        if "run" in cmd:
            out = Path(cmd[cmd.index("--out") + 1])
            out.write_text("".join(json.dumps({"meeting": "m", "race": i}) + "\n" for i in range(61)), encoding="utf-8")
        if "compare" in cmd:
            out = Path(cmd[cmd.index("--out") + 1])
            out.write_text(json.dumps({"races": 61, "races_with_ranking_change": int(any(deltas)), "verdict": {"detail": {
                "primary": {"gold": {"delta": deltas[0], "ci_low": bounds[0][0], "ci_high": bounds[0][1]}, "good_positional": {"delta": deltas[1], "ci_low": bounds[1][0], "ci_high": bounds[1][1]}},
                "ranking": {"ndcg_at5": {"delta": deltas[2], "ci_low": bounds[2][0], "ci_high": bounds[2][1]}}}}}), encoding="utf-8")
        return 0, "ok"
    return run, calls


def test_harness_ab_is_judged_once_and_frozen(tmp_path):
    for name in ("2026-10-11_ShaTin", "2026-10-14_HappyValley", "2026-10-19_ShaTin",
                 "2026-10-21_HappyValley", "2026-10-25_ShaTin", "2026-10-28_ShaTin"):
        _meeting(tmp_path, name, 11)
    run, calls = _fake_run((0.0, 0.01, 0.002))
    state: dict = {}
    lines = tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                                out_dir=tmp_path / "fc", stamp=lambda: "now")
    # 10-11 起只得 l400_standardised 未判（gear_removed、weight_rating_gap 已 decided）
    assert len(calls) == 3 and "--arm" in calls[1] and "fixed_rule" in calls[2]
    assert lines and "L400" in lines[0] and "建議上線" in lines[0]
    frozen = state[tracker.STATE_KEY]["judged"]["l400_standardised"]
    assert frozen["passed"] is True and frozen["count"] == 61
    assert len(frozen["evidence"]) == 3 and all(len(value) == 64 for value in frozen["evidence"].values())
    assert frozen["missing_baseline"] == frozen["missing_candidate"] == []
    again = tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                                out_dir=tmp_path / "fc", stamp=lambda: "now")
    assert again == [] and len(calls) == 3
    item = tracker.progress(_test("l400_standardised"), root=tmp_path, ledger={}, state=state)
    assert item["status"] == "decided"


def test_harness_ab_negative_delta_keeps_current_model(tmp_path):
    for i in range(6):
        _meeting(tmp_path, f"2026-10-{12 + i:02d}_ShaTin", 11)
    run, _ = _fake_run((0.01, -0.005, 0.002))
    state: dict = {}
    lines = tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                                out_dir=tmp_path / "fc", stamp=lambda: "now")
    assert "維持現狀" in lines[0]
    assert state[tracker.STATE_KEY]["judged"]["l400_standardised"]["passed"] is False


def test_decided_harness_ab_is_never_auto_judged(tmp_path):
    """人手判完（weight_rating_gap 已上線、gear_removed 已剷）就唔准再自動判 —— 否則會對住已改嘅 live 發誤導通知。"""
    for i in range(6):
        _meeting(tmp_path, f"2026-11-{1 + i:02d}_ShaTin", 11)
    run, calls = _fake_run((0.01, 0.0, 0.001))
    state: dict = {}
    tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                        out_dir=tmp_path / "fc", stamp=lambda: "now")
    judged = state[tracker.STATE_KEY]["judged"]
    assert "weight_rating_gap" not in judged and "gear_removed" not in judged
    assert not any("hkjc_arm_weight_rating_gap.py" in " ".join(map(str, c)) for c in calls)


def test_post_live_revert_says_old_version_did_not_lose(tmp_path):
    """EXP-20261111-10：Δ = 舊版 − live，全部 ≥ 0 要講「舊版唔輸」，唔係「建議上線」或「建議剷走」。"""
    for i in range(6):
        _meeting(tmp_path, f"2026-11-{12 + i:02d}_ShaTin", 11)
    run, calls = _fake_run((0.001, 0.001, 0.0))
    state: dict = {}
    lines = tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                                out_dir=tmp_path / "fc", stamp=lambda: "now")
    post = [line for line in lines if "上線後" in line]
    assert post and "舊版唔輸" in post[0] and "剷走" not in post[0]
    assert any("hkjc_arm_revert_rating_gap.py" in " ".join(map(str, c)) for c in calls)


def test_identical_arms_are_judged_as_tie(tmp_path):
    """Sol 覆核 2026-11-24：低覆蓋訊號兩邊完全冇分別（Δ 全 0）唔可以當「全部 ≥ 0」建議退回；唔凍結，繼續收集。"""
    for i in range(6):
        _meeting(tmp_path, f"2026-11-{12 + i:02d}_ShaTin", 11)
    run, _ = _fake_run((0.0, 0.0, 0.0))
    state: dict = {}
    lines = tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                                out_dir=tmp_path / "fc", stamp=lambda: "now")
    assert lines and all("未分到" in line for line in lines)
    assert all(v["passed"] is False and len(v["evidence"]) == 3 for v in state[tracker.STATE_KEY]["judged"].values())


def test_not_enough_races_runs_nothing(tmp_path):
    _meeting(tmp_path, "2026-10-11_ShaTin", 10)
    run, calls = _fake_run((0, 0, 0))
    assert tracker.judge_ready({}, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                               out_dir=tmp_path / "fc", stamp=lambda: "now") == []
    assert calls == []


def test_section_lists_every_test_and_frozen_state_judges(tmp_path):
    state = {"first_section_forward_final": {"line": "🏇 前速 forward：150 場｜判定 REVERT"}}
    text = tracker.section(state, root=tmp_path, ledger_path=None)
    assert text.count("\n") >= len(tracker.FORWARD_TESTS)
    assert "✅ 頭段速度（已退回）" in text and "REVERT" in text


def test_live_nights_count_only_complete_race_nights(tmp_path):
    live = tmp_path / "HKJC_Race_Results_Database" / "_live"
    live.mkdir(parents=True)
    (live / "2026-11-01.state.json").write_text(json.dumps({"1": {"captured_at": "x"}}))          # before since
    (live / "2026-11-04.state.json").write_text(json.dumps({"1": {"captured_at": "x"}, "2": {"captured_at": "y"}}))
    (live / "2026-11-08.state.json").write_text(json.dumps({"1": {"captured_at": "x"}, "2": {"gave_up": "y"}}))
    (live / "2026-11-11.state.json").write_text(json.dumps({"1": {"captured_at": "x"}, "2": {"attempts": 3}}))  # still running
    for day in ("2026-11-04", "2026-11-08", "2026-11-11"):
        meeting = tmp_path / f"{day}_HappyValley"
        meeting.mkdir()
        (meeting / "Extraction_Readiness.json").write_text(json.dumps({"expected_races": 2}))
    assert tracker._live_nights(tmp_path, "2026-11-04") == (1, 1)
    item = tracker.progress(_test("live_track_bias"), root=tmp_path, ledger={}, state={})
    assert item["count"] == 1 and item["status"] == "collecting" and "1 晚唔完整" in item["note"]


def _speedpro(root: Path, folder: str, stamp: str, races: int) -> None:
    snap = root / "_speedpro_snapshots" / folder / stamp
    snap.mkdir(parents=True)
    for i in range(1, races + 1):
        (snap / f"sg_race_{i}.json").write_text("{}", encoding="utf-8")


def test_speedpro_counts_only_races_with_a_pre_race_snapshot(tmp_path):
    test = _test("speedpro_energy_diff")
    get = lambda: tracker.progress(test, root=tmp_path, ledger={}, state={})
    _meeting(tmp_path, "2026-11-08_ShaTin", 11)                    # 登記日之前：唔數
    _speedpro(tmp_path, "2026-11-08_ST", "20261107T050004Z", 11)
    _meeting(tmp_path, "2026-11-11_HappyValley", 9)                # 賽日朝早抓：賽前
    _speedpro(tmp_path, "2026-11-11_HV", "20261111T014500Z", 8)    # 第 9 場冇檔
    _meeting(tmp_path, "2026-11-15_ShaTin", 10)                    # 只有開跑後抓嘅：唔算
    _speedpro(tmp_path, "2026-11-15_ST", "20261115T060000Z", 10)
    assert tracker._speedpro_race_count(tmp_path, test.since) == (8, 11)
    item = get()
    assert (item["count"], item["status"]) == (8, "collecting")
    assert "11 場" in item["note"]
    assert tracker.speedpro_pre_race_snapshot(tmp_path, "2026-11-15_ShaTin") is None


def test_speedpro_collector_gone_quiet_is_reported(tmp_path):
    for day in ("2026-11-11_HappyValley", "2026-11-15_ShaTin", "2026-11-18_HappyValley"):
        _meeting(tmp_path, day, 9)
    item = tracker.progress(_test("speedpro_energy_diff"), root=tmp_path, ledger={}, state={})
    assert item["status"] == "stalled" and "收集器" in item["note"]


def _results(root: Path, name: str, races: dict) -> None:
    """races: {race_no: [(horse_no, brand, jockey, pos), ...]}"""
    m = root / name
    m.mkdir(exist_ok=True)
    payload = {str(rn): {"race_no": rn, "results": [
        {"pos": str(pos), "horse_no": str(no), "horse_name": f"馬{no}({brand})", "jockey": jockey, "win_odds": "5"}
        for no, brand, jockey, pos in rows]} for rn, rows in races.items()}
    (m / f"{name}_全日賽果.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_slimmed_forward_tests_are_closed_without_verdict(tmp_path):
    """EXP-20261223-06：停咗嘅測試顯示原因，唔再數、唔再自動判。"""
    stopped = {"l200c_shadow", "form_patterns_shadow", "weight_rating_shadow", "group_rating_shadow",
               "awt_figure_shadow", "trial_time_shadow", "purton_rival", "group_model_shadow",
               "joint_signals_shadow", "joint_signals_lean_shadow"}
    assert {t.key for t in tracker.FORWARD_TESTS if "EXP-20261223-06" in t.decided} == stopped
    for key in stopped:
        item = tracker.progress(_test(key), root=tmp_path, ledger={}, state={})
        assert item["status"] == "decided" and "停 forward" in item["note"]


def test_purton_rival_counts_only_when_purton_rides_another_horse_in_the_same_race(tmp_path):
    from dataclasses import replace
    import hkjc_purton_rival as pr
    _results(tmp_path, "2026-11-08_ShaTin", {1: [(1, "A001", "潘頓", 1), (2, "B002", "潘頓", 4), (3, "C003", "潘頓", 2)]})
    _results(tmp_path, "2026-11-11_HappyValley", {
        1: [(1, "A001", "田泰安", 3), (2, "X009", "潘頓", 1)],   # A001：潘頓同場揀咗 X009 → case
        2: [(1, "B002", "巴度", 2)],                             # B002：潘頓唔喺呢場 → 唔係
        3: [(1, "C003", "潘頓", 5)],                             # C003：潘頓留低 → 唔係
    })
    _results(tmp_path, "2026-11-15_ShaTin", {1: [(1, "A001", "田泰安", "WV"), (2, "Y010", "潘頓", 2)]})  # 退出唔計
    cases = pr.rival_cases(tmp_path, "2026-11-11")
    assert [(c["date"], c["horse"]) for c in cases] == [("2026-11-11", "A001")]
    assert pr.rival_cases(tmp_path, "2026-11-12") == []
    item = tracker.progress(replace(_test("purton_rival"), decided=""), root=tmp_path, ledger={}, state={})
    assert (item["count"], item["status"]) == (1, "collecting")


def test_purton_rival_never_uses_same_day_history(tmp_path):
    import hkjc_purton_rival as pr
    # 同一日上一場潘頓騎過唔算「上仗」（同一匹馬一日唔會跑兩場；呢度防住計法本身）
    _results(tmp_path, "2026-11-11_HappyValley", {1: [(1, "A001", "潘頓", 1)], 2: [(1, "A001", "田泰安", 1), (2, "Z", "潘頓", 2)]})
    assert pr.rival_cases(tmp_path, "") == []


def test_group_model_shadow_counts_only_group_races(tmp_path):
    """G2a 只郁分級賽：普通場次唔計數，否則一個月就「夠數」而其實得幾場分級賽。"""
    _meeting(tmp_path, "2026-11-22_ShaTin", 10, group={8})
    _meeting(tmp_path, "2026-11-25_HappyValley", 9)
    assert tracker._group_race_count(tmp_path, "2026-11-17") == 1
    item = tracker.progress(_open_group_test(), root=tmp_path, ledger={}, state={})
    assert item["count"] is None and item["rough_count"] == 1 and item["status"] == "collecting"


def test_state_judge_count_uses_since_even_without_frozen_state(tmp_path):
    _meeting(tmp_path, "2026-10-11_ShaTin", 10)
    _meeting(tmp_path, "2026-10-18_ShaTin", 9)
    _meeting(tmp_path, "2026-10-25_ShaTin", 8)
    test = _test("first_section")
    got = tracker.progress(test, root=tmp_path, ledger={}, state={})
    assert got["count"] == 17 and got["status"] == "collecting"
    state = {"first_section_forward_final": {"line": "REVERT"}}
    got = tracker.progress(test, root=tmp_path, ledger={}, state=state)
    assert got["count"] is None and got["status"] == "decided"      # 定案唔再跟賽果場數增長


def test_shadow_profile_with_rollback_gate_decision_is_decided(tmp_path):
    key = "race_shape_legacy_unbounded"
    base = {"active_races": 137, "races": 140}
    for gate in ({"status": "retain_experimental_live"}, {"verdict": "retain_experimental_live"}):
        ledger = {key: {**base, "rollback_gate": gate}}
        got = tracker.progress(_test(key), root=tmp_path, ledger=ledger, state={})
        assert got["status"] == "decided" and got["verdict"] == "retain_experimental_live"
        assert "維持試上線（gate 判定）" in got["note"]
    got = tracker.progress(_test(key), root=tmp_path, ledger={key: base}, state={})
    assert got["status"] == "ready"


def test_rollback_gate_retain_is_recorded_silently(tmp_path):
    key = "race_shape_legacy_unbounded"
    ledger_path = _ledger(tmp_path / "l.json", {key: {"active_races": 137, "races": 140,
                                                      "rollback_gate": {"status": "retain_experimental_live"}}}, [])
    state, sent = {}, []
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=lambda m: sent.append(m) or True)
    assert not sent
    assert state[tracker.STATE_KEY]["notified"][key] == "decided"
    n = len(sent)
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=lambda m: sent.append(m) or True)
    assert len(sent) == n                                    # 只提一次
    # 舊 state 已經因「夠數」標 ready 提過 → 唔重複
    old = {tracker.STATE_KEY: {"notified": {key: "ready"}}}
    sent2 = []
    tracker.remind(old, root=tmp_path, ledger_path=ledger_path, notify=lambda m: sent2.append(m) or True)
    assert not sent2


def test_decided_state_judge_uses_frozen_count_and_undecided_is_rough(tmp_path):
    _meeting(tmp_path, "2026-10-18_ShaTin", 9)
    _meeting(tmp_path, "2026-10-25_ShaTin", 8)
    test = _test("first_section")
    rough = tracker.progress(test, root=tmp_path, ledger={}, state={})
    assert rough["count"] == 17 and rough["rough"] and "粗計" in rough["note"]
    assert "約17" in tracker._line(test, rough)
    frozen = {"first_section_forward_final": {"line": "前速：12 場｜判定 REVERT", "races": 12}}
    got = tracker.progress(test, root=tmp_path, ledger={}, state=frozen)      # 賽果已有 17 場，定案用凍結 12
    assert got["status"] == "decided" and got["count"] == 12
    legacy = {"first_section_forward_final": {"line": "前速：13 場｜判定 REVERT"}}   # 舊檔冇 races → 解 line
    assert tracker.progress(test, root=tmp_path, ledger={}, state=legacy)["count"] == 13
    got = tracker.progress(test, root=tmp_path, ledger={}, state={"first_section_forward_final": {"line": "REVERT"}})
    assert got["count"] is None                                              # 冇樣本數就唔扮有


def test_pair_threshold_and_board(tmp_path, monkeypatch):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 60)
    board = tmp_path / "board"
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(board))
    state = {}
    calls = []
    def run(cmd, **kwargs):
        calls.append(cmd)
        path = Path(cmd[cmd.index("--out") + 1])
        rows = [{"meeting": "m", "race": 1}]
        if "--arm" not in cmd:
            rows += [{"meeting": "m", "race": i} for i in range(2, 61)]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return 0, "ok"
    tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h"), python="py", out_dir=tmp_path / "out", stamp=lambda: "now")
    assert len(calls) == 2 and not state[tracker.STATE_KEY]["judged"]
    assert tracker.progress(test, root=tmp_path, ledger={}, state=state)["count"] == 1
    messages = tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: True)
    assert messages == []
    row = json.loads((board / "hkjc.json").read_text())["tests"][0]
    assert (row["count"], row["status"]) == (1, "collecting")


def test_legacy_evidence_lookup_and_keyed_paths(tmp_path):
    test = _test("warmup_entry_shadow")
    legacy = tmp_path / test.experiment
    legacy.mkdir()
    assert tracker.evidence_paths(tmp_path, test)[0] == legacy / "fwd_base.jsonl"
    (legacy / test.key).mkdir()
    assert tracker.evidence_paths(tmp_path, test)[0] == legacy / "fwd_base.jsonl"
    (legacy / test.key / ".complete").write_text("complete")
    assert tracker.evidence_paths(tmp_path, test)[0] == legacy / test.key / "fwd_base.jsonl"


def test_eligible_keys_match_dead_fields_and_last_row(tmp_path):
    path = tmp_path / "rows.jsonl"
    rows = [{"meeting": "m", "race": 1}, {"meeting": "m", "race": 2},
            {"meeting": "m", "race": 2, "meeting_dead_fields": ["speed_score"]},
            {"meeting": "m", "race": 3, "error": "failed"}]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert tracker._eligible_keys(path) == {("m", 1)}


def test_group_pairs_notify_without_all_class_verdict(tmp_path, monkeypatch):
    from dataclasses import replace
    test = replace(_open_group_test(), minimum=2)
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    _meeting(tmp_path, "2026-11-22_ShaTin", 3, group={1})
    state = {}
    calls = []
    def run(cmd, **kwargs):
        calls.append(cmd)
        rows = [{"meeting": "2026-11-22_ShaTin", "race": i} for i in (1, 2, 3)]
        Path(cmd[cmd.index("--out") + 1]).write_text("".join(json.dumps(r) + "\n" for r in rows))
        return 0, "ok"
    tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h"), python="py", out_dir=tmp_path / "Forward_Checks", stamp=lambda: "now")
    assert tracker.progress(test, root=tmp_path, ledger={}, state=state)["count"] == 1
    card = tmp_path / "2026-11-22_ShaTin" / "11-22 Race 2 排位表.md"
    card.write_text("班次: 二級賽\n")
    tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h"), python="py", out_dir=tmp_path / "Forward_Checks", stamp=lambda: "now")
    assert len(calls) == 4 and not state[tracker.STATE_KEY]["judged"]
    base, candidate, _ = tracker.evidence_paths(tmp_path / "Forward_Checks", test)
    assert base.parent.parent == tmp_path / "Forward_Checks" / test.experiment / test.key
    assert base.is_file() and candidate.is_file()
    assert tracker.progress(test, root=tmp_path, ledger={}, state=state)["count"] == 2
    messages = tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: True)
    assert len(messages) == 1 and "Claude 手動評估" in messages[0]
    assert not tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: True)


def test_judged_ab_notifies_once_after_failure(tmp_path, monkeypatch):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 60)
    run, _ = _fake_run((0.01, 0.01, 0.01))
    state = {}
    tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h"), python="py", out_dir=tmp_path / "out", stamp=lambda: "now")
    assert not tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: False)
    assert tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: True)
    assert not tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: True)


def test_incomplete_replay_uses_legacy_and_unready_board_collects(tmp_path, monkeypatch):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    legacy = tmp_path / "out" / test.experiment
    legacy.mkdir(parents=True)
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 60)
    tracker.judge_ready({}, root=tmp_path, run_cmd=lambda *a, **k: (1, "failed"), harness=Path("h"), python="py", out_dir=tmp_path / "out", stamp=lambda: "now")
    assert tracker.evidence_paths(tmp_path / "out", test)[0] == legacy / "fwd_base.jsonl"
    board = tmp_path / "board"
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(board))
    tracker.remind({}, root=tmp_path, ledger_path=None, notify=lambda _: True)
    row = json.loads((board / "hkjc.json").read_text())["tests"][0]
    assert row["status"] == "collecting" and row["count"] is None


def test_old_rough_ready_still_notifies_once_when_paired(tmp_path, monkeypatch):
    test = _open_group_test()
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    state = {tracker.STATE_KEY: {"notified": {test.key: "ready"},
                                 "paired": {test.key: test.minimum}}}
    sent = []
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    assert len(sent) == 1 and "Claude 手動評估" in sent[0]
    assert state[tracker.STATE_KEY]["paired_ready_notified"][test.key] is True


def test_group_rerun_preserves_verified_evidence_until_atomic_publish(tmp_path, monkeypatch):
    from dataclasses import replace
    test = replace(_open_group_test(), minimum=1)
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 1)
    monkeypatch.setattr(tracker, "_group_race_keys", lambda *_: {("m", 1)})
    out = tmp_path / "out"
    folder = out / test.experiment / test.key
    folder.mkdir(parents=True)
    for name in ("fwd_base.jsonl", "fwd_candidate.jsonl", ".complete"):
        (folder / name).write_text("old " + name)
    state = {tracker.STATE_KEY: {"paired": {test.key: 1}}}
    old_paths = tracker.evidence_paths(out, test)
    old_contents = [(folder / name).read_bytes() for name in ("fwd_base.jsonl", "fwd_candidate.jsonl", ".complete")]
    def failed(cmd, **kwargs):
        Path(cmd[cmd.index("--out") + 1]).write_text("partial")
        raise TimeoutError("timeout")
    kwargs = dict(root=tmp_path, harness=Path("h"), python="py", out_dir=out, stamp=lambda: "now")
    tracker.judge_ready(state, run_cmd=failed, **kwargs)
    assert tracker.evidence_paths(out, test) == old_paths
    assert [(folder / name).read_bytes() for name in ("fwd_base.jsonl", "fwd_candidate.jsonl", ".complete")] == old_contents
    assert state[tracker.STATE_KEY]["paired"][test.key] == 1
    def success(cmd, **kwargs):
        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps({"meeting": "m", "race": 1, "new": True}) + "\n")
        return 0, "ok"
    tracker.judge_ready(state, run_cmd=success, **kwargs)
    new_paths = tracker.evidence_paths(out, test)
    assert new_paths != old_paths
    assert all(json.loads(p.read_text())["new"] for p in new_paths[:2])
    assert (new_paths[0].parent / ".complete").read_text() == "complete\n"


def test_group_restart_reads_published_count_before_state_save(tmp_path, monkeypatch):
    from dataclasses import replace
    test = replace(_open_group_test(), minimum=1)
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 1)
    monkeypatch.setattr(tracker, "_group_race_keys", lambda *_: {("m", 1)})
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    def run(cmd, **kwargs):
        Path(cmd[cmd.index("--out") + 1]).write_text(json.dumps({"meeting": "m", "race": 1}) + "\n")
        return 0, "ok"
    # The persisted state remains old if the process dies after pointer replacement.
    old_state = {tracker.STATE_KEY: {"paired": {test.key: 0}}}
    import pytest
    class InterruptedCache(dict):
        def __setitem__(self, key, value):
            raise SystemExit("interrupted before state save")
    interrupted_state = {tracker.STATE_KEY: {"paired": InterruptedCache({test.key: 0})}}
    with pytest.raises(SystemExit):
        tracker.judge_ready(interrupted_state, root=tmp_path, run_cmd=run, harness=Path("h"),
                            python="py", out_dir=tmp_path / "Forward_Checks", stamp=lambda: "now")
    base, candidate, _ = tracker.evidence_paths(tmp_path / "Forward_Checks", test)
    assert len(tracker._eligible_keys(base) & tracker._eligible_keys(candidate)) == 1
    assert tracker.progress(test, root=tmp_path, ledger={}, state=old_state)["count"] == 1
    sent = []
    tracker.remind(old_state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    tracker.remind(old_state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    assert len(sent) == 1 and "1/1" in sent[0]


def _group_rig(tmp_path, monkeypatch, minimum, keys):
    from dataclasses import replace
    test = replace(_open_group_test(), minimum=minimum)
    monkeypatch.setattr(tracker, "FORWARD_TESTS", [test])
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: len(keys))
    monkeypatch.setattr(tracker, "_group_race_keys", lambda *_: set(keys))
    monkeypatch.setenv("WC_FORWARD_BOARD_ROOT", str(tmp_path / "board"))
    out = tmp_path / "Forward_Checks"

    def run_n(n):
        def run(cmd, **kwargs):
            rows = [{"meeting": "m", "race": i} for i in range(1, n + 1)]
            Path(cmd[cmd.index("--out") + 1]).write_text("".join(json.dumps(r) + "\n" for r in rows))
            return 0, "ok"
        return run

    def judge(state, run):
        tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h"), python="py",
                            out_dir=out, stamp=lambda: "now")

    def count(state):
        return tracker.progress(test, root=tmp_path, ledger={}, state=state)["count"]
    return test, out, run_n, judge, count


def test_group_rerun_advances_below_minimum_progress(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 21)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 30, keys)
    state = {}
    monkeypatch.setattr(tracker, "_group_race_keys", lambda *_: {("m", 1)})
    judge(state, run_n(20))
    assert count(state) == 1
    monkeypatch.setattr(tracker, "_group_race_keys", lambda *_: keys)
    judge(state, run_n(20))
    assert count(state) == 20
    assert state[tracker.STATE_KEY]["paired"][test.key] == 20


def test_group_legacy_pointer_without_meta_replaced_by_success(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 6)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 30, keys)
    folder = out / test.experiment / test.key
    old = folder / ".evidence-old"
    old.mkdir(parents=True)
    (old / ".complete").write_text("complete\n")
    (folder / ".current").write_text(".evidence-old\n")
    state = {}
    assert count(state) is None
    judge(state, run_n(5))
    assert (folder / ".current").read_text().strip() != ".evidence-old"
    assert count(state) == 5


def test_group_failed_rerun_keeps_old_version_and_count(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 4)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 30, keys)
    state = {}
    judge(state, run_n(3))
    folder = out / test.experiment / test.key
    pointer = (folder / ".current").read_text()
    def timeout(cmd, **kwargs):
        raise TimeoutError("timeout")
    judge(state, timeout)
    assert (folder / ".current").read_text() == pointer
    assert count(state) == 3
    assert sorted(p.name for p in folder.glob(".evidence-*")) == [pointer.strip()]


def test_group_ready_notification_once_across_reruns(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 4)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 3, keys)
    state, sent = {}, []
    judge(state, run_n(3))
    for _ in range(2):
        judge(state, run_n(3))
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    assert len(sent) == 1 and "3/3" in sent[0]


def _age(folder, days):
    import os, time
    for v in folder.glob(".evidence-*"):
        os.utime(v, (time.time() - days * 86400,) * 2)


def test_group_prunes_only_old_versions_keeps_current_and_previous(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 4)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 30, keys)
    folder = out / test.experiment / test.key
    state, seen = {}, []
    for _ in range(3):
        judge(state, run_n(3))
        seen.append((folder / ".current").read_text().strip())
        _age(folder, 8)
    assert len(set(seen)) == 3
    # 第 3 次發佈時第 1 個已超過 7 日：剩第 2（上一個）同第 3（current）。
    assert sorted(p.name for p in folder.glob(".evidence-*")) == sorted(seen[1:])
    assert (folder / ".current").read_text().strip() == seen[2]
    assert count(state) == 3


def test_group_recent_versions_not_pruned(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 4)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 30, keys)
    folder = out / test.experiment / test.key
    state = {}
    for _ in range(3):
        judge(state, run_n(3))
    assert len(list(folder.glob(".evidence-*"))) == 3
    assert count(state) == 3


def test_group_ready_notification_retried_after_send_failure(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 4)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 3, keys)
    state, sent = {}, []
    judge(state, run_n(3))
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: False)
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    assert len(sent) == 1
    assert state[tracker.STATE_KEY]["paired_ready_notified"][test.key] is True


def test_group_prune_failure_is_only_a_warning(tmp_path, monkeypatch):
    keys = {("m", i) for i in range(1, 4)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 30, keys)
    state = {}
    judge(state, run_n(3)); judge(state, run_n(3))
    monkeypatch.setattr(tracker.shutil, "rmtree", lambda p, *a, **k: (_ for _ in ()).throw(OSError("busy"))
                        if ".evidence-" in str(p) and (Path(p) / ".complete").exists() else None)
    judge(state, run_n(3))
    assert count(state) == 3


def test_group_marker_not_persisted_when_send_interrupted(tmp_path, monkeypatch):
    import copy
    import pytest
    keys = {("m", i) for i in range(1, 4)}
    test, out, run_n, judge, count = _group_rig(tmp_path, monkeypatch, 3, keys)
    state, disk = {}, {}
    judge(state, run_n(3))
    def persist():
        disk.update(copy.deepcopy(state))
    def die(_):
        assert not disk
        raise SystemExit("killed during send")
    with pytest.raises(SystemExit):
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=die, persist=persist)
    sent = []
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    assert len(sent) == 1


def test_registered_arms_progress_notify_once_and_isolate(monkeypatch, tmp_path, capsys):
    import sys
    import types
    sha = 'a' * 64
    arms = {name: {'manifest_sha256': sha, 'manifest': {'dsl': {'N': 400, 'min_days': 30}}}
            for name in ('ready', 'paused', 'broken')}
    def run(argv):
        name = argv[-1]
        if name == 'broken':
            raise RuntimeError('runner failed')
        return {'arm_id': name, 'manifest_sha256': sha, 'outcomes_visible': False,
                'state': name if name == 'paused' else 'ready',
                'counts': {'races': 400, 'days': 30},
                'sources': {'offline': ['archive offline'] if name == 'paused' else []}}
    def child(timeout):
        statuses = {}
        for name in arms:
            try:
                statuses[name] = run(['status', '--arm', name])
            except Exception as exc:
                statuses[name] = {'error': f'{type(exc).__name__}: {exc}'}
        return ({n: {'manifest_sha256': sha, 'N': 400, 'min_days': 30} for n in arms}, [], statuses)
    monkeypatch.setattr(tracker, '_registered_child', child)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    rows = []
    class Board:
        @staticmethod
        def row(key, label, experiment, **kwargs):
            return {'key': key, **kwargs}
        @staticmethod
        def publish(domain, data):
            rows[:] = data
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board)
    state, messages = {}, []
    for _ in range(2):
        tracker.remind(state, root=tmp_path, ledger_path=None,
                       notify=lambda msg: messages.append(msg) or True)
    assert len(messages) == 1 and 'ready' in messages[0]
    assert len(rows) == 3
    assert any('港日 30/30' in r['note'] and 'archive offline' in r['note'] for r in rows)
    assert any(r['status'] == 'error' and 'runner failed' in r['note'] for r in rows)
    assert 'runner failed' in capsys.readouterr().out
    assert '港日 30/30' in tracker.section(state, root=tmp_path, ledger_path=None)


def test_registered_refresh_times_out_without_blocking_tracker(monkeypatch, tmp_path, capsys):
    # Sol: a stuck registration/witness flock must not hold up postrace.
    import subprocess
    monkeypatch.setattr(tracker, '_registered_child', _real_registered_child)
    def stuck(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs.get('timeout'))
    monkeypatch.setattr(tracker.subprocess, 'run', stuck)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    state = {tracker.STATE_KEY: {'registered_arms': {'learn_x_aaaaaaaaaaaa': {
        'id': 'x', 'sha': 'a' * 64, 'minimum': 400, 'days_minimum': 30, 'status': 'collecting', 'count': 5, 'days': 1}}}}
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda msg: True)
    entry = state[tracker.STATE_KEY]['registered_arms']['learn_x_aaaaaaaaaaaa']
    assert entry['status'] == 'unknown' and 'TimeoutExpired' in entry['reason']
    assert 'TimeoutExpired' in capsys.readouterr().out


def test_registered_refresh_precedes_old_progress(monkeypatch, tmp_path):
    events = []
    monkeypatch.setattr(tracker, '_registered_tests', lambda state, refresh=False: events.append(('refresh', refresh)) or ())
    monkeypatch.setattr(tracker, 'progress', lambda *a, **kw: events.append('progress') or {'status': 'collecting'})
    tracker.remind({}, root=tmp_path, ledger_path=None, notify=lambda _: True)
    assert events[0:2] == [('refresh', True), 'progress']


def test_unknown_arm_count_renders_dash():
    test = tracker.ForwardTest('x', 'arm', 'exp', 'registered_arm', 0, 'action')
    line = tracker._line(test, {'count': None, 'minimum': 0, 'status': 'unknown', 'note': ''})
    assert '：—' in line
    assert '/0' not in line


def test_paused_real_runner_shape_renders_unknown_counts(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    from shared_wong_choi.hkjc_registered_forward import _complete_state
    sha = 'a' * 64
    result = _complete_state({'state': 'paused', 'reason': 'arm_lock_timeout'}, 'hk', sha)
    monkeypatch.setattr(tracker, '_registered_child', lambda timeout: ({'hk': {'manifest_sha256': sha, 'N': 400, 'min_days': 30}}, [], {'hk': result}))
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    state = {}
    tracker._registered_tests(state, refresh=True)
    line = tracker.section(state, root=tmp_path, ledger_path=None)
    assert '—/400' in line and '港日 —/30' in line
    assert '0/400' not in line and '港日 0/30' not in line


def test_scheduler_lock_preserves_tracker_state_across_processes(tmp_path):
    # The scheduler, not the tracker, owns the lock around state read/write.
    import subprocess
    script = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import hkjc_daily_schedule as schedule
lock_path, state_path, role = Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]
with lock_path.open('a') as lock:
    if role == 'second':
        assert schedule._acquire_lock(lock, 0) is None
        print('skipped', flush=True)
        sys.stdin.readline()
    assert schedule._acquire_lock(lock, 0) is not None
    state = schedule.load_state(state_path)
    state.setdefault('forward_tracker', {})[role] = 'saved'
    if role == 'first':
        print('locked', flush=True)
        sys.stdin.readline()
    schedule.save_state(state_path, state)
    print('saved', flush=True)
'''
    lock, state = tmp_path / 'state.lock', tmp_path / 'state.json'
    args = [sys.executable, '-c', script, str(Path(tracker.__file__).parent), str(lock), str(state)]
    first = subprocess.Popen(args + ['first'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    second = None
    try:
        assert first.stdout.readline().strip() == 'locked'
        second = subprocess.Popen(args + ['second'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert second.stdout.readline().strip() == 'skipped'
        first.stdin.write('\n'); first.stdin.flush()
        assert first.communicate(timeout=5)[0].strip() == 'saved'
        assert first.returncode == 0
        second.stdin.write('\n'); second.stdin.flush()
        assert second.communicate(timeout=5)[0].strip() == 'saved'
        assert second.returncode == 0
        assert json.loads(state.read_text())['forward_tracker'] == {'first': 'saved', 'second': 'saved'}
    finally:
        for proc in (first, second):
            if proc is not None and proc.poll() is None:
                proc.kill()
                proc.communicate()


def test_tracker_real_process_flock_timeout(monkeypatch, tmp_path):
    import subprocess
    import os
    monkeypatch.setattr(tracker, '_registered_child', _real_registered_child)
    lock = tmp_path / 'lock'
    script = "import fcntl,sys; f=open(sys.argv[1], 'a'); fcntl.flock(f, fcntl.LOCK_EX); print('locked', flush=True); sys.stdin.readline()"
    proc = subprocess.Popen([sys.executable, '-c', script, str(lock)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout.readline().strip() == 'locked'
        monkeypatch.setattr(tracker, '_REGISTERED_CHILD', "import fcntl,sys; f=open(" + repr(str(lock)) + ", 'a'); fcntl.flock(f, fcntl.LOCK_EX)")
        monkeypatch.setattr(tracker, 'REGISTERED_TIMEOUT_SECONDS', .2)
        monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
        state = {tracker.STATE_KEY: {'registered_arms': {'x': {'id':'x','sha':'a','minimum':1,'days_minimum':1,'status':'collecting','count':1,'days':1}}}}
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: True)
        assert state[tracker.STATE_KEY]['registered_arms']['x']['status'] == 'unknown'
        assert 'TimeoutExpired' in state[tracker.STATE_KEY]['registered_arms']['x']['reason']
    finally:
        proc.stdin.write('\n'); proc.stdin.flush(); proc.wait(timeout=5)


def test_foreign_scored_finish_parsing_matches_official_results():
    import hkjc_forward_tracker as t
    assert t._finished_pos("3") and t._finished_pos("3 平頭馬") and t._finished_pos(" 12 ")
    assert not t._finished_pos("0") and not t._finished_pos("WV") and not t._finished_pos(None)


@pytest.mark.parametrize("off_gold,off_capture_upper,expected", [(0.0, 0.0, True), (0.01, -0.01, True), (-0.01, -0.01, False)])
def test_joint_lock2_rollback_uses_paired_on_baseline_and_preregistered_rule(tmp_path, monkeypatch, off_gold, off_capture_upper, expected):
    from dataclasses import replace
    test = replace(_test("joint_lock2_post_live"), decided="")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 156)
    state = {tracker.STATE_KEY: {"activation_dates": {test.key: "2026-12-13"}}}
    calls = []
    def run(cmd, **kwargs):
        calls.append(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        if "run" in cmd:
            out.write_text("".join(json.dumps({"meeting": "m", "race": i}) + "\n" for i in range(156)))
        else:
            out.write_text(json.dumps({"races": 156, "verdict": {"detail": {
                "primary": {"gold": {"delta": off_gold}},
                "ranking": {"top3_capture_at5": {"ci_high": off_capture_upper}}}}}))
        return 0, "ok"
    tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h"), python="py", out_dir=tmp_path, stamp=lambda: "now")
    assert calls[0][calls[0].index("--arm") + 1].endswith("hkjc_arm_joint_lock2_on.py")
    assert calls[1][calls[1].index("--arm") + 1].endswith("hkjc_arm_joint_lock2_revert.py")
    assert calls[0][calls[0].index("--since") + 1] == "2026-12-13"
    assert state[tracker.STATE_KEY]["judged"][test.key]["passed"] is expected


def test_joint_lock2_waits_for_confirmed_live_date(tmp_path, monkeypatch):
    from dataclasses import replace
    test = replace(_test("joint_lock2_post_live"), decided="")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    state = {}
    assert tracker.progress(test, root=tmp_path, ledger={}, state=state)["status"] == "unknown"
    assert tracker.judge_ready(state, root=tmp_path, run_cmd=lambda *a, **k: pytest.fail("ran before activation"),
                               harness=Path("h"), python="py", out_dir=tmp_path, stamp=lambda: "now") == []


def test_joint_lock2_cancelled_trial_is_decided(tmp_path, monkeypatch):
    test = _test("joint_lock2_post_live")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    state = {}
    item = tracker.progress(test, root=tmp_path, ledger={}, state=state)
    assert item["status"] == "decided" and "唔開" in item["note"]
    assert tracker.judge_ready(state, root=tmp_path, run_cmd=lambda *a, **k: pytest.fail("cancelled trial ran"),
                               harness=Path("h"), python="py", out_dir=tmp_path, stamp=lambda: "now") == []

def test_notification_marker_is_persisted_only_after_delivery(tmp_path, capsys):
    import copy
    ledger_path = _ledger(tmp_path / 'l.json', {'race_shape_legacy_unbounded': {'active_races': 81}}, [])
    state, disk = {}, {}
    def persist():
        disk.update(copy.deepcopy(state))
    def fail(_):
        assert 'race_shape_legacy_unbounded' not in state[tracker.STATE_KEY]['notified']
        return False
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=fail, persist=persist)
    assert '失敗' in capsys.readouterr().out
    tracker.remind(state, root=tmp_path, ledger_path=ledger_path, notify=lambda _: True, persist=persist)
    assert disk[tracker.STATE_KEY]['notified']['race_shape_legacy_unbounded'] == 'ready'

def test_joint_lock2_activation_marker_imported_once(tmp_path, monkeypatch):
    monkeypatch.setattr(tracker, '__file__', str(tmp_path / 'hkjc_forward_tracker.py'))
    marker = tmp_path / 'state' / 'joint_lock2_activation.json'
    marker.parent.mkdir()
    marker.write_text(json.dumps({'joint_lock2_post_live': '2026-12-13'}))
    test, state = _test('joint_lock2_post_live'), {}
    assert tracker._activation_date(test, state) == '2026-12-13'
    marker.write_text(json.dumps({'joint_lock2_post_live': '2026-12-20'}))
    assert tracker._activation_date(test, state) == '2026-12-13'
    assert state['activation_dates'][test.key] == '2026-12-13'


def test_foreign_standard_count_snapshot_and_three_arm_verdict(tmp_path, monkeypatch):
    meeting = tmp_path / '2026-12-15_ShaTin'
    meeting.mkdir()
    results = [{'horse_no': str(i), 'pos': str(i)} for i in range(1, 6)]
    results.append({'horse_no': '6', 'pos': 'WV'})
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': results}}))
    snapshot = meeting / 'snapshot'
    snapshot.mkdir()
    horses = {}
    for i in range(1, 7):
        auto = {'ability_score_raw': 100 - i}
        if i in (1, 2, 6):
            auto['foreign_live'] = {'hk_standard': True, 'shadow_old': {'raw': 100-i},
                                    'shadow_neutral': {'raw': 100-i}}
        horses[str(i)] = {'python_auto': auto}
    file = snapshot / 'Race_1_Logic.json'
    arms = {arm: {str(i): 100-i for i in range(1, 7)} for arm in ('new', 'old', 'neutral')}
    def write():
        for n in horses:
            horses[n]['python_auto']['ability_score_raw'] = arms['new'][n]
        file.write_text(json.dumps({'horses': horses, 'foreign_scored': {'arm_scores': arms}}))
    write()
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'hkjc_wong_choi_auto' / 'scripts'))
    import hkjc_shadow_monitor
    monkeypatch.setattr(hkjc_shadow_monitor, '_prerace_snapshot', lambda _: (snapshot, {}))
    test = _test('foreign_hk_standard')
    assert tracker.progress(test, root=tmp_path, ledger={}, state={})['count'] == 2
    result = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert result['verdict'] == '保留試上線'
    assert result['metrics']['new']['gold'] == 1
    arms['old']['1'] = 98
    arms['old']['2'] = 99
    write()
    result = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert result['verdict'] == '保留試上線'
    arms['new']['1'] = 98
    arms['new']['2'] = 99
    arms['old']['1'] = 99
    arms['old']['2'] = 98
    write()
    # Multiple meetings on a single Hong Kong date still count as one cluster.
    other = tmp_path / '2026-12-15_HappyValley'
    other.mkdir()
    (other / '全日賽果.json').write_text(json.dumps({'1': {'results': results}}))
    assert tracker._foreign_standard_evaluate(tmp_path, test.since)['verdict'] == '保留試上線'
    other.rename(tmp_path / '2026-12-16_HappyValley')
    result = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert result['verdict'] == '建議撤回（等 Kelvin 決定）'
    assert result['delta_ci']['spearman'][1] < 0
    assert result == tracker._foreign_standard_evaluate(tmp_path, test.since)
    # Same foreign ordering, but the new scores drop the top finishers out of the field's picks.
    arms['new']['1'] = 90
    arms['new']['2'] = 89
    write()
    result = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert result['metrics']['new']['spearman'] == result['metrics']['old']['spearman']
    assert result['metrics']['new']['gold'] < result['metrics']['old']['gold']
    assert result['verdict'] == '建議撤回（等 Kelvin 決定）'
    # One race day with a loss and one with a tie: upper bound exactly zero.
    other_result = tmp_path / '2026-12-16_HappyValley' / '全日賽果.json'
    tie_positions = ('1', '4', '2', '3', '5', 'WV')
    tie_results = [dict(row, pos=pos) for row, pos in zip(results, tie_positions)]
    other_result.write_text(json.dumps({'1': {'results': tie_results}}))
    # Nine losses on one date and one tie on the next. Resampling races
    # independently would give a strictly negative upper bound.
    first_day = meeting / '全日賽果.json'
    first_day.write_text(json.dumps({str(i): {'results': results} for i in range(1, 10)}))
    for i in range(2, 10):
        (snapshot / f'Race_{i}_Logic.json').write_bytes(file.read_bytes())
    uncertain = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert uncertain['metrics']['new']['gold'] < uncertain['metrics']['old']['gold']
    assert uncertain['delta_ci']['gold'] == [-1.0, 0.0]
    assert uncertain['verdict'] == '保留試上線'
    other_result.unlink()
    first_day.write_text(json.dumps({'1': {'results': results}}))
    # A non-finisher remains in the ranked field; an actual withdrawal does not.
    for arm in arms.values():
        arm.update({'1': 99, '2': 98, '3': 97, '4': 99.5, '6': 100})
    write()
    result_path = meeting / '全日賽果.json'
    result = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert result['metrics']['new']['gold'] == 1  # horse 6 withdrew
    results[-1]['pos'] = 'PU'
    result_path.write_text(json.dumps({'1': {'results': results}}))
    result = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert result['metrics']['new']['gold'] == 0
    assert result['metrics']['new']['good'] == 0
    # Even an omitted result cannot silently remove a snapshot runner.
    result_path.write_text(json.dumps({'1': {'results': results[:-1]}}))
    assert tracker._foreign_standard_evaluate(tmp_path, test.since)['metrics']['new']['gold'] == 0
    del arms['neutral']['2']
    write()
    assert tracker._foreign_standard_count(tmp_path, test.since) == 0
    assert 'error' in tracker._foreign_standard_evaluate(tmp_path, test.since)


def test_foreign_standard_reads_paper_snapshot(tmp_path, monkeypatch):
    """D20：旗喺 foreign_scored.horses；正式分係中性，唔可以當「live score changed」。"""
    meeting = tmp_path / '2026-12-30_ShaTin'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text(json.dumps({'1': {'results': [
        {'horse_no': str(i), 'pos': str(i)} for i in range(1, 6)]}}))
    arms = {arm: {str(i): 100 - i for i in range(1, 6)} for arm in ('new', 'old', 'neutral')}
    logic = {'horses': {str(i): {'python_auto': {'ability_score_raw': 50 + i}} for i in range(1, 6)},
             'foreign_scored': {'paper_only': True, 'arm_scores': arms,
                                'horses': {'1': {'hk_standard': True}, '2': {'hk_standard': True}, '3': {}}}}
    file = meeting / 'Race_1_Logic.json'
    file.write_text(json.dumps(logic))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / 'hkjc_wong_choi_auto' / 'scripts'))
    import hkjc_shadow_monitor
    monkeypatch.setattr(hkjc_shadow_monitor, '_prerace_snapshot', lambda _: (meeting, {}))
    test = _test('foreign_hk_standard')
    assert tracker._foreign_standard_count(tmp_path, test.since) == 2
    result = tracker._foreign_standard_evaluate(tmp_path, test.since)
    assert 'error' not in result and result['metrics']['new']['gold'] == 1
    del logic['foreign_scored']['paper_only']
    file.write_text(json.dumps(logic))
    assert 'live score changed' in tracker._foreign_standard_evaluate(tmp_path, test.since)['error']


def test_foreign_error_retries_and_legacy_error_is_unfrozen(tmp_path, monkeypatch):
    test = _test('foreign_hk_standard')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_foreign_standard_count', lambda *_: 60)
    results = [
        {'count': 60, 'error': '證據不足'},
        {'count': 60, 'metrics': {}, 'delta_ci': {'gold': None}, 'races': 10, 'days': 1, 'verdict': '保留試上線'},
    ]
    monkeypatch.setattr(tracker, '_foreign_standard_evaluate', lambda *_: results.pop(0))
    state = {tracker.STATE_KEY: {'judged': {test.key: {'error': '舊錯誤'}}}}
    messages = []
    notify = lambda message: messages.append(message) or True
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=notify)
    assert test.key not in state[tracker.STATE_KEY]['judged']
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=notify)
    assert state[tracker.STATE_KEY]['judged'][test.key]['verdict'] == '保留試上線'
    assert len(messages) == 1


def test_foreign_standard_freezes_and_notifies_once(tmp_path, monkeypatch):
    test = _test('foreign_hk_standard')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_foreign_standard_count', lambda *_: 60)
    calls = []
    def evaluate(*_):
        calls.append(1)
        return {'count': 60, 'delta_ci': {'gold': [0., 0.]}, 'races': 10, 'days': 2, 'metrics': {'new': {}, 'old': {}, 'neutral': {}},
                'verdict': '保留試上線'}
    monkeypatch.setattr(tracker, '_foreign_standard_evaluate', evaluate)
    state = {}
    kwargs = dict(root=tmp_path, run_cmd=None, harness=tmp_path, python='python3',
                  out_dir=tmp_path, stamp=lambda: 'now')
    tracker.judge_ready(state, **kwargs)
    tracker.judge_ready(state, **kwargs)
    assert len(calls) == 1
    messages = []
    notify = lambda message: messages.append(message) or True
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=notify)
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=notify)
    assert not messages
    assert '保留試上線' in state[tracker.STATE_KEY]['judged'][test.key]['line']


def test_foreign_field_scores_and_nonfinishers(tmp_path, monkeypatch):
    horses = {str(i): {'python_auto': {'ability_score_raw': 100-i}} for i in range(1, 7)}
    positions = {'1': 1, '2': 2, '3': 3, '4': 4, '5': 5}
    arms = {a: {str(i): 100-i for i in range(1, 7)} for a in ('new', 'old', 'neutral')}
    # Two outsiders displace a top-three finisher: the sixth horse did start,
    # but did not finish. Excluding it would incorrectly turn Gold from 0 to 1.
    for arm in arms.values():
        arm['6'] = 100
        arm['4'] = 99.5
    horses['6']['python_auto']['ability_score_raw'] = 100
    horses['4']['python_auto']['ability_score_raw'] = 99.5
    monkeypatch.setattr(tracker, '_foreign_standard_races', lambda *_: iter([
        ('m', '1', horses, positions, {'1', '2'}, set(horses), arms)]))
    result = tracker._foreign_standard_evaluate(tmp_path, '')
    assert result['metrics']['new']['gold'] == 0
    assert result['metrics']['new']['good'] == 0
    for arm in arms.values():
        arm['6'] = 90
    horses['6']['python_auto']['ability_score_raw'] = 90
    result = tracker._foreign_standard_evaluate(tmp_path, '')
    assert result['metrics']['new']['gold'] == 1
    # Old-arm centering lifts a local runner, changing positional Good.
    arms['new']['4'] = arms['neutral']['4'] = 96
    horses['4']['python_auto']['ability_score_raw'] = 96
    result = tracker._foreign_standard_evaluate(tmp_path, '')
    assert result['metrics']['new']['good'] == 1
    assert result['metrics']['old']['good'] == 0
    for h in horses.values():      # 新模型混合喺存分之後先加，扣返就對得上
        h['python_auto'].update(ability_score_raw=h['python_auto']['ability_score_raw'] + 1.5, model_blend_delta=1.5)
    assert 'error' not in tracker._foreign_standard_evaluate(tmp_path, '')
    horses['6']['python_auto']['ability_score_raw'] = 99
    assert 'live score changed' in tracker._foreign_standard_evaluate(tmp_path, '')['error']


def test_foreign_postrace_freezes_at_60_before_weekly(tmp_path, monkeypatch):
    test = _test('foreign_hk_standard')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    count = [60]
    monkeypatch.setattr(tracker, '_foreign_standard_count', lambda *_: count[0])
    monkeypatch.setattr(tracker, '_foreign_standard_evaluate', lambda *_: {
        'count': count[0], 'delta_ci': {'gold': [0., 0.]}, 'races': 10, 'days': 2, 'metrics': {'new': {}, 'old': {}, 'neutral': {}}, 'verdict': '保留試上線'})
    state, messages = {}, []
    notify = lambda message: messages.append(message) or True
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=notify)
    count[0] = 64
    tracker.judge_ready(state, root=tmp_path, run_cmd=None, harness=tmp_path,
                        python='python3', out_dir=tmp_path, stamp=lambda: 'weekly')
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=notify)
    assert state[tracker.STATE_KEY]['judged'][test.key]['count'] == 60
    assert not messages
    assert '60 匹次' in state[tracker.STATE_KEY]['judged'][test.key]['line']


def test_foreign_legacy_ready_marker_and_board_unit(tmp_path, monkeypatch):
    from types import SimpleNamespace
    test = _test('foreign_hk_standard')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_foreign_standard_count', lambda *_: 60)
    monkeypatch.setattr(tracker, '_foreign_standard_evaluate', lambda *_: {
        'count': 60, 'metrics': {}, 'delta_ci': {'gold': None}, 'races': 10, 'days': 1, 'verdict': '保留試上線'})
    published = []
    board = SimpleNamespace(row=lambda *args, **kw: kw,
                            publish=lambda domain, rows: published.extend(rows))
    monkeypatch.setattr(tracker, '_forward_board', lambda: board)
    state = {tracker.STATE_KEY: {'notified': {test.key: 'ready'}}}
    tracker.remind(state, root=tmp_path, ledger_path=None,
                   notify=lambda _: pytest.fail('legacy notification repeated'))
    assert state[tracker.STATE_KEY]['judged'][test.key]['count'] == 60
    assert published[0]['unit'] == '匹次'


def test_benter_judges_and_notifies_once(tmp_path, monkeypatch):
    import hkjc_benter_forward as forward
    t = _test('benter_stage2_v2')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (t,))
    monkeypatch.setattr(forward, 'evaluate', lambda *args: {'count': 60, 'rejected_evidence': [],
                        'mean': .1, 'lower_95': .01, 'verdict': 'PASS'})
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    class Board:
        def row(self, *args, **kw): return kw
        def publish(self, *args): pass
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    messages = []
    state = {}
    for _ in range(2):
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda x: messages.append(x) or True)
    assert len(messages) == 1 and 'PASS' in messages[0]
    assert state[tracker.STATE_KEY]['judged'][t.key]['verdict'] == 'PASS'


def _place_record(**extra):
    """完整、可以重算嘅 Benter 入位判決（共用凍結核心要求）。"""
    days = [f'd{i:02d}' for i in range(60)]
    return {'count': 60, 'evidence': {d: [str(i)] for i, d in enumerate(days)}, 'days': days, 'mean': .1,
            'lower_95': .01, 'bootstrap': 2000, 'seed': 20261216, 'verdict': 'PASS', **extra}


def test_benter_place_hollow_or_legacy_judgement_is_flagged_not_pass_or_rejudged(tmp_path, monkeypatch):
    """覆核低第 10 項：60 個日期但全部摘要空 list；舊格式缺欄。唔當 PASS、唔撤回、唔重判、唔改 state。"""
    import hkjc_benter_place_forward as forward
    t = _test('benter_place')
    monkeypatch.setattr(forward, 'evaluate', lambda *a: pytest.fail('殘缺判決唔准重判'))
    for old in (_place_record(line='舊', decided_at='x', evidence={d: [] for d in _place_record()['days']}),
                {'verdict': 'PASS', 'line': '舊判決', 'evidence': {'day': ['x']}}):
        state, sent = {'judged': {t.key: dict(old)}}, []
        tracker._judge_benter_place(t, state, tmp_path, lambda: 'now', lambda m: sent.append(m) or True, None)
        item = tracker.progress(t, root=tmp_path, ledger=None, state={tracker.STATE_KEY: state})
        assert state['judged'][t.key] == old and not state.get('benter_place_revoked')
        assert item['status'] == 'error' and not item.get('verdict') and len(sent) == 1


def test_benter_place_revokes_missing_evidence_and_alerts(tmp_path, monkeypatch):
    import hkjc_benter_place_forward as forward
    t = _test('benter_place')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (t,))
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    class Board:
        def row(self, *args, **kwargs): return kwargs
        def publish(self, *args): pass
    monkeypatch.setattr(tracker, '_forward_board', lambda: Board())
    value = {**_place_record(), 'rejected_evidence': []}
    evidence = value['evidence']
    monkeypatch.setattr(forward, 'evaluate', lambda *a: dict(value))
    state, messages = {}, []
    def run():
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda text: messages.append(text) or True)
    run()
    assert state[tracker.STATE_KEY]['judged'][t.key]['verdict'] == 'PASS'
    value['evidence'] = dict(list(evidence.items())[1:])
    run()
    run()
    assert t.key not in state[tracker.STATE_KEY]['judged']
    assert len(messages) == 2 and 'evidence_missing' in messages[-1]


@pytest.mark.parametrize('broken', ['evidence', 'evaluate'])
@pytest.mark.parametrize('failure', ['false', 'raise'])
def test_benter_place_alert_is_resent_until_delivered(tmp_path, monkeypatch, broken, failure):
    import hkjc_benter_place_forward as forward
    t = _test('benter_place')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (t,))
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    monkeypatch.setattr(tracker, '_registered_child', lambda timeout: ({}, [], {}))
    monkeypatch.setattr(tracker, '_forward_board', lambda: (_ for _ in ()).throw(RuntimeError('no board')))
    def evaluate(*args):
        if broken == 'evaluate':
            raise ValueError('broken')
        return {'count': 0, 'evidence': {}, 'rejected_evidence': []}
    monkeypatch.setattr(forward, 'evaluate', evaluate)
    old = _place_record(line='舊判決', decided_at='x')
    state = {tracker.STATE_KEY: {'judged': {t.key: old}}}
    tries, delivered, saved = [], [], []
    def notify(text):
        tries.append(text)
        if len(tries) == 1:
            if failure == 'raise':
                raise OSError('offline')
            return False
        delivered.append(text)
        return True
    def run():
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=notify,
                       persist=lambda: saved.append(json.loads(json.dumps(state))))
    run()
    inner = state[tracker.STATE_KEY]
    # 發唔出：唔當已通知、會再試；判決就算通知失敗都已經撤回兼存好
    assert not delivered and t.key not in inner.get('benter_place_alerts', {})
    assert t.key in tracker.refresh_errors(state)
    assert t.key in saved[0][tracker.STATE_KEY]['benter_place_revoked']
    if broken == 'evidence':
        assert inner['benter_progress'][t.key]['error'] == 'evidence_missing'
    run()
    run()
    assert len(delivered) == 1 and '判決已撤回' in delivered[0]
    assert (t.key in tracker.refresh_errors(state)) is (broken == 'evaluate')


def test_benter_place_save_failure_after_delivery_is_not_an_evaluation_error(tmp_path, monkeypatch):
    import hkjc_benter_place_forward as forward
    t = _test('benter_place')
    monkeypatch.setattr(forward, 'evaluate', lambda *a: {'count': 0, 'evidence': {}, 'rejected_evidence': []})
    state = {'judged': {t.key: _place_record(line='舊判決', decided_at='x')}}
    sent = []
    def persist():
        if sent:
            raise OSError('disk')
    tracker._judge_benter_place(t, state, tmp_path, lambda: 'now', lambda m: sent.append(m) or True, persist)
    assert len(sent) == 1 and 'evidence_missing' in sent[0]
    assert state['benter_progress'][t.key]['error'] == 'evidence_missing'
    assert state['benter_place_alerts'][t.key] == 'evidence_missing'


def test_benter_v2_old_judgement_does_not_block_freeze(tmp_path, monkeypatch):
    import hkjc_benter_forward as forward
    t = _test('benter_stage2_v2')
    tracker_state = {'judged': {'benter_stage2': {'verdict': 'OLD'}}}
    counts = iter([59, 60, 61])
    def evaluate(*args):
        count = next(counts)
        result = {'count': count, 'rejected_evidence': []}
        if count >= 60:
            result.update(mean=.1, lower_95=.01, verdict='PASS')
        return result
    monkeypatch.setattr(forward, 'evaluate', evaluate)
    tracker._judge_benter(t, tracker_state, tmp_path, lambda: 'today')
    assert tracker_state['benter_progress'][t.key]['count'] == 59
    tracker._judge_benter(t, tracker_state, tmp_path, lambda: 'tomorrow')
    tracker._judge_benter(t, tracker_state, tmp_path, lambda: 'later')
    assert tracker_state['judged']['benter_stage2']['verdict'] == 'OLD'
    assert tracker_state['judged'][t.key]['count'] == 60
    assert next(counts) == 61


def test_weekly_closure_pending_and_tie_warning(tmp_path, monkeypatch):
    tests = (_test("l400_standardised"), _test("rating_gap_post_live"), _test("gear_removed"))
    monkeypatch.setattr(tracker, "FORWARD_TESTS", tests)
    state = {tracker.STATE_KEY: {"judged": {
        tests[0].key: {"count": 60, "line": "三項打和 ⚠️ 兩臂排名完全一樣，可能 arm 冇生效", "verdict": "tie"},
        tests[1].key: {"count": 60, "line": "建議退回（等你決定）"}}}}
    first = tracker.section(state, root=tmp_path, ledger_path=None)
    assert "三項打和" in first and "等你拍板" in first and "要查" in first
    tracker.mark_weekly_reported(state, root=tmp_path, ledger_path=None)
    second = tracker.section(state, root=tmp_path, ledger_path=None)
    assert "已結案 2 個（dashboard 有齊）" in second
    assert "建議退回" in second and "要查" in second


def test_shadow_final_frozen_and_missing_profile_error(tmp_path, monkeypatch):
    test = _test("race_shape_legacy_unbounded")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    path = _ledger(tmp_path / "ledger.json", {test.profile: {"active_races": 81, "races": 90,
                   "rollback_gate": {"status": "retain_experimental_live"}}}, [])
    monkeypatch.setattr(tracker, "_forward_board", lambda: (_ for _ in ()).throw(RuntimeError("isolated")))
    state = {}
    tracker.remind(state, root=tmp_path, ledger_path=path, notify=lambda _: True)
    assert state[tracker.STATE_KEY]["judged"][test.key]["verdict"] == "retain_experimental_live"
    state[tracker.STATE_KEY]["judged"][test.key]["line"] = "rollback gate：retain_experimental_live"
    _ledger(path, {}, [])
    item = tracker.progress(test, root=tmp_path, ledger={}, state=state)
    assert item["status"] == "decided" and item["note"] == "維持試上線（gate 判定）"
    text = tracker.section({}, root=tmp_path, ledger_path=path)
    assert "⚠️" in text and "資料錯誤" in text and str(path) in text


def test_unverified_count_and_evaluation_threshold(tmp_path, monkeypatch):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    for i in range(6):
        _meeting(tmp_path, f"2026-11-{12+i:02d}_ShaTin", 11)
    item = tracker.progress(test, root=tmp_path, ledger={}, state={})
    assert item["status"] == "stalled" and "夠場數（粗數 66）但未評估" in item["note"]
    messages = []
    tracker.remind({}, root=tmp_path, ledger_path=None, notify=lambda msg: messages.append(msg) or True)
    assert not messages
    assert "夠場數（粗數 66）但未評估" in tracker.section({}, root=tmp_path, ledger_path=None)
    run, calls = _fake_run((0, 0, 0))
    tracker.judge_ready({}, root=tmp_path, run_cmd=run, harness=Path("h"), python="py", out_dir=tmp_path / "out", stamp=lambda: "now")
    assert len(calls) == 3


def test_kelvin_decisions_are_recorded():
    for key in ("draw_style_post_live", "surface_move_post_live", "jockey_up_shadow", "official_injury"):
        assert "2026-12-17 Kelvin" in _test(key).decided
    assert "唔轉 issue" in _test("official_injury").decided


def test_weekly_report_does_not_hide_a_newer_decision(tmp_path, monkeypatch):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    sent = {tracker.STATE_KEY: {"judged": {test.key: {"line": "舊結果", "count": 60}}}}
    latest = {tracker.STATE_KEY: {"judged": {test.key: {"line": "新結果", "count": 61}}}}
    tracker.mark_weekly_reported(latest, root=tmp_path, ledger_path=None, reported_state=sent)
    assert test.key not in latest[tracker.STATE_KEY]["weekly_reported"]


def test_kelvin_decision_after_reported_verdict_changes_version():
    test = next(t for t in tracker.FORWARD_TESTS if t.key == "energy_off")
    state = {tracker.STATE_KEY: {"judged": {"energy_off": {"count": 99, "line": "打和", "decided_at": "x"}}}}
    item = {"count": None, "note": test.decided}
    from dataclasses import replace
    assert tracker._verdict_version(test, item, state) != tracker._verdict_version(replace(test, decided=""), item, state)


def test_weekly_new_verdict_is_shown_after_old_report(tmp_path, monkeypatch):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    state = {tracker.STATE_KEY: {"judged": {test.key: {"line": "舊結果", "count": 60}}}}
    tracker.mark_weekly_reported(state, root=tmp_path, ledger_path=None)
    assert "舊結果" not in tracker.section(state, root=tmp_path, ledger_path=None)
    state[tracker.STATE_KEY]["judged"][test.key]["line"] = "新結果"
    assert "新結果" in tracker.section(state, root=tmp_path, ledger_path=None)


def test_group_rough_count_uses_group_races(tmp_path):
    test = _open_group_test()
    for i in range(4):
        _meeting(tmp_path, f"2026-12-{i+1:02d}_ShaTin", 10, group={1})
    item = tracker.progress(test, root=tmp_path, ledger={}, state={})
    assert item["rough_count"] == 4
    assert item["status"] == "collecting" and "夠場數" not in item["note"]


def test_unknown_rollback_status_is_not_a_final_judgment(tmp_path):
    test = _test("race_shape_legacy_unbounded")
    item = tracker.progress(test, root=tmp_path, state={}, ledger={test.profile: {
        "active_races": 90, "rollback_gate": {"status": "error"}}})
    assert item["status"] != "decided"


@pytest.mark.parametrize("field,value", [("decided_at", "later"), ("count", 61), ("evidence", {"day": "new-sha"})])
def test_weekly_verdict_identity_changes_even_with_same_text(tmp_path, monkeypatch, field, value):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    frozen = {"line": "相同判決", "count": 60, "decided_at": "today", "evidence": {"day": "old-sha"}}
    state = {tracker.STATE_KEY: {"judged": {test.key: frozen}}}
    shown = {}
    assert "相同判決" in tracker.section(state, root=tmp_path, ledger_path=None, shown_versions=shown)
    frozen[field] = value
    tracker.mark_weekly_reported(state, root=tmp_path, ledger_path=None, shown_versions=shown)
    assert test.key not in state[tracker.STATE_KEY]["weekly_reported"]
    assert "相同判決" in tracker.section(state, root=tmp_path, ledger_path=None)


@pytest.mark.parametrize("field,value", [("decided_at", "later"), ("count", 61), ("evidence", {"day": "new-sha"})])
def test_reported_verdict_reappears_when_identity_changes(tmp_path, monkeypatch, field, value):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    frozen = {"line": "相同判決", "count": 60, "decided_at": "today", "evidence": {"day": "old-sha"}}
    state = {tracker.STATE_KEY: {"judged": {test.key: frozen}}}
    tracker.mark_weekly_reported(state, root=tmp_path, ledger_path=None)
    assert "相同判決" not in tracker.section(state, root=tmp_path, ledger_path=None)
    frozen[field] = value
    assert "相同判決" in tracker.section(state, root=tmp_path, ledger_path=None)


@pytest.mark.parametrize("values,expected", [
    ([(0, 0, 0)] * 3, "未分到"),
    ([(.01, -.01, .02)] * 3, "未分到"),
    ([(0, -.01, .01), (.01, .001, .02), (0, -.01, .01)], "建議上線"),
    ([(-.02, -.03, -.01), (0, 0, 0), (0, 0, 0)], "候選較差"),
])
def test_small_sample_verdict(values, expected):
    metric = lambda v: dict(zip(("delta", "ci_low", "ci_high"), v))
    report = {"verdict": {"detail": {"primary": {"gold": metric(values[0]),
              "good_positional": metric(values[1])}, "ranking": {"ndcg_at5": metric(values[2])}}}}
    passed, verdict, text = tracker._small_sample_verdict(_test("l400_standardised"), report)
    assert expected in verdict and passed == (expected == "建議上線")
    assert text.count("CI [") == 3


@pytest.mark.parametrize("invalid", [None, float("nan"), float("inf"), True])
def test_invalid_ci_does_not_freeze(tmp_path, monkeypatch, invalid):
    t = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (t,))
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 61)
    run, _ = _fake_run((.01, .01, .01), [(invalid, .02), (0, .02), (0, .02)])
    state = {}
    lines = tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h"), python="py",
                                out_dir=tmp_path / "out", stamp=lambda: "now")
    assert "失敗" in lines[0] and t.key not in state[tracker.STATE_KEY]["judged"]
    assert t.key in state[tracker.STATE_KEY]["comparison_issues"]
    assert not (tmp_path / "out" / t.experiment / t.key / ".complete").exists()


def test_history_appears_in_new_verdict(tmp_path, monkeypatch):
    t = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (t,))
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 61)
    run, _ = _fake_run((0, 0, 0))
    line = tracker.judge_ready({}, root=tmp_path, run_cmd=run, harness=Path("h"), python="py",
                               out_dir=tmp_path / "out", stamp=lambda: "now")[0]
    assert t.history in line and "配對 61 場" in line and line.count("CI [") == 3


def test_missing_ci_does_not_freeze(tmp_path, monkeypatch):
    t = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (t,))
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 61)
    run, _ = _fake_run((0, 0, 0))
    def missing(cmd, **kwargs):
        result = run(cmd, **kwargs)
        if "compare" in cmd:
            path = Path(cmd[cmd.index("--out") + 1])
            data = json.loads(path.read_text())
            del data["verdict"]["detail"]["primary"]["gold"]["ci_low"]
            path.write_text(json.dumps(data))
        return result
    state = {}
    lines = tracker.judge_ready(state, root=tmp_path, run_cmd=missing, harness=Path("h"), python="py",
                                out_dir=tmp_path / "out", stamp=lambda: "now")
    assert "失敗" in lines[0] and t.key not in state[tracker.STATE_KEY]["judged"]
    assert not (tmp_path / "out" / t.experiment / t.key / ".complete").exists()


def test_board_displays_pending_history_without_changing_frozen(tmp_path, monkeypatch):
    from dataclasses import replace
    t = _test("l400_standardised")
    empty = replace(t, key="empty_history", history="")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (t, empty))
    monkeypatch.setattr(tracker, "_registered_tests", lambda *a, **kw: ())
    rows = []
    class Board:
        @staticmethod
        def row(key, label, experiment, **kw): return {"key": key, **kw}
        @staticmethod
        def publish(domain, data): rows[:] = data
    monkeypatch.setattr(tracker, "_forward_board", lambda: Board)
    tracker.remind({}, root=tmp_path, ledger_path=None, notify=lambda _: True)
    assert t.history in rows[0]["note"] and "歷史回放：未登記" in rows[1]["note"]
    frozen = {"line": "原有凍結判決", "count": 60}
    state = {tracker.STATE_KEY: {"judged": {t.key: frozen.copy()}}}
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda _: True)
    assert rows[0]["note"] == "原有凍結判決"
    assert state[tracker.STATE_KEY]["judged"][t.key] == frozen


@pytest.mark.parametrize("changed", [0, None, 62, True])
def test_ranking_change_count_is_required_and_zero_stays_in_weekly(tmp_path, monkeypatch, changed):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 61)
    fake, _ = _fake_run((0, 0, 0))

    def run(cmd, **kwargs):
        result = fake(cmd, **kwargs)
        if "compare" in cmd:
            out = Path(cmd[cmd.index("--out") + 1])
            report = json.loads(out.read_text())
            report["races_with_ranking_change"] = changed
            out.write_text(json.dumps(report))
        return result

    state = {}
    tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                        out_dir=tmp_path / "fc", stamp=lambda: "now")
    judged = state[tracker.STATE_KEY].get("judged") or {}
    if changed != 0 or changed is True:
        assert test.key not in judged and not list((tmp_path / "fc").rglob(".complete"))
        return
    assert judged[test.key]["ranking_changed"] == 0 and "未分到" in judged[test.key]["line"]
    tracker.mark_weekly_reported(state, root=tmp_path, ledger_path=None)
    assert "要查" in tracker.section(state, root=tmp_path, ledger_path=None)


def test_zero_ranking_change_with_metric_change_is_rejected(tmp_path, monkeypatch):
    test = _test("l400_standardised")
    monkeypatch.setattr(tracker, "FORWARD_TESTS", (test,))
    monkeypatch.setattr(tracker, "_harness_count", lambda *_: 61)
    fake, _ = _fake_run((0, .01, .002), [(0, 0), (.005, .015), (.001, .003)])

    def run(cmd, **kwargs):
        result = fake(cmd, **kwargs)
        if "compare" in cmd:
            out = Path(cmd[cmd.index("--out") + 1])
            out.write_text(out.read_text().replace('"races_with_ranking_change": 1', '"races_with_ranking_change": 0'))
        return result

    state = {}
    lines = tracker.judge_ready(state, root=tmp_path, run_cmd=run, harness=Path("h.py"), python="py",
                                out_dir=tmp_path / "fc", stamp=lambda: "now")
    assert "自相矛盾" in lines[0] and not state[tracker.STATE_KEY].get("judged")
    assert not list((tmp_path / "fc").rglob(".complete"))


def test_reopened_components_have_new_ci_monitors():
    import importlib.util
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[5]
    sys.path.insert(0, str(root / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
    from hkjc_racing_engine import draw_style, surface_move
    tests = {t.key: t for t in tracker.FORWARD_TESTS}
    for key, module, since in (("draw_style_reopen_v2", draw_style, "2026-12-23"), ("surface_move_reopen_v2", surface_move, "2026-12-25")):
        t = tests[key]
        assert t.minimum == 300 and t.since == since and t.history
        assert t.kind == "harness_ab" and t.direction == "OFF − ON"
        spec = importlib.util.spec_from_file_location("test_revert_arm", root / t.arm)
        arm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(arm)
        original = module.ENABLED
        try:
            module.ENABLED = True
            arm.apply()
            assert module.ENABLED is False
        finally:
            module.ENABLED = original


def test_trial_score_post_live_and_replaced_shadow(tmp_path, monkeypatch):
    old = _test('trial_time_shadow')
    new = _test('trial_score_post_live')
    assert old.decided and tracker.progress(old, root=tmp_path, ledger={}, state={})['status'] == 'decided'
    assert (new.kind, new.minimum, new.since, new.direction) == ('sealed_delta', 200, '2026-12-24', 'OFF − ON')
    assert not new.arm
    assert new.extra['delta_key'] == 'trial_score_delta' and new.extra['info_key'] == 'trial_score'
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (old,))
    def unexpected(*args, **kwargs):
        raise AssertionError('decided shadow must never run')
    assert tracker.judge_ready({}, root=tmp_path, run_cmd=unexpected, harness=tmp_path, python='python', out_dir=tmp_path, stamp=lambda: 'now') == []


def test_every_engine_shadow_is_settled_and_registered():
    """影子冇登記 = 賽後靜靜跳過、永遠冇人判（2026-12-24 發現兩個漏咗兩個月）。"""
    import ast
    scripts = Path(__file__).resolve().parents[2] / "hkjc_wong_choi_auto" / "scripts"

    def constant(path, name):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and node.targets[0].id == name:
                return ast.literal_eval(node.value)
        raise AssertionError(name)

    shadows = set(constant(scripts / "hkjc_racing_engine" / "_shadows.py", "SHADOW_PROFILES"))
    settled = set(constant(scripts / "hkjc_shadow_monitor.py", "PROFILE_MINIMUMS"))
    text = (scripts.parents[1] / "hkjc_daily_auto" / "hkjc_forward_tracker.py").read_text(encoding="utf-8")
    assert shadows <= settled
    assert not [name for name in shadows if f'profile="{name}"' not in text]


def test_benter_place_undelivered_alerts_are_each_confirmed():
    """未送達就自己恢復、或者中途換咗錯誤：每個原因都要逐個送達，送完唔再重發（I179）。"""
    state, sent = {}, []
    ok = lambda m: sent.append(m) or True
    tracker._alert_once(state, 'k', 'evaluation_error', '甲', lambda m: False, None)
    tracker._alert_once(state, 'k', 'evidence_missing', '乙', lambda m: False, None)
    assert not state['benter_place_alerts']
    tracker._alert_once(state, 'k', 'evidence_missing', '乙', lambda m: m == '甲' and ok(m), None)
    assert sent == ['甲'] and state['benter_place_alerts'] == {'k': 'evaluation_error'}   # 乙未送達，唔准當已送達
    tracker._alert_once(state, 'k', None, '', ok, None)
    tracker._alert_once(state, 'k', None, '', ok, None)
    assert sent == ['甲', '乙'] and not state['benter_place_pending'] and not state['benter_place_alerts']


def test_benter_place_save_failure_before_delivery_still_alerts():
    state, sent = {}, []
    def persist():
        raise OSError('disk full')
    tracker._alert_once(state, 'k', 'evidence_missing', '乙', lambda m: sent.append(m) or True, persist)
    tracker._alert_once(state, 'k', 'evidence_missing', '乙', lambda m: sent.append(m) or True, persist)
    assert sent == ['乙'] and state['benter_place_alerts'] == {'k': 'evidence_missing'}


def test_undelivered_first_failure_does_not_hide_later_revocation():
    state, sent = {}, []
    tracker._alert_once(state, 'k', 'evidence_missing', '未有判決', lambda m: False, None)
    tracker._alert_once(state, 'k', None, '', lambda m: False, None)          # 恢復，但舊通知仍未送達
    state['benter_place_revoked'] = {'k': 'evidence_missing'}
    for _ in range(2):
        tracker._alert_once(state, 'k', 'evidence_missing', '已撤回', lambda m: sent.append(m) or True, None)
    assert sent == ['未有判決', '已撤回']


def test_pending_alert_always_refreshes_and_retired_test_queue_is_flushed(tmp_path, monkeypatch):
    """未送達就要再試；測試移除咗嘅舊隊列都要補發，送完唔再令重算停唔到（I179）。"""
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    monkeypatch.setattr(tracker, '_registered_child', lambda timeout: ({}, [], {}))
    monkeypatch.setattr(tracker, '_forward_board', lambda: (_ for _ in ()).throw(RuntimeError('no board')))
    state = {tracker.STATE_KEY: {'benter_place_pending': {'old_key': [['evidence_missing', '乙']]}}}
    sent = []
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: False)
    assert tracker.refresh_errors(state) == ['old_key']
    tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    assert sent == ['乙'] and tracker.refresh_errors(state) == []


def test_live_nights_readiness_io_error_requires_retry(tmp_path, monkeypatch):
    live = tmp_path / 'HKJC_Race_Results_Database' / '_live'
    live.mkdir(parents=True)
    (live / '2026-11-04.state.json').write_text(json.dumps({'1': {'captured_at': 'x'}}))
    meeting = tmp_path / '2026-11-04_HappyValley'
    meeting.mkdir()
    readiness = meeting / 'Extraction_Readiness.json'
    readiness.write_text(json.dumps({'expected_races': 1}))
    import hkjc_meeting_inventory as inventory
    original_read = inventory.bounded_regular_read
    def fail_readiness(path, *args, **kwargs):
        if path == readiness:
            raise OSError('temporary read failure')
        return original_read(path, *args, **kwargs)
    tracker._READ_FAILURES.clear()
    with monkeypatch.context() as m:
        m.setattr(inventory, 'bounded_regular_read', fail_readiness)
        tracker._live_nights(tmp_path)
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()
    assert tracker._live_nights(tmp_path) == (1, 0)


def test_live_nights_old_snapshot_inventory_and_failures(tmp_path, monkeypatch):
    import hashlib
    import hkjc_meeting_inventory as inventory
    from wongchoi_paths import SnapshotArchiveOffline
    live = tmp_path / 'HKJC_Race_Results_Database' / '_live'
    live.mkdir(parents=True)
    (live / '2026-12-06.state.json').write_text(json.dumps({str(i): {'captured_at': 'x'} for i in range(1, 4)}))
    meeting = tmp_path / '2026-12-06_ShaTin'
    meeting.mkdir()
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 1, 'races': [{'race': 2}]}))
    snap = tmp_path / 'sealed' / 'stamp'
    snap.mkdir(parents=True)
    entries = [{'name': f'12-06 Race {i} 排位表.md', 'sha256': hashlib.sha256(b'card').hexdigest()} for i in range(1, 4)]
    for entry in entries:
        (snap / entry['name']).write_bytes(b'card')
        (meeting / entry['name']).write_bytes(b'card')
    (snap / 'manifest.json').write_text(json.dumps({'immutable_prediction_snapshot': True, 'files': entries}))
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: snap.parent, raising=False)
    assert tracker._live_nights(tmp_path) == (1, 0)
    assert tracker._live_nights(tmp_path, since='2026-12-07') == (0, 0)
    (meeting / entries[-1]['name']).unlink()
    assert tracker._live_nights(tmp_path) == (0, 1)
    (meeting / entries[-1]['name']).write_bytes(b'card')
    (snap / entries[-1]['name']).write_bytes(b'contradiction')
    tracker._READ_FAILURES.clear()
    assert tracker._live_nights(tmp_path) == (0, 0)
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()
    (snap / entries[-1]['name']).write_bytes(b'card')
    assert tracker._live_nights(tmp_path) == (1, 0)
    tracker._READ_FAILURES.clear()
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: (_ for _ in ()).throw(SnapshotArchiveOffline('offline')))
    assert tracker._live_nights(tmp_path) == (0, 0)     # 讀唔到 ≠ 已確認唔完整
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()


def test_live_nights_sealed_read_error_requires_retry(tmp_path, monkeypatch):
    import hkjc_meeting_inventory as inventory
    live = tmp_path / 'HKJC_Race_Results_Database' / '_live'
    live.mkdir(parents=True)
    (live / '2026-12-26.state.json').write_text(json.dumps({'1': {'captured_at': 'x'}}))
    meeting = tmp_path / '2026-12-26_ShaTin'
    meeting.mkdir()
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 1}))
    snap = tmp_path / 'sealed' / 'stamp'
    snap.mkdir(parents=True)
    (snap / 'manifest.json').write_text(json.dumps({'immutable_prediction_snapshot': True, 'files': [{'name': 'Extraction_Readiness.json', 'sha256': 'x'}]}))
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: snap.parent, raising=False)
    read = inventory.bounded_regular_read
    def fail(path, *args, **kwargs):
        if path == snap / 'Extraction_Readiness.json':
            raise OSError('temporary read error')
        return read(path, *args, **kwargs)
    monkeypatch.setattr(inventory, 'bounded_regular_read', fail)
    tracker._READ_FAILURES.clear()
    assert tracker._live_nights(tmp_path) == (0, 0)
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()


def _full_local_night(tmp_path, day='2026-12-26', venue='ShaTin', races=3):
    live = tmp_path / 'HKJC_Race_Results_Database' / '_live'
    live.mkdir(parents=True, exist_ok=True)
    (live / f'{day}.state.json').write_text(json.dumps({str(i): {'captured_at': 'x'} for i in range(1, races + 1)}))
    meeting = tmp_path / f'{day}_{venue}'
    meeting.mkdir()
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({
        'status': 'ready', 'meeting_date': day.replace('-', '/'), 'expected_races': races,
        'races': [{'race': i} for i in range(1, races + 1)]}))
    for i in range(1, races + 1):
        (meeting / f'{day[5:]} Race {i} 排位表.md').write_text('card')
        (meeting / f'Race_{i}_Logic.json').write_text('{}')
    return meeting


def test_live_nights_full_local_inventory_ignores_offline_archive(tmp_path, monkeypatch):
    import hkjc_meeting_inventory as inventory
    from wongchoi_paths import SnapshotArchiveOffline
    meeting = _full_local_night(tmp_path)
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: (_ for _ in ()).throw(SnapshotArchiveOffline('offline')))
    tracker._READ_FAILURES.clear()
    assert tracker._live_nights(tmp_path) == (1, 0)
    assert not tracker._READ_FAILURES
    # 本機唔齊（少一份 Logic）先要靠封存；封存離線 = 讀取失敗，唔計唔完整
    (meeting / 'Race_3_Logic.json').unlink()
    assert tracker._live_nights(tmp_path) == (0, 0)
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()


@pytest.mark.parametrize('broken', ['bad_manifest', 'missing_sealed_readiness', 'null_meeting_date'])
def test_live_nights_malformed_inventory_is_read_failure(tmp_path, monkeypatch, broken):
    import hkjc_meeting_inventory as inventory
    meeting = _full_local_night(tmp_path)
    readiness = meeting / 'Extraction_Readiness.json'
    readiness.write_text(json.dumps({'meeting_date': None if broken == 'null_meeting_date' else '2026/12/26',
                                     'expected_races': 1, 'races': [{'race': 2}]}))
    snap = tmp_path / 'sealed' / 'stamp'
    snap.mkdir(parents=True)
    manifest = {'immutable_prediction_snapshot': True, 'files': [{'name': 'Extraction_Readiness.json', 'sha256': 'x'}]}
    (snap / 'manifest.json').write_text('{' if broken == 'bad_manifest' else json.dumps(manifest))
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: snap.parent, raising=False)
    tracker._READ_FAILURES.clear()
    assert tracker._live_nights(tmp_path) == (0, 0)
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()


def test_sealed_single_race_readiness_is_not_a_full_day(tmp_path, monkeypatch):
    import hashlib
    import hkjc_meeting_inventory as inventory
    meeting = _full_local_night(tmp_path)
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 1, 'races': [{'race': 1}]}))
    snap = tmp_path / 'sealed' / 'stamp'
    snap.mkdir(parents=True)
    raw = json.dumps({'expected_races': 1, 'races': [{'race': 1}]}).encode()
    (snap / 'Extraction_Readiness.json').write_bytes(raw)
    (snap / 'manifest.json').write_text(json.dumps({'immutable_prediction_snapshot': True,
        'files': [{'name': 'Extraction_Readiness.json', 'sha256': hashlib.sha256(raw).hexdigest()}]}))
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: snap.parent, raising=False)
    with pytest.raises(ValueError):
        inventory.expected_races(meeting)    # 本機有 R1–R3 排位表，封存只有 R1 唔可以當全日


def test_live_nights_read_failure_keeps_last_board_count(tmp_path, monkeypatch):
    import hkjc_meeting_inventory as inventory
    from wongchoi_paths import SnapshotArchiveOffline
    meeting = _full_local_night(tmp_path)
    (meeting / 'Race_3_Logic.json').unlink()
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: (_ for _ in ()).throw(SnapshotArchiveOffline('offline')))
    monkeypatch.setattr(tracker, '_last_board_count', lambda key: 15)
    test = tracker.ForwardTest('k', 'k', 'E', 'live_nights', 60)
    tracker._READ_FAILURES.clear()
    info = tracker.progress(test, root=tmp_path, ledger={}, state={})
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()
    assert info['count'] == 15 and info['status'] == 'unknown' and '沿用上次總板' in info['note']
    assert '唔完整' not in info['note']

@pytest.mark.parametrize('where', ['meeting', 'snapshots'])
def test_inventory_directory_error_requires_retry(tmp_path, monkeypatch, where):
    import hkjc_meeting_inventory as inventory
    meeting = tmp_path / '2026-12-06_ShaTin'
    meeting.mkdir()
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 1, 'races': [{'race': 2}]}))
    snapshots = tmp_path / 'snapshots'
    snapshots.mkdir()
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: snapshots)
    original = Path.iterdir
    def fail(path):
        if path == (meeting if where == 'meeting' else snapshots):
            raise OSError('I/O error')
        return original(path)
    monkeypatch.setattr(Path, 'iterdir', fail)
    with pytest.raises(inventory.InventoryReadFailure):
        inventory.expected_races(meeting)

@pytest.mark.parametrize('broken', ['empty_manifest', 'empty_readiness', 'hash'])
def test_sealed_corruption_requires_retry(tmp_path, monkeypatch, broken):
    import hkjc_meeting_inventory as inventory
    meeting = tmp_path / '2026-12-06_ShaTin'
    meeting.mkdir()
    (meeting / 'Extraction_Readiness.json').write_text(json.dumps({'expected_races': 1, 'races': [{'race': 2}]}))
    snap = tmp_path / 'snapshots' / 'stamp'
    snap.mkdir(parents=True)
    monkeypatch.setattr(inventory, 'hkjc_prediction_snapshot_dir', lambda _: snap.parent)
    (snap / 'manifest.json').write_text('' if broken == 'empty_manifest' else json.dumps({'immutable_prediction_snapshot': True, 'files': [{'name': 'Extraction_Readiness.json', 'sha256': 'wrong'}]}))
    (snap / 'Extraction_Readiness.json').write_text('' if broken == 'empty_readiness' else '{}')
    with pytest.raises(inventory.InventoryReadFailure):
        inventory.expected_races(meeting)


def test_live_nights_meeting_root_listing_failure_requires_retry(tmp_path, monkeypatch):
    live = tmp_path / 'HKJC_Race_Results_Database' / '_live'
    live.mkdir(parents=True)
    (live / '2026-12-06.state.json').write_text(json.dumps({'1': {'captured_at': 'x'}}))
    original = Path.iterdir
    def fail(path):
        if path == tmp_path:
            raise OSError('I/O error')
        return original(path)
    monkeypatch.setattr(Path, 'iterdir', fail)
    tracker._READ_FAILURES.clear()
    assert tracker._live_nights(tmp_path) == (0, 0)
    assert tracker._READ_FAILURES
    tracker._READ_FAILURES.clear()


def test_registered_frozen_decision_after_ready_receipt(tmp_path, monkeypatch):
    from types import SimpleNamespace
    sha = 'a' * 64
    family = 'family'
    folder = tmp_path / 'learning/forward/hkjc'
    folder.mkdir(parents=True)
    path = folder / (family + '.verdict.json')
    arms = {aid: {'manifest': {'family_id': family, 'family_digest': sha, 'dsl': {'N': 400, 'min_days': 30}},
                  'manifest_sha256': sha} for aid in ('up', 'down')}
    def blind(args):
        return {'arm_id': args[-1], 'manifest_sha256': sha, 'outcomes_visible': False,
                'state': 'ready', 'counts': {'races': 400, 'days': 30}}
    monkeypatch.setitem(sys.modules, 'hkjc_registered_forward', SimpleNamespace(registered=lambda: (arms, [], None), main=blind))
    monkeypatch.setitem(sys.modules, 'hypothesis_judge', SimpleNamespace(control_root=lambda: tmp_path))
    import io
    from contextlib import redirect_stdout
    def scan(timeout):
        buf = io.StringIO()
        with redirect_stdout(buf):
            exec(tracker._REGISTERED_CHILD, {})
        obj = json.loads(buf.getvalue())
        return obj['arms'], [], obj['statuses']
    monkeypatch.setattr(sys, 'argv', ['child', str(Path(tracker.__file__).parents[2] / 'shared_wong_choi')])
    monkeypatch.setattr(tracker, '_registered_child', scan)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', ())
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    state, sent = {}, []
    def run():
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)
    run()
    assert len(sent) == 2
    sent.clear()
    path.write_text(json.dumps({'state': 'evaluated', 'family_id': family, 'family_sha256': sha,
        'evaluations': {a: {'verdict': v, 'statistics': {'races': 400, 'days': 30, 'delta_logloss': -.01,
                        'ci_95': [-.02, -.001]}} for a, v in [('up', 'PASS'), ('down', 'NO_PASS')]}}))
    run()
    run()
    assert len(sent) == 1 and 'PASS' in sent[0] and '-0.01' in sent[0] and len(sent[0].splitlines()) <= 5
    assert {r['verdict'] for r in json.loads((tmp_path / 'hkjc.json').read_text())['tests']
            if r['status'] == 'decided'} == {'PASS', 'NO_PASS'}
    valid = path.read_bytes()
    path.write_text('{}')
    run()
    run()
    path.write_bytes(valid)
    run()
    assert len(sent) == 3 and all('證據' in m for m in sent[-2:])
    path.unlink()
    run()
    run()
    assert len(sent) == 5 and all('證據' in m for m in sent[-2:])


def test_mature_evaluation_without_valid_evidence_retries(tmp_path, monkeypatch):
    test = next(t for t in tracker.FORWARD_TESTS if t.kind == 'fix1213' and not t.decided)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    state = {tracker.STATE_KEY: {'fix1213_progress': {test.key: {'count': test.minimum, 'error': '評估結果非有限數值'}}}}
    calls = []
    for _ in range(3):
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda msg: calls.append(msg) or len(calls) > 1)
    assert len(calls) == 2 and all(str(test.minimum) in m and '核對' in m and len(m.splitlines()) <= 5 for m in calls)


def test_unready_evidence_error_goes_to_board_and_flapping_does_not_resend(tmp_path, monkeypatch):
    # 覆核甲4：未夠數嘅讀取錯誤唔發（總板 error → board_intake）；夠數同一原因時有時冇只發一次。
    test = next(t for t in tracker.FORWARD_TESTS if t.kind == 'fix1213' and not t.decided)
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    progress = {test.key: {'count': test.minimum - 1, 'error': '讀唔到快照 3 場'}}
    state = {tracker.STATE_KEY: {'fix1213_progress': progress}}
    sent = []
    run = lambda: tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: sent.append(m) or True)  # noqa: E731
    run()
    assert sent == []
    row, = json.loads((tmp_path / 'hkjc.json').read_text())['tests']
    assert row['status'] == 'error'
    progress[test.key] = {'count': test.minimum, 'error': '讀唔到快照 3 場'}
    run()
    assert len(sent) == 1
    progress[test.key] = {'count': test.minimum}                       # 一時恢復（未判）
    run()
    progress[test.key] = {'count': test.minimum + 1, 'error': '讀唔到快照 4 場'}   # 同一原因再出現
    run()
    assert sum('證據異常' in m for m in sent) == 1


def test_frozen_withdrawal_supersedes_pending_maturity_message(tmp_path, monkeypatch):
    test = _test('fix1213_s')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    state = {tracker.STATE_KEY: {'paired_pending': {test.key: {'message': '夠數，請判決'}},
             'judged': {test.key: {'count': 40, 'line': '40 賽日 CI [-2, -1]，建議撤回',
                                   'verdict': 'withdraw', 'first_enough_notify': True}}}}
    sent = []
    for _ in range(2):
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda msg: sent.append(msg) or True)
    assert len(sent) == 1 and '建議撤回' in sent[0] and '[-2, -1]' in sent[0]


def test_paired_maturity_receipt_does_not_hide_later_withdrawal(tmp_path, monkeypatch):
    test = _test('fix1213_s')
    monkeypatch.setattr(tracker, 'FORWARD_TESTS', (test,))
    monkeypatch.setattr(tracker, '_registered_tests', lambda *a, **kw: ())
    state = {tracker.STATE_KEY: {'fix1213_progress': {test.key: {'count': test.minimum}}}}
    sent = []
    def run():
        tracker.remind(state, root=tmp_path, ledger_path=None, notify=lambda msg: sent.append(msg) or True)
    run()
    assert len(sent) == 1
    state[tracker.STATE_KEY]['judged'] = {test.key: {'count': 40, 'verdict': 'withdraw',
        'line': '40 賽日 CI [-2, -1]，建議撤回', 'first_enough_notify': True}}
    run()
    run()
    assert len(sent) == 2 and '[-2, -1]' in sent[1]
