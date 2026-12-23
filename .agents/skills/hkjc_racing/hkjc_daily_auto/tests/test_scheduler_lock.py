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
