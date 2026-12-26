"""排程鎖唔可以餓死其他 mode。

2026-09-05：`prerace` 因為一個 starter PDF bug 每 30 分鐘重試、每次跑 7 分鐘，
幾乎長期霸住個鎖。舊版一撞就即刻放棄，於是 `watch`（一日四格）同 `postrace`
（一日一格）成日一次都冇跑到 —— 而個訊息淨係「already running」，冇講邊個
霸住，收到 `severity: critical` 都唔知去邊度查。

呢度守三樣：有界等待、講得出邊個霸住、連續被擋要嗌。
個鎖本身唔會拆 —— 佢防止兩條 pipeline 同時寫同一個 meeting folder 同 state。
"""
from __future__ import annotations

import fcntl
import os
import json
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

import hkjc_daily_schedule as sched


@pytest.fixture(autouse=True)
def _intraday_never_dormant_here():
    """呢度測鎖，唔測時段：唔准因為跑測試嗰陣唔喺 intraday 窗口就提早 dormant 走人。"""
    with mock.patch.object(sched, "_intraday_must_be_dormant", return_value=False):
        yield


@pytest.fixture
def lock_path(tmp_path):
    return tmp_path / "hkjc_daily_state.lock"


def _hold(lock_path: Path, mode: str = "prerace"):
    """開一個真 flock 霸住個鎖（另一個 file description，同真實情況一樣）。"""
    handle = lock_path.open("a", encoding="utf-8")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    sched._write_holder(lock_path, mode)
    return handle


def test_weekly_replay_releases_scheduler_lock_and_serializes_forward(tmp_path, monkeypatch):
    # 2026-12-17：喺 hkjc_daily_auto/ 入面直接跑 pytest 冇載入根目錄隔離，
    # HK_RACING 係真資料根；`run_l200c_forward` 讀真資料慢過 5 秒令 wait 逾時，
    # worker thread 喺 monkeypatch 還原之後繼續跑真 weekly-forward，覆寫咗
    # 15 個真 Forward_Checks/*/compare.json。所以：路徑全部指 tmp、唔准開子程序、
    # 唔測嘅 L200C 步驟換走、worker 係 daemon、等待放寬。
    data_root = tmp_path / "hk_racing"
    data_root.mkdir()
    monkeypatch.setattr(sched, "HK_RACING", data_root)
    monkeypatch.setattr(sched, "EVAL_HARNESS", tmp_path / "no-harness.py")
    monkeypatch.setenv("WC_HKJC_SCHED_LOG_DIR", str(tmp_path / "logs"))
    def no_subprocess(*args, **kwargs):
        raise AssertionError(f"test must not spawn subprocesses: {args!r}")
    monkeypatch.setattr(sched, "run_cmd", no_subprocess)
    monkeypatch.setattr(sched, "run_l200c_forward", lambda path: None)
    state_path = tmp_path / "state.json"
    entered, release = threading.Event(), threading.Event()
    messages, result = [], []
    monkeypatch.setattr(sched, "run_weekly", lambda state, path, gate: sched.EXIT_OK)
    def slow_replay(state):
        entered.set()
        assert release.wait(60)
        state["first_section_forward_final"] = {"line": "決定"}
        return "\n\n前速 forward 原文"
    monkeypatch.setattr(sched, "first_section_forward_section", slow_replay)
    monkeypatch.setattr(sched, "official_injury_forward_section", lambda state: "\n\n傷患原文")
    def judge(state, **kw):
        state.setdefault(sched.forward_tracker.STATE_KEY, {}).setdefault("judged", {})["test"] = {"line": "判決"}
        return ["🧪 判決"]
    monkeypatch.setattr(sched.forward_tracker, "judge_ready", judge)
    monkeypatch.setattr(sched.forward_tracker, "section", lambda state, **kw: "\n\n追蹤原文")
    monkeypatch.setattr(sched, "forward_tracker_remind", lambda *a: None)
    monkeypatch.setattr(sched, "notify", lambda msg, **kw: messages.append(msg) or True)
    def lineup(state, path, **kw):
        state["lineup_update"] = True
        state.setdefault(sched.forward_tracker.STATE_KEY, {})["reminded"] = {"other": True}
        sched.save_state(path, state)
        return sched.EXIT_OK
    monkeypatch.setattr(sched, "run_lineup", lineup)
    args = ["--state-file", str(state_path)]
    worker = threading.Thread(target=lambda: result.append(sched.main(["--mode", "weekly", *args])),
                              daemon=True)
    worker.start()
    try:
        assert entered.wait(60)
        assert sched.main(["--mode", "lineup", *args]) == sched.EXIT_OK
        assert sched.run_weekly_forward(state_path) == sched.EXIT_OK
    finally:
        release.set()
        worker.join(60)
    assert not worker.is_alive()
    assert result == [sched.EXIT_OK]
    state = sched.load_state(state_path)
    assert state["lineup_update"] and state["first_section_forward_final"]["line"] == "決定"
    assert state[sched.forward_tracker.STATE_KEY]["reminded"] == {"other": True}
    assert state[sched.forward_tracker.STATE_KEY]["judged"]["test"] == {"line": "判決"}
    assert messages == ["📊 HKJC 每週模型 review｜forward\n\n追蹤原文"]


def test_weekly_reports_concurrent_frozen_decisions_not_replay(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    key = sched.forward_tracker.STATE_KEY
    sched.save_state(path, {"weekly_forward_pending": "pending", "weekly_review_ready": True})
    messages = []
    def first(state):
        state["first_section_forward_final"] = {"line": "舊前速"}
        return "\n\n舊前速"
    def judge(state, **kwargs):
        state.setdefault(key, {}).setdefault("judged", {})["foreign"] = {"line": "舊判決"}
        current = sched.load_state(path)
        current["first_section_forward_final"] = {"line": "新前速"}
        current[key] = {"judged": {"foreign": {"line": "新判決"}}}
        sched.save_state(path, current)
        return ["舊判決"]
    monkeypatch.setattr(sched, "first_section_forward_section", first)
    monkeypatch.setattr(sched, "official_injury_forward_section", lambda state: "")
    monkeypatch.setattr(sched.forward_tracker, "judge_ready", judge)
    monkeypatch.setattr(sched.forward_tracker, "section", lambda state, **kw: state["first_section_forward_final"]["line"] + state[key]["judged"]["foreign"]["line"])
    monkeypatch.setattr(sched, "forward_tracker_remind", lambda *args: None)
    monkeypatch.setattr(sched, "notify", lambda message, **kw: messages.append(message))
    assert sched.run_weekly_forward(path) == sched.EXIT_OK
    assert "新前速" in messages[0] and "新判決" in messages[0]
    assert "舊前速" not in messages[0] and "舊判決" not in messages[0]
    assert "weekly_forward_pending" in sched.load_state(path)


def test_recovery_retries_pending_after_merge_lock_timeout(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    sched.save_state(path, {"weekly_forward_pending": "pending", "weekly_review_ready": True})
    monkeypatch.setattr(sched, "first_section_forward_section", lambda state: "")
    monkeypatch.setattr(sched, "official_injury_forward_section", lambda state: "")
    def judge(state, **kwargs):
        state.setdefault(sched.forward_tracker.STATE_KEY, {}).setdefault("judged", {})["test"] = {"line": "判決"}
    monkeypatch.setattr(sched.forward_tracker, "judge_ready", judge)
    monkeypatch.setattr(sched.forward_tracker, "section", lambda *args, **kwargs: "")
    monkeypatch.setattr(sched, "forward_tracker_remind", lambda *args: None)
    monkeypatch.setattr(sched, "notify", lambda *args, **kwargs: True)
    monkeypatch.setattr(sched, "LOCK_WAIT_SECONDS", 0)
    held = _hold(path.with_suffix(".lock"))
    try:
        with pytest.raises(RuntimeError):
            sched.run_weekly_forward(path)
    finally:
        held.close()
    assert sched.load_state(path)["weekly_forward_pending"] == "pending"
    assert "last_weekly_review" not in sched.load_state(path)
    monkeypatch.setattr(sched, "run_recovery", lambda state, path: sched.EXIT_OK)
    assert sched.main(["--mode", "recovery", "--state-file", str(path)]) == sched.EXIT_OK
    state = sched.load_state(path)
    assert "weekly_forward_pending" not in state and state["last_weekly_review"]
    assert state[sched.forward_tracker.STATE_KEY]["judged"]["test"]["line"] == "判決"
    assert sched.main(["--mode", "recovery", "--state-file", str(path)]) == sched.EXIT_OK


# ───────────────────────── 有界等待 ─────────────────────────

def test_a_free_lock_is_acquired_immediately(lock_path):
    with lock_path.open("a", encoding="utf-8") as lock:
        waited = sched._acquire_lock(lock, timeout=5)
    assert waited is not None
    assert waited < 1.0


def test_a_held_lock_is_waited_for_then_acquired(lock_path):
    """呢個就係修正嘅重點：舊版喺呢度即刻放棄。"""
    holder = _hold(lock_path)
    import threading
    threading.Timer(0.6, lambda: (fcntl.flock(holder.fileno(), fcntl.LOCK_UN),
                                  holder.close())).start()
    with lock_path.open("a", encoding="utf-8") as lock:
        waited = sched._acquire_lock(lock, timeout=10)
    assert waited is not None, "等得夠耐就應該攞到"
    assert waited >= 0.5


def test_waiting_gives_up_at_the_timeout(lock_path):
    holder = _hold(lock_path)
    try:
        start = time.monotonic()
        with lock_path.open("a", encoding="utf-8") as lock:
            waited = sched._acquire_lock(lock, timeout=1.0)
        assert waited is None
        assert time.monotonic() - start < 5, "唔可以等超過 timeout"
    finally:
        holder.close()


def test_zero_timeout_still_works_like_the_old_behaviour(lock_path):
    """`WC_HKJC_LOCK_WAIT=0` 要回到舊嘅即刻放棄 —— 留返個逃生門。"""
    holder = _hold(lock_path)
    try:
        with lock_path.open("a", encoding="utf-8") as lock:
            assert sched._acquire_lock(lock, timeout=0) is None
    finally:
        holder.close()


# ─────────────────────── 講得出邊個霸住 ───────────────────────

def test_the_holder_is_named(lock_path):
    holder = _hold(lock_path, "prerace")
    try:
        text = sched._describe_holder(lock_path)
        assert "prerace" in text
        assert str(sched.os.getpid()) in text
    finally:
        holder.close()


def test_a_missing_holder_record_still_returns_a_sentence(lock_path):
    """診斷用嘅嘢缺失，唔可以令個訊息變空白。"""
    lock_path.write_text("", encoding="utf-8")
    assert sched._describe_holder(lock_path).strip()


def test_the_holder_record_is_cleared_on_release(lock_path):
    sched._write_holder(lock_path, "prerace")
    assert sched._holder_path(lock_path).exists()
    sched._clear_holder(lock_path)
    assert not sched._holder_path(lock_path).exists()


# ─────────────────────── 被擋要記低同嗌 ───────────────────────

def test_skips_accumulate_per_mode(lock_path):
    assert sched._record_skip(lock_path, "watch", "prerace 霸住") == 1
    assert sched._record_skip(lock_path, "watch", "prerace 霸住") == 2
    assert sched._record_skip(lock_path, "postrace", "prerace 霸住") == 1, \
        "唔同 mode 要分開數"


def test_a_successful_acquire_clears_that_modes_skips(lock_path):
    sched._record_skip(lock_path, "watch", "x")
    sched._record_skip(lock_path, "watch", "x")
    sched._clear_skip(lock_path, "watch")
    assert sched._record_skip(lock_path, "watch", "x") == 1


def test_skips_survive_a_corrupt_file(lock_path):
    sched._skips_path(lock_path).write_text("not json", encoding="utf-8")
    assert sched._record_skip(lock_path, "watch", "x") == 1


def test_the_skip_record_names_the_holder(lock_path):
    sched._record_skip(lock_path, "watch", "prerace（pid 42）霸住，已經跑咗 7 分鐘")
    data = json.loads(sched._skips_path(lock_path).read_text(encoding="utf-8"))
    assert "prerace" in data["watch"]["holder"]


# ─────────────────────── main() 整合 ───────────────────────

def _main(mode, state_file, **env):
    argv = ["--mode", mode, "--state-file", str(state_file)]
    with mock.patch.dict(sched.os.environ, env, clear=False):
        return sched.main(argv)


def test_postrace_retries_lock_once_then_runs(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    lock = state_file.with_suffix(".lock")
    held = _hold(lock)
    acquire = sched._acquire_lock
    calls = []
    def retry(handle, timeout):
        calls.append(timeout)
        if len(calls) == 1:
            return None
        held.close()
        return acquire(handle, 0)
    monkeypatch.setattr(sched, "LOCK_WAIT_SECONDS", 900)
    monkeypatch.setattr(sched, "_acquire_lock", retry)
    monkeypatch.setattr(sched, "run_postrace", lambda state, path: sched.EXIT_OK)
    monkeypatch.setattr(sched, "run_l200c_forward", lambda path: None)
    monkeypatch.setattr(sched, "run_weekly_forward", lambda path: sched.EXIT_OK)
    monkeypatch.setattr(sched, "emit_control_outcome", lambda args, code: code)
    assert _main("postrace", state_file) == sched.EXIT_OK
    assert calls == [sched.LOCK_WAIT_SECONDS, sched.POSTRACE_RETRY_WAIT_SECONDS]
    assert not sched._load_skips(lock).get("postrace")


def test_postrace_retry_exhausted_records_one_skip(tmp_path, monkeypatch):
    state_file = tmp_path / "state.json"
    calls = []
    monkeypatch.setattr(sched, "LOCK_WAIT_SECONDS", 900)
    monkeypatch.setattr(sched, "_acquire_lock", lambda lock, timeout: calls.append(timeout))
    monkeypatch.setattr(sched, "emit_control_outcome", lambda args, code: code)
    assert _main("postrace", state_file) == sched.EXIT_OK
    assert calls == [sched.LOCK_WAIT_SECONDS, sched.POSTRACE_RETRY_WAIT_SECONDS]
    assert sched._load_skips(state_file.with_suffix(".lock"))["postrace"]["count"] == 1


def test_postrace_no_retry_when_lock_wait_zero(tmp_path, monkeypatch):
    """WC_HKJC_LOCK_WAIT=0 = 即退：postrace 都唔准再等（Astra r1）。"""
    state_file = tmp_path / "state.json"
    calls = []
    monkeypatch.setattr(sched, "LOCK_WAIT_SECONDS", 0)
    monkeypatch.setattr(sched, "_acquire_lock", lambda lock, timeout: calls.append(timeout))
    monkeypatch.setattr(sched, "emit_control_outcome", lambda args, code: code)
    assert _main("postrace", state_file) == sched.EXIT_OK
    assert calls == [0]


def test_main_alerts_once_the_starvation_threshold_is_reached(tmp_path):
    state_file = tmp_path / "hkjc_daily_state.json"
    lock = state_file.with_suffix(".lock")
    held = _hold(lock, "prerace")
    try:
        with (
            mock.patch.object(sched, "LOCK_WAIT_SECONDS", 0),
            mock.patch.object(sched, "LOCK_STARVE_ALERT_AFTER", 3),
            mock.patch.object(sched, "notify") as notify,
            mock.patch.object(sched, "emit_control_outcome", side_effect=lambda _a, c: c),
        ):
            for _ in range(2):
                assert _main("watch", state_file) == sched.EXIT_OK
            notify.assert_not_called()          # 頭兩次唔嗌，避免噪音
            _main("watch", state_file)
            notify.assert_called_once()
            message = notify.call_args[0][0]
            assert "連續 3 次" in message
            assert "prerace" in message, "要講得出邊個霸住"
    finally:
        held.close()


def test_alert_names_the_current_holder_after_a_handover(tmp_path):
    """2026-11-03：等緊嗰陣 recovery 交咗畀 prerace，舊訊息照報 recovery。"""
    state_file = tmp_path / "hkjc_daily_state.json"
    lock = state_file.with_suffix(".lock")
    lock.write_text("", encoding="utf-8")
    holder_file = sched._holder_path(lock)
    holder_file.write_text(json.dumps({"mode": "recovery", "pid": 66276,
                                       "since": sched.now_local().isoformat()}),
                           encoding="utf-8")

    def _handover(_lock, _timeout):
        holder_file.write_text(json.dumps({"mode": "prerace", "pid": 70001,
                                           "since": sched.now_local().isoformat()}),
                               encoding="utf-8")
        return None

    with (
        mock.patch.object(sched, "_acquire_lock", _handover),
        mock.patch.object(sched, "LOCK_STARVE_ALERT_AFTER", 1),
        mock.patch.object(sched, "notify") as notify,
        mock.patch.object(sched, "emit_control_outcome", side_effect=lambda _a, c: c),
    ):
        _main("intraday", state_file)
    message = notify.call_args[0][0]
    assert "而家霸住嘅係：prerace（pid 70001）" in message
    assert "66276" in message, "換手前嗰個都要講"
    assert "唔係 run 卡死" in message


def test_same_holder_all_along_still_says_check_for_a_stuck_run(tmp_path):
    state_file = tmp_path / "hkjc_daily_state.json"
    lock = state_file.with_suffix(".lock")
    held = _hold(lock, "recovery")
    try:
        with (
            mock.patch.object(sched, "LOCK_WAIT_SECONDS", 0),
            mock.patch.object(sched, "LOCK_STARVE_ALERT_AFTER", 1),
            mock.patch.object(sched, "notify") as notify,
            mock.patch.object(sched, "emit_control_outcome", side_effect=lambda _a, c: c),
        ):
            _main("intraday", state_file)
        assert "係咪卡住" in notify.call_args[0][0]
    finally:
        held.close()


def test_main_records_the_holder_in_the_control_outcome(tmp_path):
    state_file = tmp_path / "hkjc_daily_state.json"
    lock = state_file.with_suffix(".lock")
    held = _hold(lock, "prerace")
    try:
        seen = {}
        with (
            mock.patch.object(sched, "LOCK_WAIT_SECONDS", 0),
            mock.patch.object(sched, "notify"),
            mock.patch.object(sched, "set_control_outcome",
                              side_effect=lambda s, **kw: seen.update(kw)),
            mock.patch.object(sched, "emit_control_outcome", side_effect=lambda _a, c: c),
        ):
            _main("watch", state_file)
        assert "prerace" in seen.get("holder", "")
        assert seen.get("consecutive_skips") == 1
    finally:
        held.close()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))


def test_l200c_fit_runs_outside_scheduler_lock(tmp_path, monkeypatch):
    import fcntl
    from dataclasses import replace
    path = tmp_path / 'state.json'
    monkeypatch.setattr(sched, 'HK_RACING', tmp_path)
    monkeypatch.setattr(sched.forward_tracker, 'FORWARD_TESTS', tuple(replace(t, decided='') for t in sched.forward_tracker.FORWARD_TESTS if t.kind == 'l200c'))
    monkeypatch.setattr(sched, 'forward_tracker_remind', lambda *a: None)
    def fit(test, state, root, stamp):
        with path.with_suffix('.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        state.setdefault('l200c_progress', {})[test.key] = {'count': 1}
    monkeypatch.setattr(sched.forward_tracker, '_judge_l200c', fit)
    sched.run_l200c_forward(path)
    assert sched.load_state(path)['forward_tracker']['l200c_progress']['l200c_shadow']['count'] == 1


def test_weekly_partial_delivery_retries_full_report(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    sched.save_state(path, {"weekly_forward_pending": "p", "weekly_review_ready": True})
    monkeypatch.setattr(sched, "first_section_forward_section", lambda state: "")
    monkeypatch.setattr(sched.forward_tracker, "judge_ready", lambda *a, **kw: None)
    monkeypatch.setattr(sched, "forward_tracker_remind", lambda *a: None)
    monkeypatch.setattr(sched.forward_tracker, "section", lambda *a, **kw: "\n\n完整週報")
    sent = []
    replies = iter([{"ok": False, "status": "partial_failure", "sent_parts": 1, "total_parts": 2},
                    {"ok": True, "status": "sent", "sent_parts": 2, "total_parts": 2}])
    monkeypatch.setattr(sched, "send_message", lambda message, **kw: sent.append(message) or next(replies))
    sched.run_weekly_forward(path)
    assert sched.load_state(path)["weekly_forward_pending"] == "p"
    assert "last_weekly_review" not in sched.load_state(path)
    sched.run_weekly_forward(path)
    assert sent[0] == sent[1]
    assert "weekly_forward_pending" not in sched.load_state(path)
    assert sched.load_state(path)["last_weekly_review"]


@pytest.mark.parametrize("complete", [True, False])
def test_forward_step_names_itself_and_only_records_complete_runs(tmp_path, monkeypatch, complete):
    path = tmp_path / "state.json"
    monkeypatch.setattr(sched, "HK_RACING", tmp_path)
    monkeypatch.setattr(sched.forward_tracker, "FORWARD_TESTS", ())
    seen = []
    monkeypatch.setattr(sched, "forward_tracker_remind",
                        lambda *a: seen.append(sched._describe_holder(path.with_suffix(".lock"))) or complete)
    sched.run_l200c_forward(path)
    assert "forward-tracker" in seen[0]
    assert not sched._holder_path(path.with_suffix(".lock")).exists()
    assert sched._forward_refresh_recent(path) is complete


@pytest.mark.parametrize("reply,expected", [(True, True), (False, False), (OSError("斷線"), False)])
def test_remind_reports_undelivered_notice(tmp_path, monkeypatch, reply, expected):
    def send(message):
        if isinstance(reply, Exception):
            raise reply
        return reply
    def remind(state, *, notify, **kw):
        try:
            notify("夠數")
        except OSError:
            pass                        # 真 tracker 都係吞咗再繼續
    monkeypatch.setattr(sched, "notify", send)
    monkeypatch.setattr(sched.forward_tracker, "remind", remind)
    assert sched.forward_tracker_remind({}, tmp_path / "state.json") is expected


@pytest.mark.parametrize("mode,status,age,runs", [
    ("recovery", "dormant", 60, False),            # 啱啱計過又冇嘢要補
    ("recovery", "dormant", None, True),           # 未計過
    ("recovery", "dormant", 7 * 3600, True),       # 過咗上限
    ("recovery", "dormant", 3 * 3600 + 60, True),
    ("recovery", "dormant", -3600, True),          # 時鐘倒退唔可以永遠跳過
    ("recovery", "partial", 60, True),             # 有真補跑
    ("postrace", "dormant", 60, True),             # 賽後班唔慳
])
def test_idle_recovery_skips_recent_forward_refresh(tmp_path, monkeypatch, mode, status, age, runs):
    path = tmp_path / "state.json"
    if age is not None:
        stamp = sched._forward_refresh_path(path)
        stamp.touch()
        when = sched.time.time() - age
        os.utime(stamp, (when, when))
    called = []
    def work(*a):
        sched.set_control_outcome(status, reason="test")
        return sched.EXIT_OK
    monkeypatch.setattr(sched, "run_recovery", work)
    monkeypatch.setattr(sched, "run_postrace", work)
    monkeypatch.setattr(sched, "_catch_up_fixed", lambda *a: [])
    monkeypatch.setattr(sched, "run_l200c_forward", called.append)
    assert sched.main(["--mode", mode, "--state-file", str(path)]) == sched.EXIT_OK
    assert bool(called) is runs


def _forward_env(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    monkeypatch.setattr(sched, "HK_RACING", tmp_path)
    monkeypatch.setattr(sched.forward_tracker, "FORWARD_TESTS", ())
    monkeypatch.setattr(sched, "run_recovery", lambda *a: (
        sched.set_control_outcome("dormant", reason="no_pending_recovery"), sched.EXIT_OK)[1])
    calls, plan = [], {"reply": True, "during": None}
    def remind(state, *, notify, **kw):
        calls.append(1)
        if plan["during"]:
            plan["during"]()
        notify("夠數")
    monkeypatch.setattr(sched.forward_tracker, "remind", remind)
    monkeypatch.setattr(sched, "notify", lambda message: plan["reply"])
    def go(mode="recovery"):
        before = len(calls)
        assert sched.main(["--mode", mode, "--state-file", str(path)]) == sched.EXIT_OK
        return len(calls) - before
    return path, plan, go


def test_failed_notice_after_a_good_run_retries_next_recovery(tmp_path, monkeypatch):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    monkeypatch.setattr(sched, "run_postrace", lambda *a: sched.EXIT_OK)
    assert [go(), go()] == [1, 0]           # 計一次，之後冇新嘢就慳返
    plan["reply"] = False
    assert go("postrace") == 1              # 賽後照計，但通知送唔到
    assert go() == 1                        # 舊成功記錄唔可以擋住重試
    plan["reply"] = True
    assert [go(), go()] == [1, 0]


def test_result_arriving_during_forward_step_is_counted_next_time(tmp_path, monkeypatch):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    plan["during"] = lambda: sched._mark_forward_dirty(path)
    assert go() == 1
    plan["during"] = None
    assert [go(), go()] == [1, 0]


@pytest.mark.parametrize("fails", [False, True])
def test_real_catch_up_forces_forward_refresh(tmp_path, monkeypatch, fails):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    assert [go(), go()] == [1, 0]
    sched._mark_fixed_pending(path, "postrace", sched.hk_today())
    def postrace(*a):
        if fails:
            raise RuntimeError("壞咗")
        return sched.EXIT_OK
    monkeypatch.setattr(sched, "run_postrace", postrace)
    assert go() == 1


def test_pending_weekly_forward_is_never_skipped(tmp_path, monkeypatch):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    assert [go(), go()] == [1, 0]
    state = sched.load_state(path)
    state.update(weekly_forward_pending="p", weekly_review_ready=True)
    sched.save_state(path, state)
    monkeypatch.setattr(sched, "run_weekly_forward", lambda path: sched.EXIT_OK)
    assert go() == 1


def test_busy_forward_lock_keeps_new_work_pending(tmp_path, monkeypatch):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    monkeypatch.setattr(sched, "run_postrace", lambda *a: sched.EXIT_OK)
    assert [go(), go()] == [1, 0]
    with path.with_suffix(".l200c-forward.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert go("postrace") == 0
    assert go() == 1


def test_calculation_error_is_not_a_complete_run(tmp_path, monkeypatch):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    errors = [["fix1213_s"]]
    def remind(state, **kw):
        state.setdefault("forward_tracker", {})["refresh_errors"] = errors[0]
        counts.append(1)
    counts = []
    monkeypatch.setattr(sched.forward_tracker, "remind", remind)
    go(), go()
    assert len(counts) == 2                 # 未計齊 = 每轉再試
    errors[0] = []
    go(), go()
    assert len(counts) == 3


@pytest.mark.parametrize("case", ["registry", "progress", "crash", "clean"])
def test_tracker_reports_its_own_errors(tmp_path, monkeypatch, case):
    ft = sched.forward_tracker
    test = ft.ForwardTest("k", "k", "E", "other", 1)
    monkeypatch.setattr(ft, "FORWARD_TESTS", (test,))
    def child(timeout):
        if case == "registry":
            raise TimeoutError("鎖住")      # 首次就失敗，cache 仲係空
        return {}, [], {}
    def progress(*a, **kw):
        if case == "crash":
            raise RuntimeError("x")
        return {"count": None, "minimum": 1, "note": "",
                "status": "error" if case == "progress" else "collecting"}
    monkeypatch.setattr(ft, "_registered_child", child)
    monkeypatch.setattr(ft, "progress", progress)
    monkeypatch.setattr(ft, "_forward_board", lambda: (_ for _ in ()).throw(RuntimeError("no board")))
    state = {}
    try:
        ft.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: True)
    except RuntimeError:
        assert case == "crash"
    assert bool(ft.refresh_errors(state)) is (case != "clean")


def test_startup_postrace_forces_next_refresh(tmp_path, monkeypatch):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    monkeypatch.setattr(sched, "run_startup", lambda *a: sched.EXIT_OK)
    assert [go(), go()] == [1, 0]
    go("startup")
    assert go() == 1


def test_forward_step_exception_invalidates_old_success(tmp_path, monkeypatch):
    path, plan, go = _forward_env(tmp_path, monkeypatch)
    assert [go(), go()] == [1, 0]
    real, dormant = sched.run_l200c_forward, sched.run_recovery
    def boom(*a):
        raise RuntimeError("等唔到鎖")
    monkeypatch.setattr(sched, "run_l200c_forward", boom)
    monkeypatch.setattr(sched, "run_recovery", lambda *a: (
        sched.set_control_outcome("succeeded", reason="t"), sched.EXIT_OK)[1])
    go()
    monkeypatch.setattr(sched, "run_l200c_forward", real)
    monkeypatch.setattr(sched, "run_recovery", dormant)
    assert go() == 1


def test_interrupted_stamp_never_looks_fresh(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    sched._mark_forward_dirty(path)
    def broken(*a, **kw):
        raise OSError("碟滿")
    monkeypatch.setattr(sched.os, "utime", broken)
    with pytest.raises(OSError):
        sched._stamp_file(sched._forward_refresh_path(path), sched.time.time_ns())
    assert not sched._forward_refresh_recent(path)
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("rejected,arm_state,bad", [
    (["a: OSError"], None, True), ([], "expired", False), ([], "paused", True), ([], "collecting", False)])
def test_registered_arm_errors_versus_normal_end(tmp_path, monkeypatch, rejected, arm_state, bad):
    ft = sched.forward_tracker
    monkeypatch.setattr(ft, "FORWARD_TESTS", ())
    sha = "a" * 64
    arms = {"arm": {"manifest_sha256": sha, "N": 10, "min_days": 3}} if arm_state else {}
    status = {"arm": {"arm_id": "arm", "manifest_sha256": sha, "outcomes_visible": False,
                      "state": arm_state, "counts": {"races": 1, "days": 1}}} if arm_state else {}
    monkeypatch.setattr(ft, "_registered_child", lambda timeout: (arms, rejected, status))
    monkeypatch.setattr(ft, "_forward_board", lambda: (_ for _ in ()).throw(RuntimeError("no board")))
    state = {}
    ft.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: True)
    assert bool(ft.refresh_errors(state)) is bad


def test_unreadable_live_night_makes_the_run_incomplete(tmp_path, monkeypatch):
    ft = sched.forward_tracker
    test = ft.ForwardTest("k", "k", "E", "live_nights", 5)
    monkeypatch.setattr(ft, "FORWARD_TESTS", (test,))
    monkeypatch.setattr(ft, "_registered_child", lambda timeout: ({}, [], {}))
    monkeypatch.setattr(ft, "_forward_board", lambda: (_ for _ in ()).throw(RuntimeError("no board")))
    folder = tmp_path / "HKJC_Race_Results_Database" / "_live"
    folder.mkdir(parents=True)
    night = folder / "2026-12-20.state.json"
    night.write_text("{", encoding="utf-8")         # 寫緊一半
    state = {}
    def run():
        ft.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: True)
        return bool(ft.refresh_errors(state))
    assert run()
    night.write_text('{"1": {"captured_at": "x"}}', encoding="utf-8")
    assert not run()                                # 好返就唔可以留低舊錯誤


def test_weekly_only_comparison_issue_does_not_disable_skipping(tmp_path, monkeypatch):
    ft = sched.forward_tracker
    test = ft.ForwardTest("k", "k", "E", "harness_ab", 5)
    monkeypatch.setattr(ft, "FORWARD_TESTS", (test,))
    monkeypatch.setattr(ft, "_registered_child", lambda timeout: ({}, [], {}))
    monkeypatch.setattr(ft, "_forward_board", lambda: (_ for _ in ()).throw(RuntimeError("no board")))
    state = {ft.STATE_KEY: {"comparison_issues": {"k": "上次週檢失敗"}}}
    ft.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: True)
    assert ft.refresh_errors(state) == []


def test_half_written_rail_ledger_line_is_noted(tmp_path):
    ft = sched.forward_tracker
    (tmp_path / ft.RAIL_LEDGER_NAME).write_text('{"venue": "沙田", "meeting": "a"}\n{"ven', encoding="utf-8")
    ft._READ_FAILURES.clear()
    assert ft._rail_meetings(tmp_path)["沙田"] == 1
    assert ft._READ_FAILURES
    ft._READ_FAILURES.clear()


@pytest.mark.parametrize("own_error,bad", [(None, False), ("評估失敗", True)])
def test_revoked_benter_place_waits_for_a_person_without_disabling_skipping(tmp_path, monkeypatch, own_error, bad):
    import types
    ft = sched.forward_tracker
    test = ft.ForwardTest("benter_place", "b", "E", "benter_place", 60, since="2026-12-17")
    monkeypatch.setattr(ft, "FORWARD_TESTS", (test,))
    monkeypatch.setattr(ft, "_registered_child", lambda timeout: ({}, [], {}))
    monkeypatch.setattr(ft, "_forward_board", lambda: (_ for _ in ()).throw(RuntimeError("no board")))
    result = {"count": 3, "evidence": {}, **({"error": own_error} if own_error else {})}
    monkeypatch.setitem(sys.modules, "hkjc_benter_place_forward",
                        types.SimpleNamespace(evaluate=lambda *a, **k: dict(result)))
    state = {ft.STATE_KEY: {"benter_place_revoked": {"benter_place": {"line": "舊判決"}}}}
    for _ in range(2):
        ft.remind(state, root=tmp_path, ledger_path=None, notify=lambda m: True)
    assert state[ft.STATE_KEY]["benter_place_revoked"]          # 撤回紀錄要留低
    assert bool(ft.refresh_errors(state)) is bad


def _control_payload(mode, state_file, capsys):
    assert sched.main(["--mode", mode, "--state-file", str(state_file), "--control-json"]) == sched.EXIT_OK
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _finish(*_args, **_kwargs):
    sched.set_control_outcome("succeeded")
    return sched.EXIT_OK


def test_control_payload_reports_wait_holder_and_hold_time(tmp_path, monkeypatch, capsys):
    """I220：等咗幾耐、邊班霸住、自己揸咗幾耐，要入到正式 run 記錄，唔使再翻 log。"""
    state_file = tmp_path / "hkjc_daily_state.json"
    monkeypatch.setattr(sched, "LOCK_WAIT_SECONDS", 20)
    monkeypatch.setattr(sched, "run_watch", _finish)
    held = _hold(state_file.with_suffix(".lock"), "prerace")
    timer = threading.Timer(1.6, held.close)
    timer.start()
    try:
        payload = _control_payload("watch", state_file, capsys)
    finally:
        timer.join()
        held.close()
    assert payload["status"] == "succeeded" and payload["exit_code"] == 0
    lock = payload["lock"]
    assert lock["acquired"] is True
    assert 1.0 < lock["waited_seconds"] < 20
    assert "prerace" in lock["holder_at_start"]
    assert lock["held_seconds"] >= 0


def test_control_payload_reports_who_blocked_a_skipped_run(tmp_path, monkeypatch, capsys):
    state_file = tmp_path / "hkjc_daily_state.json"
    monkeypatch.setattr(sched, "LOCK_WAIT_SECONDS", 0)
    monkeypatch.setattr(sched, "notify", lambda *a, **k: True)
    held = _hold(state_file.with_suffix(".lock"), "prerace")
    try:
        payload = _control_payload("lineup", state_file, capsys)
    finally:
        held.close()
    assert payload["status"] == "blocked" and payload["reason"] == "scheduler_locked"
    assert payload["consecutive_skips"] == 1
    lock = payload["lock"]
    assert lock["acquired"] is False and "held_seconds" not in lock
    assert "prerace" in lock["holder_at_start"] and "prerace" in lock["holder_at_end"]


def test_leftover_holder_file_is_not_blamed_when_nobody_held_the_lock(tmp_path, monkeypatch, capsys):
    state_file = tmp_path / "hkjc_daily_state.json"
    monkeypatch.setattr(sched, "run_watch", _finish)
    sched._write_holder(state_file.with_suffix(".lock"), "prerace")     # 上一班俾人強殺，冇清到
    lock = _control_payload("watch", state_file, capsys)["lock"]
    assert lock["acquired"] is True and "holder_at_start" not in lock


def test_failed_run_still_reports_how_long_it_held_the_lock(tmp_path, monkeypatch, capsys):
    state_file = tmp_path / "hkjc_daily_state.json"
    monkeypatch.setattr(sched, "notify", lambda *a, **k: True)
    def crash(*_args, **_kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(sched, "run_watch", crash)
    code = sched.main(["--mode", "watch", "--state-file", str(state_file), "--control-json"])
    payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert code == payload["exit_code"] == sched.EXIT_FAILED
    assert payload["status"] == "failed" and payload["reason"] == "RuntimeError: boom"
    assert payload["lock"]["held_seconds"] >= 0


def test_postrace_wait_counts_both_rounds(tmp_path, monkeypatch, capsys):
    state_file = tmp_path / "hkjc_daily_state.json"
    clock = [1000.0]
    monkeypatch.setattr(sched, "LOCK_WAIT_SECONDS", 900)
    monkeypatch.setattr(sched, "notify", lambda *a, **k: True)
    monkeypatch.setattr(sched.time, "monotonic", lambda: clock[0])
    def never(_lock, timeout):
        clock[0] += timeout
    monkeypatch.setattr(sched, "_acquire_lock", never)
    assert _control_payload("postrace", state_file, capsys)["lock"]["waited_seconds"] == 1800


def test_dashboard_publish_times_build_and_upload_separately(tmp_path, monkeypatch):
    monkeypatch.setenv("WC_DASHBOARD_PUBLICATION_LOCK_PATH", str(tmp_path / "publish.lock"))
    monkeypatch.setattr(sched, "build_dashboard_snapshot", lambda *a: tmp_path / "snapshot.json")
    monkeypatch.setattr(sched, "run_cmd", lambda *a, **k: (7, "upload failed"))
    sched._PRERACE_STEPS.clear()
    try:
        assert sched.publish_dashboard_meetings(tmp_path) == (7, "upload failed")
        assert [s["name"] for s in sched._PRERACE_STEPS] == ["dashboard_build", "dashboard_upload"]
    finally:
        sched._PRERACE_STEPS.clear()
