"""K221：Punters 補數通知經共用 notify_once（三態＋舊標記）。"""
import json
import sys
from pathlib import Path

import pytest

PUNTERS = Path(__file__).resolve().parents[1] / "punters"
sys.path.insert(0, str(PUNTERS))

import punters_backfill as backfill  # noqa: E402
import racing_telegram  # noqa: E402  —— punters_backfill 已經將 shared_racing/scripts 放入 sys.path

CONFIRMED = {"ok": True, "status": "sent", "sent_parts": 1, "total_parts": 1, "sent_targets": 1}


@pytest.fixture
def transport(tmp_path, monkeypatch):
    monkeypatch.setenv("WONGCHOI_CONTROL_STATE_ROOT", str(tmp_path / "control"))
    monkeypatch.setattr(backfill, "PROGRESS_FILE", tmp_path / "progress.json")
    sent, replies = [], []

    def send(text, **kw):
        sent.append(text)
        return replies.pop(0) if replies else dict(CONFIRMED)
    monkeypatch.setattr(racing_telegram, "send_message", send)
    return sent, replies


def test_milestone_sent_once(transport):
    sent, _ = transport
    assert backfill.report_progress(20, 100, 5, live=True) == "sent"
    assert backfill.report_progress(21, 100, 6, live=True) == "sent"     # 同一個 20% 唔再發
    assert len(sent) == 1 and "20%" in sent[0]
    assert backfill.report_progress(40, 100, 9, live=True) == "sent"
    assert len(sent) == 2


def test_milestone_disabled_is_retried(transport):
    """覆核甲 3 重現：通知停用，20% → 21%，第二次要補發，唔可以跳過。"""
    sent, replies = transport
    replies.append({"ok": True, "status": "disabled", "sent_parts": 0})
    assert backfill.report_progress(20, 100, 5, live=True) == "unsent"
    assert backfill.report_progress(21, 100, 6, live=True) == "sent"
    assert len(sent) == 2
    assert not backfill.PROGRESS_FILE.exists()                          # 唔再寫自己嘅標記


def test_milestone_timeout_pending_not_resent(transport):
    sent, replies = transport
    replies.append({"ok": False, "status": "request_failed", "error": "timed out"})
    assert backfill.report_progress(20, 100, 5, live=True) == "pending"
    assert backfill.report_progress(21, 100, 6, live=True) == "pending"
    assert len(sent) == 1
    assert [p["key"] for p in racing_telegram.pending_notices()] == ["punters-milestone:20"]


def test_milestone_legacy_marker_counts_as_sent(transport):
    sent, _ = transport
    backfill.PROGRESS_FILE.write_text(json.dumps({"last_milestone": 40}))
    assert backfill.report_progress(25, 100, 5, live=True) == "sent"
    assert backfill.report_progress(45, 100, 5, live=True) == "sent"
    assert sent == []
    assert backfill.report_progress(60, 100, 5, live=True) == "sent"
    assert len(sent) == 1


def test_below_first_milestone_or_dry_run_does_nothing(transport):
    sent, _ = transport
    assert backfill.report_progress(10, 100, 1, live=True) is None
    assert backfill.report_progress(50, 100, 1, live=False) is None
    assert sent == []


@pytest.mark.parametrize("reply, first, second, sends", [
    (dict(CONFIRMED), "sent", "sent", 1),
    ({"ok": False, "status": "rejected"}, "unsent", "sent", 2),
    ({"ok": False, "status": "partial_failure"}, "pending", "pending", 1),
])
def test_one_shot_notices_three_states(transport, reply, first, second, sends):
    sent, replies = transport
    replies.append(reply)
    key = f"punters-refused:{backfill.RUN_ID}"
    assert backfill.notify("🛑 停咗", key=key) == first
    assert backfill.notify("🛑 停咗", key=key) == second
    assert len(sent) == sends


def test_done_legacy_flag_counts_as_sent(transport):
    sent, _ = transport
    backfill.PROGRESS_FILE.write_text(json.dumps({"done_notified": True}))
    assert backfill.notify("✅ 完成", key=backfill.DONE_KEY,
                           legacy_sent=bool(backfill._progress_state().get("done_notified"))) == "sent"
    assert sent == [] and backfill._notice_status(backfill.DONE_KEY) == "sent"


def test_failed_milestone_attempted_once_per_run(monkeypatch):
    calls = []
    monkeypatch.setattr(backfill, 'notify', lambda *a, **kw: calls.append(kw['key']) or 'unsent')
    monkeypatch.setattr(backfill, '_progress_state', lambda: {})
    attempted = set()
    for done in range(200, 400):
        backfill.report_progress(done, 1000, done, live=True, attempted=attempted)
    assert calls == ['punters-milestone:20']
    backfill.report_progress(200, 1000, 1, live=True, attempted=set())
    assert len(calls) == 2
