import datetime as dt
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import hkjc_daily_schedule as sched  # noqa: E402
import hkjc_model_blend_live as live  # noqa: E402

NOW = dt.datetime(2026, 12, 23, 1, tzinfo=dt.timezone.utc)


def fixture():
    horses = {str(n): {"hkjc_horse_id": f"H{n}", "jockey": "J", "barrier": n, "weight": 120} for n in (1, 2)}
    manifest = {"date": "2026-12-23", "prerace_sha256": "abc",
                "races": {"1": {"start_utc": "2026-12-23T10:40:00+00:00", "engine_raw": {"1": 60, "2": 61}}}}
    return manifest, {"1": {"1": .4, "2": .6}}, {"1": horses}


def test_build_requires_every_race_and_horse_before_start():
    m, p, h = fixture()
    assert live.build(m, p, h, NOW)["races"]["1"]["horses"]["2"]["p"] == .6
    for bad in ({}, {"1": {"1": .4}}, {"1": {"1": .4, "2": .6, "3": .1}}):
        with pytest.raises(ValueError):
            live.build(m, bad, h, NOW)
    with pytest.raises(ValueError):
        live.build(m, p, h, dt.datetime(2026, 12, 23, 11, tzinfo=dt.timezone.utc))


def test_refresh_keeps_same_input_and_stops_near_start(tmp_path, monkeypatch):
    m, p, h = fixture(); meeting = tmp_path / "meeting"; meeting.mkdir()
    (meeting / "Race_1_Logic.json").write_text(json.dumps({"horses": h["1"]}))
    monkeypatch.setattr(live.paper, "prepare", lambda *a, **k: m)
    def no_cloud(*a, **k): raise AssertionError("cloud used")
    monkeypatch.setattr(live.paper, "submit", no_cloud)
    target = meeting / "Model_Blend.json"; live.write_atomic(target, live.build(m, p, h, NOW)); before = target.read_bytes()
    assert live.refresh(meeting, tmp_path / "root", clock=lambda: NOW) == "unchanged"
    assert target.read_bytes() == before
    with pytest.raises(ValueError, match="too close"):
        live.refresh(meeting, tmp_path / "root", clock=lambda: dt.datetime(2026, 12, 23, 10, 15, tzinfo=dt.timezone.utc))
    m["prerace_sha256"] = "new"
    with pytest.raises(AssertionError):
        live.refresh(meeting, tmp_path / "root", clock=lambda: NOW)
    assert target.read_bytes() == before


def _logic(raw, delta=None, applied=None):
    auto = {"ability_score_raw": raw, **({} if delta is None else {"model_blend_delta": delta})}
    return json.dumps({"horses": {"1": {"python_auto": auto}}, **({} if applied is None else {"python_auto_model_blend": {"applied": applied}})})


@pytest.mark.parametrize("mode", ["ok", "reused", "bad_exit", "crash", "drift", "killed", "no_file", "corrupt"])
def test_schedule_restores_engine_output_on_failure(tmp_path, monkeypatch, mode):
    logic = tmp_path / "Race_1_Logic.json"; first = _logic(60.0); logic.write_text(first); calls = []
    (tmp_path / "evaluation_summary.json").write_text("old")
    if mode != "no_file": (tmp_path / "Model_Blend.json").write_text("{}")
    def run(cmd, *, timeout, env_overlay, hold_lock=False):
        calls.append((Path(cmd[1]).name, cmd, env_overlay))
        if Path(cmd[1]).name == "hkjc_model_blend_live.py":
            return {"killed": 124, "reused": 1, "no_file": 1}.get(mode, 0), "x"
        assert hold_lock   # 重評先會改場次檔，一定要揸住主鎖（I196）
        logic.write_text(_logic(61.0 + (mode == "drift"), 1.0, True))
        (tmp_path / "Race_1_Extra.json").write_text("{}"); (tmp_path / "evaluation_summary.json").write_text("new")
        if mode == "crash": raise RuntimeError("boom")
        if mode == "corrupt": logic.write_text("{half")   # 返零但輸出讀唔到
        return (1 if mode == "bad_exit" else 0), "x"
    monkeypatch.setattr(sched, "_run_group", run)
    monkeypatch.setattr(sched, "_blend_budget", lambda *a: 240)
    stats = tmp_path / "stats"; stats.mkdir()
    if mode == "ok": (stats / ".complete").touch()
    if mode in ("crash", "corrupt"):
        with pytest.raises((RuntimeError, ValueError)):
            sched.apply_model_blend(tmp_path, "strict", str(stats))
    else:
        result = sched.apply_model_blend(tmp_path, "strict", str(stats))
    if mode == "no_file":
        assert result == "no_prediction" and len(calls) == 1 and logic.read_text() == first
        return
    assert any("--recover" in map(str, c[1]) for c in calls) == (mode == "killed")
    name, _, env = calls[-1]
    assert name == "hkjc_orchestrator.py" and env["WC_HKJC_MODEL_BLEND"] == "1" and env["WC_HKJC_LIVE_CARD"] == "1"
    assert ("WC_HKJC_STATS_ROOT" in env) == (mode == "ok")   # 凍結唔齊就跟第一次用正常來源
    if mode in ("bad_exit", "crash", "drift", "corrupt"):
        assert logic.read_text() == first and not (tmp_path / "Race_1_Extra.json").exists()
        assert (tmp_path / "evaluation_summary.json").read_text() == "old"
    else:
        assert result == "applied_1_of_1"


@pytest.mark.parametrize("failures,calls", [(1, 2), (2, 2)])
def test_refresh_retries_a_dropped_connection_once(tmp_path, monkeypatch, failures, calls):
    m, p, h = fixture(); meeting = tmp_path / "meeting"; meeting.mkdir(); seen = []
    (meeting / "Race_1_Logic.json").write_text(json.dumps({"horses": h["1"]}))
    result = tmp_path / "q/results/ok/attempt-1"; result.mkdir(parents=True)
    (result / "pred.csv").write_text("race,n,p\n1,1,0.4\n1,2,0.6\n")
    (result / "pred_meta.json").write_text(json.dumps({"input_sha256": "abc", "output_sha256": live.paper.digest(result / "pred.csv")}))
    class Queue:
        root = tmp_path / "q"
        def items(self, state):
            if state in ("running", "pending") or not seen: return []
            ok = len(seen) > failures
            return [(None, {"id": seen[-1], "args": {"input_sha256": "abc"}, "error": "Connection was lost."})] if (state == "done") == ok else []
        def run_once(self, limit, only=None, deadline=None): return 0
    monkeypatch.setattr(live.paper, "prepare", lambda *a, **k: m)
    monkeypatch.setattr(live.paper, "submit", lambda *a, **k: seen.append("ok" if len(seen) >= failures else f"bad{len(seen)}") or seen[-1])
    if failures == 1:
        assert live.refresh(meeting, tmp_path / "root", queue=Queue(), clock=lambda: NOW) == "updated"
        assert json.loads((meeting / "Model_Blend.json").read_text())["races"]["1"]["horses"]["2"]["p"] == .6
    else:
        with pytest.raises(RuntimeError, match="Connection was lost"):
            live.refresh(meeting, tmp_path / "root", queue=Queue(), clock=lambda: NOW)
        assert not (meeting / "Model_Blend.json").exists()
    assert len(seen) == calls


def test_card_changed_while_cloud_runs_keeps_old_file(tmp_path, monkeypatch):
    m, p, h = fixture(); meeting = tmp_path / "meeting"; meeting.mkdir()
    (meeting / "Race_1_Logic.json").write_text(json.dumps({"horses": h["1"]}))
    result = tmp_path / "q/results/ok/attempt-1"; result.mkdir(parents=True)
    (result / "pred.csv").write_text("race,n,p\n1,1,0.4\n1,2,0.6\n")
    (result / "pred_meta.json").write_text(json.dumps({"input_sha256": "abc", "output_sha256": live.paper.digest(result / "pred.csv")}))
    class Queue:
        root = tmp_path / "q"
        def items(self, state): return [(None, {"id": "ok", "args": {"input_sha256": "abc"}})] if state == "done" else []
        def run_once(self, limit, only=None, deadline=None): return 0
    cards = iter([m, {**m, "prerace_sha256": "changed"}])
    monkeypatch.setattr(live.paper, "prepare", lambda *a, **k: next(cards))
    monkeypatch.setattr(live.paper, "submit", lambda *a, **k: "ok")
    with pytest.raises(ValueError, match="card changed"):
        live.refresh(meeting, tmp_path / "root", queue=Queue(), clock=lambda: NOW)
    assert not (meeting / "Model_Blend.json").exists()


def test_budget_uses_official_card_times(tmp_path, monkeypatch):
    sealed = {"missing": [], "races": {str(i): f"2026-12-23T1{i}:00:00+00:00" for i in (1, 2)}}
    monkeypatch.setattr(sched, "_sealed_race_start_times", lambda *a: json.dumps(sealed).encode())
    at = lambda h, m: sched._blend_budget(tmp_path, dt.datetime(2026, 12, 23, h, m, tzinfo=dt.timezone.utc))
    assert at(1, 0) == 900 and at(10, 15) == 900 and at(10, 30) == 600   # 11 場重評要約 245 秒（I219）
    assert at(10, 55) == 100 and at(10, 58) == 40 and at(11, 1) == 900 and at(12, 1) == 0
    real = sched.time.monotonic()
    monkeypatch.setattr(sched, "_PROCESS_STARTED", real - 4000); assert 480 < at(1, 0) <= 500
    monkeypatch.setattr(sched, "_PROCESS_STARTED", real - 6000); assert at(1, 0) == 0   # 留返時間發佈
    monkeypatch.setattr(sched, "_PROCESS_STARTED", real)
    sealed["missing"] = ["3"]
    assert at(1, 0) == 0


def test_no_rescore_when_close_or_times_unknown(tmp_path, monkeypatch):
    (tmp_path / "Race_1_Logic.json").write_text(_logic(60.0)); (tmp_path / "Model_Blend.json").write_text("{}"); calls = []
    monkeypatch.setattr(sched, "_run_group", lambda *a, **k: calls.append(a) or (0, ""))
    assert sched.apply_model_blend(tmp_path, "strict", str(tmp_path)) == "too_close" and len(calls) == 1


@pytest.mark.parametrize("result,text", [
    ("applied_11_of_11", None), ("applied_9_of_11", "11 場入面得 9 場"), ("applied_0_of_0", "得 0 場"),
    ("failed_restored", "超時"), ("no_prediction", "攞唔到"), ("too_close", "時間唔夠"), ("failed", "程式出錯")])
def test_notifies_when_blend_not_fully_used(monkeypatch, result, text):
    sent = []
    monkeypatch.setattr(sched, "notify", lambda message, **k: sent.append((message, k)) or True)
    state, meeting = {}, {"date": "2026-12-26", "venue": "ShaTin"}
    for _ in range(2):   # 同一結果只發一次
        sched._notify_blend(state, meeting, result)
    if text is None:
        assert not sent
    else:   # 預設 audience=primary：運維訊息唔可以去埋 content
        assert len(sent) == 1 and text in sent[0][0] and "audience" not in sent[0][1]
        sched._notify_blend(state, meeting, "applied_11_of_11"); sched._notify_blend(state, meeting, result)
        assert len(sent) == 2   # 好返之後再壞要再通知


def test_timeout_restores_engine_output(tmp_path, monkeypatch):
    logic = tmp_path / "Race_1_Logic.json"; first = _logic(60.0); logic.write_text(first)
    (tmp_path / "Model_Blend.json").write_text("{}")
    odds = tmp_path / "HKJC_Exotic_Odds_History.json"; odds.write_text("old")
    lock = tmp_path / "HKJC_Exotic_Odds_History.json.lock"; lock.touch(); inode = lock.stat().st_ino
    new_odds = tmp_path / "HKJC_Odds_History.json"
    preview = tmp_path / "HKJC_Benter_Preview.json"; preview.write_text("old")
    health = tmp_path / "Data_Health.json"; health.write_text("old")
    half = tmp_path / ".Race_1_Logic.json.ab12.tmp"   # 寫到一半俾人殺咗
    def run(cmd, **k):
        if Path(cmd[1]).name == "hkjc_model_blend_live.py": return 0, ""
        logic.write_text(_logic(61.0, 1.0, True)); odds.write_text("new"); new_odds.write_text("new"); preview.write_text("new"); health.write_text("new"); half.write_text("{"); return 124, "TIMEOUT after 900s"
    monkeypatch.setattr(sched, "_run_group", run)
    monkeypatch.setattr(sched, "_blend_budget", lambda *a: 900)
    assert sched.apply_model_blend(tmp_path, "strict", str(tmp_path)) == "failed_restored" and logic.read_text() == first
    assert not half.exists() and health.read_text() == "old" and odds.read_text() == new_odds.read_text() == preview.read_text() == "new" and lock.stat().st_ino == inode   # 即場寫嘅新賠率唔准冚走


def test_timeout_kills_grandchildren_before_returning(tmp_path):
    import time
    target = tmp_path / "late"
    child = f"import time,pathlib; time.sleep(3); pathlib.Path({str(target)!r}).write_text('x')"
    code, _ = sched._run_group([sys.executable, "-c", f"import subprocess,sys; subprocess.run([sys.executable, '-c', {child!r}])"], timeout=1, env_overlay={})
    assert code == 124
    time.sleep(3)
    assert not target.exists()


@pytest.mark.parametrize("hold", [True, False])
def test_killed_scheduler_leaves_lock_with_surviving_child(tmp_path, hold):
    """主排程俾人 SIGKILL：未收工嘅重評子程序要繼續揸住主鎖，收工先放（I196）。"""
    import fcntl, os, signal, subprocess, time
    lock_path, ready = tmp_path / "s.lock", tmp_path / "ready"
    child = f"import time,pathlib; pathlib.Path({str(ready)!r}).touch(); time.sleep(3)"
    code = (f"import sys; sys.path.insert(0, {str(Path(sched.__file__).parent)!r}); import hkjc_daily_schedule as s\n"
            f"lock = open({str(lock_path)!r}, 'a'); s._acquire_lock(lock, 0); s._PIPELINE_LOCK_FD = lock.fileno()\n"
            f"s._run_group([sys.executable, '-c', {child!r}], timeout=30, env_overlay={{}}, hold_lock={hold})")
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        if ready.exists(): break
        time.sleep(.1)
    assert ready.exists()
    parent.send_signal(signal.SIGKILL); parent.wait()
    with lock_path.open("a") as lock:
        assert (sched._acquire_lock(lock, 0) is None) == hold
        assert sched._acquire_lock(lock, 15) is not None


def test_orphan_holding_lock_kills_itself_after_timeout(tmp_path):
    """主排程死咗之後重評卡住：過鐘要自己死兼放鎖，唔可以令之後每班都等到放棄。"""
    import os, signal, subprocess, time
    lock_path, ready = tmp_path / "s.lock", tmp_path / "ready"
    child = f"import time,pathlib; pathlib.Path({str(ready)!r}).touch(); time.sleep(60)"
    code = (f"import sys; sys.path.insert(0, {str(Path(sched.__file__).parent)!r}); import hkjc_daily_schedule as s\n"
            f"lock = open({str(lock_path)!r}, 'a'); s._acquire_lock(lock, 0); s._PIPELINE_LOCK_FD = lock.fileno()\n"
            f"s.ORPHAN_GRACE_SECONDS = -14\n"
            f"s._run_group([sys.executable, '-c', {child!r}], timeout=20, env_overlay={{}}, hold_lock=True)")
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        if ready.exists(): break
        time.sleep(.1)
    assert ready.exists()
    parent.send_signal(signal.SIGKILL); parent.wait()
    with lock_path.open("a") as lock:
        assert sched._acquire_lock(lock, 0) is None      # 仲未過鐘：照揸住
        assert sched._acquire_lock(lock, 20) is not None  # 6 秒鬧鐘響咗：放鎖


def test_orphan_timeout_also_stops_grandchildren_before_releasing_lock(tmp_path):
    """真正寫檔嘅係孫程序：過鐘要連佢一齊停，放咗鎖之後唔可以仲有人寫檔。"""
    import signal, subprocess, time
    lock_path, ready, late = tmp_path / "s.lock", tmp_path / "ready", tmp_path / "late"
    grand = (f"import time,pathlib; pathlib.Path({str(ready)!r}).touch(); time.sleep(9); "
             f"pathlib.Path({str(late)!r}).write_text('x')")
    child = f"import subprocess,sys; subprocess.run([sys.executable, '-c', {grand!r}])"
    code = (f"import sys; sys.path.insert(0, {str(Path(sched.__file__).parent)!r}); import hkjc_daily_schedule as s\n"
            f"lock = open({str(lock_path)!r}, 'a'); s._acquire_lock(lock, 0); s._PIPELINE_LOCK_FD = lock.fileno()\n"
            f"s.ORPHAN_GRACE_SECONDS = -14\n"
            f"s._run_group([sys.executable, '-c', {child!r}], timeout=20, env_overlay={{}}, hold_lock=True)")
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        if ready.exists(): break
        time.sleep(.05)
    started = time.monotonic()
    assert ready.exists()
    parent.send_signal(signal.SIGKILL); parent.wait()
    with lock_path.open("a") as lock:
        assert sched._acquire_lock(lock, 0) is None
        assert sched._acquire_lock(lock, 20) is not None
    assert not late.exists()
    time.sleep(max(0, 10 - (time.monotonic() - started)))
    assert not late.exists()


def test_lock_keeper_passes_output_and_exit_code(tmp_path, monkeypatch):
    with (tmp_path / "s.lock").open("a") as lock:
        monkeypatch.setattr(sched, "_PIPELINE_LOCK_FD", lock.fileno())
        assert sched._run_group([sys.executable, "-c", "print('好'); raise SystemExit(3)"],
                                timeout=30, env_overlay={}, hold_lock=True) == (3, "好")
        assert sched._run_group([sys.executable, "-c", "import os,signal; os.kill(os.getpid(), signal.SIGKILL)"],
                                timeout=30, env_overlay={}, hold_lock=True)[0] == 128 + 9


def test_keeper_reports_command_that_cannot_start(tmp_path, monkeypatch):
    with (tmp_path / "s.lock").open("a") as lock:
        assert sched._acquire_lock(lock, 0) is not None
        monkeypatch.setattr(sched, "_PIPELINE_LOCK_FD", lock.fileno())
        code, output = sched._run_group([str(tmp_path / "冇呢個程式")], timeout=20, env_overlay={}, hold_lock=True)
    assert code == 127 and "重評開唔到" in output


def test_timeout_with_keeper_stops_grandchildren_before_returning(tmp_path, monkeypatch):
    """逾時由看守停人：返回之後鎖已經冇第二個人揸，孫程序亦冇得再寫。"""
    import time
    late, ready = tmp_path / "late", tmp_path / "ready"
    grand = (f"import time,pathlib; pathlib.Path({str(ready)!r}).touch(); time.sleep(6); "
             f"pathlib.Path({str(late)!r}).write_text('x')")
    child = f"import subprocess,sys; subprocess.run([sys.executable, '-c', {grand!r}])"
    with (tmp_path / "s.lock").open("a") as lock:
        assert sched._acquire_lock(lock, 0) is not None
        monkeypatch.setattr(sched, "_PIPELINE_LOCK_FD", lock.fileno())
        started = time.monotonic()
        assert sched._run_group([sys.executable, "-c", child], timeout=3, env_overlay={}, hold_lock=True)[0] == 124
        assert ready.exists() and time.monotonic() - started < 6
    with (tmp_path / "s.lock").open("a") as lock:
        assert sched._acquire_lock(lock, 0) is not None
    time.sleep(5)
    assert not late.exists()


def test_grandchildren_are_dead_before_keeper_releases_lock(tmp_path):
    """重評自己收咗工但留低孫程序，主排程跟住被殺：放鎖嗰刻孫程序一定要已經停。"""
    import os, signal, subprocess, time
    lock_path, ready, late = tmp_path / "s.lock", tmp_path / "ready", tmp_path / "late"
    grand = (f"import time,pathlib; pathlib.Path({str(ready)!r}).touch(); time.sleep(4); "
             f"pathlib.Path({str(late)!r}).write_text('x')")
    child = f"import subprocess,sys; subprocess.Popen([sys.executable, '-c', {grand!r}]); import time; time.sleep(1.5)"
    code = (f"import sys; sys.path.insert(0, {str(Path(sched.__file__).parent)!r}); import hkjc_daily_schedule as s\n"
            f"lock = open({str(lock_path)!r}, 'a'); s._acquire_lock(lock, 0); s._PIPELINE_LOCK_FD = lock.fileno()\n"
            f"s._run_group([sys.executable, '-c', {child!r}], timeout=60, env_overlay={{}}, hold_lock=True)")
    parent = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(300):
        if ready.exists(): break
        time.sleep(.05)
    assert ready.exists()
    parent.send_signal(signal.SIGKILL); parent.wait()
    with lock_path.open("a") as lock:
        assert sched._acquire_lock(lock, 15) is not None
    time.sleep(5)
    assert not late.exists()


def test_one_pass_only_close_to_or_after_first_race(tmp_path, monkeypatch):
    sealed = {"missing": [], "races": {str(i): f"2026-12-26T0{i + 4}:00:00+00:00" for i in (1, 2)}}
    monkeypatch.setattr(sched, "_sealed_race_start_times", lambda *a: json.dumps(sealed).encode())
    at = lambda h, m: sched._blend_in_one_pass(tmp_path, dt.datetime(2026, 12, 26, h, m, tzinfo=dt.timezone.utc))
    assert not at(5, 30)   # 未有預測檔
    (tmp_path / "Model_Blend.json").write_text("{}")
    assert not at(4, 29) and at(4, 30) and at(5, 30) and at(9, 0)
    sealed["missing"] = ["3"]
    assert not at(5, 30)
    monkeypatch.setattr(sched, "_sealed_race_start_times", lambda *a: b'{"status": "unavailable"}')
    assert not at(5, 30)


@pytest.mark.parametrize("one_pass", [True, False])
def test_catch_up_run_after_start_scores_once_with_saved_prediction(tmp_path, monkeypatch, one_pass):
    """2026-12-26 沙田：賽事中途補跑，重評超時令網站跌返舊模型排名（I371）。"""
    seen, blended = [], []
    monkeypatch.setattr(sched, "hk_today", lambda: dt.date(2026, 12, 26))
    monkeypatch.setattr(sched, "meeting_dir_for", lambda *a, **k: tmp_path)
    monkeypatch.setattr(sched, "capture_prerace_odds", lambda *a, **k: {})
    monkeypatch.setattr(sched, "collect_pipeline_timings", lambda _: None)
    monkeypatch.setattr(sched, "notify", lambda *a, **k: True)
    monkeypatch.setattr(sched, "_record_prerace_failure", lambda *a: ("key", {}, 1, False))
    monkeypatch.setattr(sched, "_shadow_deadline", lambda *a: 0)
    monkeypatch.setattr(sched, "_blend_in_one_pass", lambda *a: one_pass)
    monkeypatch.setattr(sched, "apply_model_blend", lambda *a: blended.append(a) or "applied_1_of_1")
    def pipeline(*a, env_overlay, **k):
        seen.append(env_overlay.get("WC_HKJC_MODEL_BLEND"))
        (tmp_path / "Race_1_Logic.json").write_text(_logic(61.0, 1.0, True))
        return 0, ""
    monkeypatch.setattr(sched, "run_cmd", pipeline)
    def stop(*a, **k): raise ValueError("stop")
    monkeypatch.setattr(sched, "create_prediction_snapshot", stop)
    sched._PRERACE_STEPS.clear()
    try:
        sched._run_prerace_impl({}, tmp_path / "state", meeting={"date": "2026-12-26", "venue": "ShaTin", "url": "x"}, collect_speedpro=False)
        step = next(x for x in sched._PRERACE_STEPS if x["name"] == "model_blend")
    finally:
        sched._PRERACE_STEPS.clear()
    assert seen == (["1"] if one_pass else [None]) and bool(blended) is not one_pass and step["result"] == "applied_1_of_1"
    assert json.loads((tmp_path / "Race_1_Logic.json").read_text())["python_auto_model_blend"]["applied"]


def test_candidate_cache_is_separate_from_current_ranking(tmp_path, monkeypatch):
    m, preds, horses = fixture()
    meeting = tmp_path / 'meeting'
    meeting.mkdir()
    (meeting / 'Race_1_Logic.json').write_text(json.dumps({'horses': horses['1']}))
    old = meeting / live.model_blend.FILE_NAME
    live.write_atomic(old, live.build(m, preds, horses, NOW))
    original = old.read_bytes()
    version = dict(feature_version=live.paper.CLEAN_VERSION, context_sha256='new')
    m.update(version)
    monkeypatch.setattr(live.paper, 'prepare', lambda *a, **kw: m)
    monkeypatch.setattr(live.paper, 'submit', lambda *a, **kw: pytest.fail('unexpected submission'))
    candidate = meeting / f'Model_Blend.{live.paper.CLEAN_VERSION}.json'
    live.write_atomic(candidate, live.build(m, preds, horses, NOW))
    assert live.refresh(meeting, tmp_path/'root', clock=lambda: NOW) == 'unchanged'
    assert old.read_bytes() == original and json.loads(candidate.read_text())['races']['1']['context_sha256'] == 'new'
    m['context_sha256'] = 'changed'
    with pytest.raises(pytest.fail.Exception, match='unexpected submission'):
        live.refresh(meeting, tmp_path/'root', clock=lambda: NOW)
    assert old.read_bytes() == original
