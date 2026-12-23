import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / ".agents" / "scripts"))
import session_notes as sn  # noqa: E402

HUMAN = {"kind": "human"}


def tool(name, **inp):
    return {"type": "assistant", "timestamp": "2026-12-23T02:00:00Z",
            "message": {"content": [{"type": "tool_use", "name": name, "input": inp}]}}


def transcript(tmp_path, rows=None):
    rows = rows if rows is not None else [
        {"type": "user", "timestamp": "2026-12-23T01:00:00Z", "origin": HUMAN, "message": {"content": "先瘦身 forward"}},
        {"type": "user", "timestamp": "2026-12-23T01:01:00Z",
         "message": {"content": "<command-name>/goal</command-name> <command-args>四大模型做到好</command-args>"}},
        {"type": "user", "origin": {"kind": "task-notification"}, "message": {"content": "背景通知"}},
        {"type": "attachment", "timestamp": "2026-12-23T01:05:00Z",
         "attachment": {"type": "queued_command", "origin": HUMAN, "prompt": "中途加一句，token: abcdef123456"}},
        tool("mcp__ccd_turn__update_plan", items=[{"content": "步驟一", "status": "in_progress"},
                                                  {"content": "步驟二", "status": "pending"}, {"content": "步驟三", "status": "pending"}]),
        tool("mcp__ccd_turn__update_plan", advance=True),
        tool("mcp__ccd_turn__wrap_up", recap="第一批未上線。", ask="要唔要剷走？"),
        {"type": "assistant", "timestamp": "2026-12-23T03:00:00Z",
         "message": {"content": [{"type": "text", "text": "普通一句說話冇重點。發現測試寫死咗日期，下一步要掃一次。"}]}},
    ]
    path = tmp_path / "t.jsonl"
    path.write_text("壞行\n" + "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    return path


def event(path, name, **extra):
    return {"hook_event_name": name, "transcript_path": str(path), "session_id": "cc39e9ba-40be", **extra}


def test_note_keeps_every_human_message_open_step_and_discovery(tmp_path):
    out = sn.hook(event(transcript(tmp_path), "PreCompact", trigger="auto"), tmp_path)
    assert "每個待辦" in out and len(out) < 10_000
    note = next((tmp_path / "handover/sessions").glob("*.md")).read_text(encoding="utf-8")
    assert "/goal 四大模型做到好" in note
    assert "先瘦身 forward" in note and "中途加一句" in note and "背景通知" not in note
    assert "abcdef123456" not in note
    assert "步驟二（in_progress）" in note and "步驟三（pending）" in note and "步驟一" not in note
    assert "第一批未上線" in note and "要唔要剷走" in note
    assert "發現測試寫死咗日期" in note and "普通一句說話" not in note


def test_after_compaction_the_new_context_gets_the_note_and_must_reconcile(tmp_path):
    path = transcript(tmp_path)
    sn.hook(event(path, "PreCompact"), tmp_path)
    out = json.loads(sn.hook(event(path, "SessionStart", source="compact"), tmp_path))["hookSpecificOutput"]
    assert out["hookEventName"] == "SessionStart"
    assert "先瘦身 forward" in out["additionalContext"] and "KELVIN-REQUESTS.md" in out["additionalContext"]
    assert len(list((tmp_path / "handover/sessions").glob("*.md"))) == 1       # 同一對話只有一份


def test_startup_only_mentions_old_unreconciled_notes(tmp_path):
    start = event(tmp_path / "none", "SessionStart", source="startup")
    sn.hook(event(transcript(tmp_path), "SessionEnd"), tmp_path)
    note = next((tmp_path / "handover/sessions").glob("*.md"))
    assert sn.hook(start, tmp_path) == ""                                      # 仲郁緊嘅對話唔提
    old = note.stat().st_mtime - 7 * 3600
    os.utime(note, (old, old))
    assert "1 份舊對話筆記" in sn.hook(start, tmp_path)
    assert sn.main(["--done", str(note), "--rev", "舊版本"]) == 1             # 冇讀最新版唔准銷
    rev = re.search("版本：(\\w+)", note.read_text(encoding="utf-8"))[1]
    assert sn.main(["--done", str(note), "--rev", rev]) == 0
    sn.hook(event(transcript(tmp_path), "SessionEnd"), tmp_path)               # 冇新內容就保持已對
    os.utime(note, (old, old))
    assert sn.hook(start, tmp_path) == ""
    assert sn.hook(event(tmp_path / "none", "SessionStart", source="resume"), tmp_path) == ""


def test_secrets_are_hidden_without_losing_the_request():
    for text in ("PIN 1234", "我的PIN係1234", '{"password":"1234fake"}', "token is Bearer 1234fake", 'password="abc 1234"', '''password="abc'def 1234"''', r'password="abc\"1234 x"', "api key: 1234fake"):
        assert "1234" not in sn.clean(text, 999), text
    assert "取消發佈" in sn.clean("密碼：fake-pass，另外記得取消發佈", 999)
    assert sn.clean("每步 320000 token，pinned 2026", 999) == "每步 320000 token，pinned 2026"


def test_long_requests_and_earlier_messages_survive_a_shortened_transcript(tmp_path):
    long = "長要求" * 2000 + "尾段唔好漏"
    row = {"type": "user", "timestamp": "2026-12-23T01:00:00Z", "origin": HUMAN, "message": {"content": long}}
    sn.hook(event(transcript(tmp_path, [row]), "PreCompact"), tmp_path)
    sn.hook(event(transcript(tmp_path), "PreCompact"), tmp_path)
    out = sn.hook(event(transcript(tmp_path, []), "SessionStart", source="compact"), tmp_path)   # 壓縮後冇晒人話
    assert "長要求" in out and "步驟二" in out
    assert "尾段唔好漏" in next((tmp_path / "handover/sessions").glob("*.md")).read_text(encoding="utf-8")


def test_a_stuck_lock_gives_up_instead_of_holding_the_conversation(tmp_path, monkeypatch):
    path = transcript(tmp_path)
    sn.hook(event(path, "PreCompact"), tmp_path)
    monkeypatch.setattr(sn, "LOCK_WAIT", 0.2)
    with sn.locked(tmp_path / "handover/sessions"), pytest.raises(TimeoutError):
        sn.hook(event(path, "PreCompact"), tmp_path)


def test_a_late_writer_with_an_older_view_does_not_reopen_finished_steps(tmp_path):
    path = transcript(tmp_path)
    old = sn.read(path)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps({**tool("mcp__ccd_turn__update_plan", done=[1, 2, 3]), "timestamp": "2026-12-23T04:00:00Z"}) + "\n")
    note = sn.write(path, "cc39e9ba", tmp_path)
    before = note.read_text(encoding="utf-8")
    assert "步驟二" not in before
    sn._write(old, "cc39e9ba", note.parent)
    assert note.read_text(encoding="utf-8") == before
    newer = {"type": "user", "timestamp": "2026-12-23T05:00:00Z", "origin": HUMAN, "message": {"content": "新要求"}}
    path.write_text(json.dumps(newer, ensure_ascii=False) + "\n", encoding="utf-8")
    sn.write(path, "cc39e9ba", tmp_path)
    after = note.read_text(encoding="utf-8")
    assert "新要求" in after and "先瘦身 forward" in after


def test_automated_sessions_leave_no_note(tmp_path):
    path = transcript(tmp_path, [{"type": "user", "message": {"content": "自動任務"}}])
    sn.hook(event(path, "SessionEnd"), tmp_path)
    assert not (tmp_path / "handover").exists()


def test_a_failure_never_blocks_the_conversation(tmp_path):
    for stdin in ("not json", json.dumps(event(tmp_path / "missing.jsonl", "PreCompact"))):
        done = subprocess.run([sys.executable, str(ROOT / ".agents/scripts/session_notes.py"), "--hook"], input=stdin,
                              capture_output=True, encoding="utf-8", env={**os.environ, "WONGCHOI_CONTROL_STATE_ROOT": str(tmp_path)})
        assert done.returncode == 0 and done.stdout == ""


def test_hooks_are_wired_in_project_settings():
    hooks = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]
    for name in ("PreCompact", "SessionStart", "SessionEnd"):
        assert any("session_notes.py" in h["command"] for group in hooks[name] for h in group["hooks"]), name
