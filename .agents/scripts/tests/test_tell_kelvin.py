import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tell_kelvin as tk  # noqa: E402


@pytest.fixture
def log(tmp_path, monkeypatch):
    path = tmp_path / "control" / "telegram_log.jsonl"
    monkeypatch.setattr(tk, "log_path", lambda: path)
    return path


def test_tell_sends_primary_and_keeps_a_record(log):
    seen = []
    result = tk.tell("講咗", "codex", send=lambda text, audience: seen.append((text, audience)) or {"ok": True, "status": "sent"})
    assert result["ok"] and seen == [("講咗", "primary")]
    row = json.loads(log.read_text())
    assert (row["text"], row["by"], row["ok"]) == ("講咗", "codex", True) and row["at"].endswith(("+11:00", "+10:00"))


def test_failed_send_is_recorded_and_log_failure_does_not_hide_the_send(log, monkeypatch, capsys):
    tk.tell("唔得", "claude", send=lambda *a, **k: {"ok": False, "status": "failed"})
    assert tk.recent(5)[0]["ok"] is False
    monkeypatch.setattr(tk, "log_path", lambda: log / "blocked")
    assert tk.tell("得", "claude", send=lambda *a, **k: {"ok": True, "status": "sent"})["ok"]
    assert "留底失敗" in capsys.readouterr().err


def test_recent_skips_broken_lines_and_empty_message_is_refused(log, monkeypatch, capsys):
    log.parent.mkdir(parents=True)
    log.write_text('{"text":"一"}\n壞\n{"text":"二"}\n', encoding="utf-8")
    assert [r["text"] for r in tk.recent(1)] == ["二"]
    assert tk.main(["--recent", "5"]) == 0 and "一" in capsys.readouterr().out
    monkeypatch.setattr(sys, "stdin", io.StringIO("  "))
    with pytest.raises(SystemExit):
        tk.main([])


def test_disabled_channel_is_not_reported_as_sent(log):
    assert tk.tell("x", "claude", send=lambda *a, **k: {"ok": True, "status": "disabled"})["ok"] is False
    assert json.loads(log.read_text())["ok"] is False
