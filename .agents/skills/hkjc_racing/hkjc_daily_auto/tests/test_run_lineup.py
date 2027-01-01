"""賽日名單掃描嘅排程層行為。

`run_prerace` 排喺 21:30 / 23:30 / 00:30 / 08:00 / 11:00（悉尼），香港頭場約
15:00 悉尼 —— 開賽前 4 個鐘之後成個賽日冇覆蓋。`run_lineup` 補呢段窗。

三條唔可以破嘅規矩：
  1. 掃唔到 ≠ 名單變咗 —— 一次 timeout 唔可以觸發 7 分鐘全場重跑同假通知
  2. 同一批變動只處理一次 —— 賽日唔可以打圈重跑
  3. 重跑失敗要清走 signature —— 唔可以當處理咗然後永遠唔再試
"""
from __future__ import annotations

import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

import hkjc_daily_schedule as sched

# `run_lineup` 執行時先將呢個路徑插入 sys.path，所以測試要自己行先一步。
sys.path.insert(0, str(sched.EXTRACTOR_SCRIPTS))
import scan_lineup


@pytest.fixture
def meeting(tmp_path):
    tomorrow = (sched.hk_today() + timedelta(days=1)).isoformat()
    return {"date": tomorrow, "venue": "ShaTin",
            "url": "https://racing.hkjc.com/zh-hk/local/information/racecard"
                   "?racedate=2026/09/06&Racecourse=ST&RaceNo=1"}


@pytest.fixture
def meeting_dir(tmp_path):
    for race in (1, 2):
        (tmp_path / f"Race_{race}_Logic.json").write_text(
            '{"horses": {"1": {"horse_name": "A"}}}', encoding="utf-8")
    return tmp_path


def _run(state_path, meeting, meeting_dir, scan_results, prerace_code=0,
         verify_reason=""):
    state = {"meetings": {}, "notifications": {}}
    calls = {"notify": [], "prerace": 0, "outcome": {}}

    def fake_scan(_card_url, logic_path, formguide_url=""):
        return scan_results[int(Path(logic_path).stem.split("_")[1])]

    def fake_prerace(*_a, **_k):
        calls["prerace"] += 1
        return prerace_code

    with (
        mock.patch.object(sched, "meeting_dir_for", return_value=meeting_dir),
        mock.patch.object(sched, "notify", side_effect=lambda m, **k: calls["notify"].append(m)),
        mock.patch.object(sched, "run_prerace", side_effect=fake_prerace),
        mock.patch.object(sched, "save_state"),
        mock.patch.object(sched, "_CONTROL_OUTCOME", calls["outcome"]),
        mock.patch.object(scan_lineup, "scan_race", side_effect=fake_scan),
        mock.patch.object(scan_lineup, "verify_applied", return_value=verify_reason),
    ):
        code = sched.run_lineup(state, state_path, meeting=meeting)
    return code, calls, state


CLEAN = {"changed": False, "error": "", "scratched": [], "added": [], "replaced": []}
SCRATCHED = {"changed": True, "error": "",
             "scratched": [{"no": 3, "horse": "錶之星河"}], "added": [], "replaced": []}
FETCH_FAILED = {"changed": False, "error": "TimeoutExpired: 60",
                "scratched": [], "added": [], "replaced": []}


def test_no_change_does_not_rerun_or_notify(tmp_path, meeting, meeting_dir):
    code, calls, _ = _run(tmp_path / "s.json", meeting, meeting_dir, {1: CLEAN, 2: CLEAN})
    assert code == sched.EXIT_OK
    assert calls["prerace"] == 0
    assert calls["notify"] == []


def test_a_fetch_failure_does_not_rerun_or_notify(tmp_path, meeting, meeting_dir):
    """呢個係最重要嗰條：HKJC 一 timeout 就重跑全場 = 賽日災難。"""
    code, calls, _ = _run(tmp_path / "s.json", meeting, meeting_dir,
                          {1: FETCH_FAILED, 2: FETCH_FAILED})
    assert code == sched.EXIT_OK
    assert calls["prerace"] == 0, "抓取失敗唔可以觸發重跑"
    assert calls["notify"] == [], "抓取失敗唔可以出假通知"


def test_a_scratching_triggers_one_rerun_and_notifies(tmp_path, meeting, meeting_dir):
    code, calls, state = _run(tmp_path / "s.json", meeting, meeting_dir,
                              {1: SCRATCHED, 2: CLEAN})
    assert code == sched.EXIT_OK
    assert calls["prerace"] == 1
    assert any("出賽名單有變" in m for m in calls["notify"])
    assert any("退出 3 錶之星河" in m for m in calls["notify"])
    key = f"{meeting['date']}|ShaTin"
    assert state["meetings"][key]["last_lineup_signature"]


def test_the_same_change_is_not_rerun_twice(tmp_path, meeting, meeting_dir):
    """賽日唔可以每 30 分鐘重跑同一批變動一次。"""
    state = {"meetings": {}, "notifications": {}}
    calls = {"prerace": 0}

    def fake_scan(_card_url, logic_path, formguide_url=""):
        return SCRATCHED if int(Path(logic_path).stem.split("_")[1]) == 1 else CLEAN

    with (
        mock.patch.object(sched, "meeting_dir_for", return_value=meeting_dir),
        mock.patch.object(sched, "notify"),
        mock.patch.object(sched, "run_prerace",
                          side_effect=lambda *a, **k: calls.__setitem__("prerace", calls["prerace"] + 1) or 0),
        mock.patch.object(sched, "save_state"),
        mock.patch.object(sched, "set_control_outcome"),
        mock.patch.object(scan_lineup, "scan_race", side_effect=fake_scan),
    ):
        sched.run_lineup(state, tmp_path / "s.json", meeting=meeting)
        sched.run_lineup(state, tmp_path / "s.json", meeting=meeting)
    assert calls["prerace"] == 1, "同一批變動只應該重跑一次"


def test_a_failed_rerun_clears_the_signature_so_it_retries(tmp_path, meeting, meeting_dir):
    """重跑失敗唔可以當處理咗 —— 否則個退出馬永遠唔會反映到板上。"""
    _code, _calls, state = _run(tmp_path / "s.json", meeting, meeting_dir,
                                {1: SCRATCHED, 2: CLEAN},
                                prerace_code=sched.EXIT_TEMPORARY)
    key = f"{meeting['date']}|ShaTin"
    assert "last_lineup_signature" not in state["meetings"][key]


def test_a_meeting_that_is_days_away_is_not_scanned(tmp_path, meeting_dir):
    """名單早幾日基本上唔會郁，掃只係嘥 HKJC 請求。"""
    far = {"date": (sched.hk_today() + timedelta(days=5)).isoformat(),
           "venue": "ShaTin", "url": "https://x?racedate=2026/09/10&Racecourse=ST&RaceNo=1"}
    with (
        mock.patch.object(sched, "meeting_dir_for", return_value=meeting_dir),
        mock.patch.object(sched, "set_control_outcome"),
        mock.patch.object(scan_lineup, "scan_race") as scan_race,
    ):
        code = sched.run_lineup({"meetings": {}}, tmp_path / "s.json", meeting=far)
    assert code == sched.EXIT_OK
    scan_race.assert_not_called()


def test_a_rerun_that_did_not_apply_the_change_escalates(tmp_path, meeting, meeting_dir):
    """`run_prerace` 回 0 唔代表隻退出馬真係走咗。

    2026-09-05 呢個掃描器最初比對排位表，而重建鏈食嘅係賽績 —— 咁樣會次次
    回 0、次次冇改到嘢，而 signature 去重會令佢靜靜收檔，板上一直掛住隻已
    退出嘅馬。所以驗結果失敗一定要：唔標記已處理、大聲嗌、回 FAILED。
    """
    code, calls, state = _run(tmp_path / "s.json", meeting, meeting_dir,
                              {1: SCRATCHED, 2: CLEAN},
                              verify_reason="重跑後仍然喺 Logic 入面：3 錶之星河")
    assert code == sched.EXIT_FAILED
    assert any("冇反映到" in m for m in calls["notify"])
    assert any("3 錶之星河" in m for m in calls["notify"])
    key = f"{meeting['date']}|ShaTin"
    assert "last_lineup_signature" not in state["meetings"][key], \
        "冇反映到就唔可以當處理咗 —— 下次掃描要再試"
    assert state["meetings"][key]["lineup_unapplied_streak"] == 1


def test_the_rerun_uses_the_narrowed_field_change_gate(tmp_path, meeting, meeting_dir):
    """名單變動嘅重跑要用 `field_change` 閘（只鬆 PDF 一格）。

    用 strict 嘅話，一次 PDF 失敗就可以令一隻已退出嘅馬留喺板上 —— 而 PDF
    嘅截止時間必定早過賽事，佢對「今日邊隻馬跑」零資訊。
    """
    seen = {}

    def fake_prerace(*_a, **kw):
        seen.update(kw)
        return 0

    with (
        mock.patch.object(sched, "meeting_dir_for", return_value=meeting_dir),
        mock.patch.object(sched, "notify"),
        mock.patch.object(sched, "run_prerace", side_effect=fake_prerace),
        mock.patch.object(sched, "save_state"),
        mock.patch.object(sched, "set_control_outcome"),
        mock.patch.object(scan_lineup, "scan_race",
                          side_effect=lambda _c, lp, formguide_url="":
                              SCRATCHED if int(Path(lp).stem.split("_")[1]) == 1 else CLEAN),
        mock.patch.object(scan_lineup, "verify_applied", return_value=""),
    ):
        sched.run_lineup({"meetings": {}}, tmp_path / "s.json", meeting=meeting)
    assert seen.get("gate_mode") == "field_change"
    assert seen.get("force") is True


def test_source_disagreement_is_logged_but_does_not_trigger(tmp_path, meeting, meeting_dir):
    """排位表同賽績唔一致值得記低，但唔可以自己觸發重跑。"""
    disagree = dict(CLEAN, source_disagreement="排位表已經冇：3 錶之星河")
    code, calls, _ = _run(tmp_path / "s.json", meeting, meeting_dir,
                          {1: disagree, 2: CLEAN})
    assert code == sched.EXIT_OK
    assert calls["prerace"] == 0
    assert calls["notify"] == []


def test_a_meeting_never_analysed_is_skipped(tmp_path, meeting):
    """冇 Logic 就冇得比對 —— 唔可以當「成場馬退晒」。"""
    empty = tmp_path / "empty"
    empty.mkdir()
    with (
        mock.patch.object(sched, "meeting_dir_for", return_value=empty),
        mock.patch.object(sched, "notify") as notify,
        mock.patch.object(sched, "run_prerace") as prerace,
        mock.patch.object(sched, "set_control_outcome"),
    ):
        code = sched.run_lineup({"meetings": {}}, tmp_path / "s.json", meeting=meeting)
    assert code == sched.EXIT_OK
    prerace.assert_not_called()
    notify.assert_not_called()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))


@pytest.mark.parametrize("undelivered", [None, "出賽名單有變", "未更新到板面"])
def test_failed_reruns_notify_the_same_change_only_once(tmp_path, meeting, meeting_dir, undelivered):
    """2026-12-28：馬會賽績頁遲更新，同一個換馬每半粒鐘重發一次通知。要照重試，但只講一次。"""
    state = {"meetings": {}, "notifications": {}}
    sent, reruns = [], []

    def once(replaced, code, failed_notice=None):
        def notify(message, **kwargs):
            sent.append(message)
            return failed_notice is None or failed_notice not in message

        change = {"changed": True, "error": "", "scratched": [{"no": replaced, "horse": "甲"}],
                  "added": [], "replaced": []}
        with (
            mock.patch.object(sched, "meeting_dir_for", return_value=meeting_dir),
            mock.patch.object(sched, "notify", side_effect=notify),
            mock.patch.object(sched, "run_prerace", side_effect=lambda *a, **k: reruns.append(1) or code),
            mock.patch.object(sched, "save_state"),
            mock.patch.object(sched, "set_control_outcome"),
            mock.patch.object(scan_lineup, "verify_applied", return_value=""),
            mock.patch.object(scan_lineup, "scan_race", side_effect=lambda _c, p, formguide_url="":
                              change if Path(p).stem.split("_")[1] == "1" else CLEAN),
        ):
            sched.run_lineup(state, tmp_path / "s.json", meeting=meeting)

    once(3, sched.EXIT_TEMPORARY, failed_notice=undelivered)
    once(3, sched.EXIT_TEMPORARY)
    assert len(reruns) == 2, "失敗要照重試"
    for notice in ("出賽名單有變", "未更新到板面"):
        assert sum(notice in m for m in sent) == (2 if notice == undelivered else 1)
    sent.clear()
    once(3, sched.EXIT_TEMPORARY)
    assert not sent
    once(3, sched.EXIT_OK)
    assert len(sent) == 1 and "已反映" in sent[0]
    once(5, sched.EXIT_OK)          # 新變動照通知
    assert sum("出賽名單有變" in m for m in sent) == 1


def test_temporary_lineup_delay_does_not_open_a_repair(tmp_path, meeting, meeting_dir, monkeypatch):
    from shared_wong_choi import notice_intake

    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path))
    code, calls, _ = _run(tmp_path / "s.json", meeting, meeting_dir,
                          {1: SCRATCHED, 2: CLEAN}, prerace_code=sched.EXIT_TEMPORARY)
    assert code == sched.EXIT_TEMPORARY
    pending, = (message for message in calls["notify"] if "未更新到板面" in message)
    notice_intake.record(pending, sender="hkjc_daily_schedule", status="sent")
    assert notice_intake.intake(tmp_path, datetime.now(notice_intake.SYDNEY)) == []
    assert not notice_intake.is_error(pending)
    assert "自動重試" in pending


def test_discovery_dns_error_survives_in_control_outcome(tmp_path, monkeypatch):
    from urllib.error import URLError
    error = URLError("[Errno 8] nodename nor servname provided, or not known")
    monkeypatch.setattr(sched, "discover_next_meeting", mock.Mock(side_effect=error))
    monkeypatch.setattr(sched, "_CONTROL_OUTCOME", {})
    monkeypatch.setattr(sched, "log", lambda message: None)
    assert sched.run_lineup({}, tmp_path / "state.json") == sched.EXIT_TEMPORARY
    assert sched._CONTROL_OUTCOME == {"status": "partial", "reason": "lineup_discovery_failed", "error": str(error)}


@pytest.mark.parametrize("crash_after_scoring", [False, True])
def test_interrupted_lineup_retries_from_disk_even_after_logic_changed(
    tmp_path, meeting, meeting_dir, monkeypatch, crash_after_scoring
):
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(sched, "meeting_dir_for", lambda _: meeting_dir)
    notify = mock.Mock(return_value=True)
    monkeypatch.setattr(sched, "notify", notify)
    monkeypatch.setattr(sched, "set_control_outcome", mock.Mock())
    logic = meeting_dir / "Race_1_Logic.json"
    current_logic = logic.read_text()
    logic.write_text('{"horses":{"1":{"horse_name":"A"},"3":{"horse_name":"錶之星河"}}}')

    def scan(_url, path, **kwargs):
        return {**scan_lineup.diff_lineup({1: "A"}, scan_lineup.logic_lineup(path)), "error": ""}

    def rerun(*args, **kwargs):
        if crash_after_scoring or prerace.call_count == 2:
            logic.write_text(current_logic)
        if prerace.call_count == 1:
            raise TimeoutError("publish lock")
        return sched.EXIT_OK

    monkeypatch.setattr(scan_lineup, "scan_race", scan)
    prerace = mock.Mock(side_effect=rerun)
    monkeypatch.setattr(sched, "run_prerace", prerace)
    with pytest.raises(TimeoutError):
        sched.run_lineup({}, state_path, meeting=meeting)
    for _ in range(2):
        assert sched.run_lineup(sched.load_state(state_path), state_path, meeting=meeting) == sched.EXIT_OK
    assert prerace.call_count == 2
    assert sum("出賽名單有變" in call.args[0] for call in notify.call_args_list) == 1
    assert sum("已反映" in call.args[0] for call in notify.call_args_list) == 1


def test_legacy_signature_does_not_hide_a_change_still_in_logic(tmp_path, meeting, meeting_dir, monkeypatch):
    key = f"{meeting['date']}|ShaTin"
    state = {"meetings": {key: {"last_lineup_signature": scan_lineup.describe({1: SCRATCHED})}}}
    (meeting_dir / "Race_1_Logic.json").write_text('{"horses":{"3":{"horse_name":"錶之星河"}}}')
    monkeypatch.setattr(sched, "meeting_dir_for", lambda _: meeting_dir)
    monkeypatch.setattr(sched, "notify", mock.Mock())
    monkeypatch.setattr(scan_lineup, "scan_race", mock.Mock(side_effect=[dict(SCRATCHED), CLEAN]))
    prerace = mock.Mock(return_value=sched.EXIT_TEMPORARY)
    monkeypatch.setattr(sched, "run_prerace", prerace)
    assert sched.run_lineup(state, tmp_path / "state.json", meeting=meeting) == sched.EXIT_TEMPORARY
    prerace.assert_called_once()


@pytest.mark.parametrize("first,failed", [(FETCH_FAILED, [1, 2]), (CLEAN, [2]), (SCRATCHED, [2])])
def test_incomplete_scan_reports_which_races_were_unreadable(tmp_path, meeting, meeting_dir, first, failed):
    code, calls, state = _run(tmp_path / "s.json", meeting, meeting_dir, {1: first, 2: FETCH_FAILED})
    assert code == sched.EXIT_OK
    assert calls["outcome"]["status"] == "partial"
    assert calls["outcome"]["failed_races"] == failed
    assert calls["prerace"] == int(first["changed"])
    key = f"{meeting['date']}|ShaTin"
    assert state["meetings"][key]["last_lineup_scan_failed_races"] == failed


def test_lineup_does_not_acknowledge_prerace_that_became_not_due(tmp_path, meeting, meeting_dir, monkeypatch):
    state_path = tmp_path / "state.json"
    monkeypatch.setattr(sched, "meeting_dir_for", lambda _: meeting_dir)
    monkeypatch.setattr(sched, "_CONTROL_OUTCOME", {})
    monkeypatch.setattr(scan_lineup, "scan_race", mock.Mock(side_effect=[dict(SCRATCHED), CLEAN]))
    notify = mock.Mock(return_value=True)
    monkeypatch.setattr(sched, "notify", notify)

    def expired(*args, **kwargs):
        sched.set_control_outcome("dormant", reason="meeting_not_due", meeting=meeting["date"])
        return sched.EXIT_OK

    monkeypatch.setattr(sched, "run_prerace", expired)
    assert sched.run_lineup({}, state_path, meeting=meeting) == sched.EXIT_OK
    record = sched.load_state(state_path)["meetings"][f"{meeting['date']}|ShaTin"]
    assert "last_lineup_signature" not in record
    assert not any("已反映" in call.args[0] for call in notify.call_args_list)
