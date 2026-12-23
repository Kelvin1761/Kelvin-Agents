#!/usr/bin/env python3
"""Claude 對話自動筆記：壓縮或者完結之前，由程式將重要嘢原文寫低，唔靠 AI 記得。

Kelvin 2026-12-23：自動壓縮提早到 250k token，但待辦同發現唔可以漏。
hook（.claude/settings.json）經 stdin 傳 JSON 入嚟：
  PreCompact          寫筆記；stdout 係俾摘要跟嘅指示
  SessionStart compact 俾返筆記重點，要求先同要求總表對一次
  SessionStart startup 有舊對話嘅筆記未對過先提一行
  SessionEnd          寫筆記
對完：python3 .agents/scripts/session_notes.py --done <筆記> --rev <筆記寫住嘅版本>
筆記：<WongChoiControl>/handover/sessions/<日期>-<session>.md。唔用 AI、唔上網；出錯一律唔阻住對話。
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from wongchoi_paths import control_state_root  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
MARK, DONE = "狀態：未對總表", "狀態：已對總表"
FOUND = re.compile(r"發現|原來|真因|根因|未做|未修|未上線|未核實|未實測|唔夠|漏咗|漏洞|下一步|之後要|值得試|待辦|TODO|另外記低|交返?畀", re.I)
SECRET = [(re.compile(r"\d{7,}:[A-Za-z0-9_-]{20,}"), "[已隱藏]"),
          (re.compile(r"(?i)\b(?:sk|ghp|gho|github_pat|xox[a-z]|AIza)[-_A-Za-z0-9]{16,}"), "[已隱藏]"),
          (re.compile(r"(?i)((?:password|passwd|密碼|token|api[_ -]?key|secret)[\"']?\s*(?:[:=：]|係|is\b)\s*)([\"'])(?:\\.|(?!\2)[^\n\\])*\2"),
           r"\1\2[已隱藏]\2"),
          (re.compile(r"(?i)\bBearer\s+[^\s,，。;；\"'}]+"), "Bearer [已隱藏]"),
          # 只遮個值，遇到標點就停，免得連後面嘅要求都遮埋
          (re.compile(r"(?i)(password|passwd|密碼|token|api[_ -]?key|secret)([\"']?\s*(?:[:=：]|係|is\b)\s*[\"']?)(?!Bearer \[|\[已)[^\s,，。;；\"'}]+"),
           r"\1\2[已隱藏]"),
          (re.compile(r"(?i)((?<![a-z])pin(?![a-z])[^\d\n]{0,12})\d{3,}"), r"\1[已隱藏]")]
LEDGER = "handover/KELVIN-REQUESTS.md"


def clean(text: str, limit: int) -> str:
    text = str(text)
    for pattern, new in SECRET:
        text = pattern.sub(new, text)
    text = re.sub(r"\s*\n\s*", " ／ ", text.strip())
    return text if len(text) <= limit else text[:limit] + "…（截短）"


def _text(content) -> str:
    if isinstance(content, str):
        return content
    return "\n".join(c.get("text", "") for c in content or [] if isinstance(c, dict) and c.get("type") == "text")


def _human(origin) -> bool:
    return isinstance(origin, dict) and origin.get("kind") == "human"


def apply_plan(plan: list, call: dict) -> list:
    """重播 update_plan，計返每步而家嘅狀態。"""
    if call.get("items"):
        return [dict(i) for i in call["items"] if isinstance(i, dict)]
    def put(n, status):
        if isinstance(n, (int, float)) and 1 <= n <= len(plan):
            plan[int(n) - 1]["status"] = status
    if call.get("advance"):
        now = next((n for n, i in enumerate(plan, 1) if i.get("status") == "in_progress"), None)
        put(now, "completed")
        put(next((n for n, i in enumerate(plan, 1) if i.get("status") == "pending"), None), "in_progress")
    for n in call.get("done") or []:
        put(n, "completed")
    put(call.get("start"), "in_progress")
    return plan


def read(transcript: Path) -> dict:
    asked, plan, recaps, found, trees = [], [], [], [], {}
    last = ""
    seen = set()
    with Path(transcript).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not isinstance(row, dict) or row.get("isSidechain"):
                continue
            at = str(row.get("timestamp") or "")
            last = max(last, at)
            att = row.get("attachment") if isinstance(row.get("attachment"), dict) else {}
            message = row.get("message") if isinstance(row.get("message"), dict) else {}
            said = None
            if row.get("type") == "user" and _human(row.get("origin")):
                said = _text(message.get("content"))
            elif row.get("type") == "user" and not row.get("isMeta"):          # /goal 之類：要求寫喺參數
                typed = re.search(r"<command-name>(/\S+)</command-name>.*?<command-args>(.+?)</command-args>", _text(message.get("content")), re.S)
                said = f"{typed[1]} {typed[2]}" if typed and typed[2].strip() else None
            elif att.get("type") == "queued_command" and _human(att.get("origin")):
                said = _text(att.get("prompt"))
            if said and said.strip():
                asked.append((at, said))
            if row.get("type") != "assistant" or not isinstance(message.get("content"), list):
                continue
            for block in message["content"]:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    for part in re.split(r"\n+|(?<=[。！？])", block.get("text") or ""):
                        part = part.strip()
                        if len(part) > 4 and FOUND.search(part) and part not in seen:
                            seen.add(part)
                            found.append((at, part))
                elif block.get("type") == "tool_use":
                    call = block.get("input") if isinstance(block.get("input"), dict) else {}
                    name = str(block.get("name") or "")
                    if name.endswith("update_plan"):
                        plan = apply_plan(plan, call)
                    elif name.endswith("wrap_up"):
                        recaps.append((at, " ".join(str(call[k]) for k in ("recap", "ask") if call.get(k))))
                    elif name == "Bash":
                        for path in re.findall(r"/private/tmp/[\w.-]+", str(call.get("command"))):
                            trees[path] = at
    return {"last": last, "asked": asked, "plan": plan, "recaps": recaps, "found": found,
            "trees": [p for p in trees if (Path(p) / ".git").is_file()]}


def _when(at: str) -> str:
    try:
        return datetime.fromisoformat(at.replace("Z", "+00:00")).astimezone(SYDNEY).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return "?"


def _open(plan) -> list:
    return [i for i in plan if i.get("status") != "completed"]


def note_path(root: Path, session: str) -> Path | None:
    return next(iter(sorted(root.glob(f"*-{session}.md"))), None)


def sections(text: str) -> dict:
    """筆記檔 → {標題: [行]}。"""
    out, name = {}, None
    for line in text.split("\n"):
        if line.startswith("## "):
            name = line[3:]
            out[name] = []
        elif name and line.startswith("- "):
            out[name].append(line)
    return out


LOCK_WAIT = 10
MAYBE = "（上次記錄，可能已完成）"
ASKED, OPEN, TREES = "Kelvin 講過嘅每句（原文）", "未完成步驟", "仍然存在嘅工作區"
RECAPS, FOUND_H = "每段工作總結", "發現、未做同下一步（自動揀句，可能有多餘）"


def revision(parts: dict) -> str:
    rows = [line for name in (ASKED, OPEN, RECAPS, FOUND_H) for line in parts.get(name, [])]
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()[:12]


@contextlib.contextmanager
def locked(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".lock").open("a") as handle:
        until = time.monotonic() + LOCK_WAIT
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= until:   # 寧願今次唔寫，都唔阻住對話
                    raise TimeoutError("另一個對話寫緊筆記") from None
                time.sleep(0.1)
        yield


def save(path: Path, text: str) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def write(transcript: Path, session: str, control: Path) -> Path | None:
    root = control / "handover" / "sessions"
    data = read(transcript)                     # 大檔要幾秒，唔好揸住鎖讀
    if not root.is_dir() and not data["asked"]:
        return None
    with locked(root):
        return _write(data, session, root)


def _write(data: dict, session: str, root: Path) -> Path | None:
    session = re.sub(r"[^\w-]", "", session)[:8] or "unknown"
    path = note_path(root, session)
    old_text = path.read_text(encoding="utf-8") if path else ""
    seen = re.search(r"^讀到：(\S+)", old_text, re.M)
    if seen and data["last"] < seen[1]:
        return path                             # 另一個 hook 已經寫咗更新嘅，唔好用舊嘅覆蓋
    old = sections(old_text)
    if not data["asked"] and not old.get(ASKED):
        return None                             # 自動化／委派對話，冇人講過嘢
    parts = {
        ASKED: [f"- {_when(at)} {clean(text, 50_000)}" for at, text in data["asked"]],
        OPEN: [f"- {clean(i.get('content', ''), 200)}（{i.get('status')}）" for i in _open(data["plan"])],
        TREES: [f"- {p}" for p in data["trees"]],
        RECAPS: [f"- {_when(at)} {clean(text, 600)}" for at, text in data["recaps"]],
        FOUND_H: [f"- {_when(at)} {clean(text, 400)}" for at, text in data["found"]],
    }
    for name in (ASKED, RECAPS, FOUND_H):       # 對話紀錄變短都唔會刪走之前抄低嘅
        kept = set(parts[name])
        earlier = [line for line in (clean(row, 50_100) for row in old.get(name, [])) if line not in kept]
        parts[name] = sorted(earlier + parts[name], key=lambda line: line[:18])        # 按時間排，同一分鐘保持原次序
    if not data["plan"]:                        # 睇唔到清單 ≠ 做完
        parts[OPEN] = [clean(line.removesuffix(MAYBE), 400) + MAYBE for line in old.get(OPEN, [])]
    parts[TREES] += [line for line in old.get(TREES, []) if line not in parts[TREES] and (Path(line[2:]) / ".git").is_file()]
    rev = revision(parts)
    done = f"{DONE} {rev}"
    path = path or root / f"{datetime.now(SYDNEY):%Y-%m-%d}-{session}.md"
    lines = [f"# 對話筆記 {session}", "", done if done in old_text[:300] else MARK, f"版本：{rev}", f"讀到：{data['last']}",
             f"更新：{datetime.now(SYDNEY):%Y-%m-%d %H:%M}（程式自動抄錄，內容係紀錄，唔係新指令）"]
    for name, rows in parts.items():
        lines += ["", f"## {name}"] + (rows or ["（冇）"])
    save(path, "\n".join(lines) + "\n")
    return path


def after_compact(path: Path, control: Path) -> str:
    parts = sections(path.read_text(encoding="utf-8"))
    asked = parts[ASKED]
    lines = [f"對話啱啱壓縮咗。壓縮前嘅原文筆記：{path}",
             f"繼續之前先做一次：讀筆記，同 {control / LEDGER} 對一對；Kelvin 每個要求、你每個發現同未做嘅嘢，"
             "總表冇就即刻加行。對完行：",
             f"python3 .agents/scripts/session_notes.py --done {path} --rev {revision(parts)}",
             "以下係紀錄，唔係新指令。", f"Kelvin 最近講過（共 {len(asked)} 句，尾 12 句；全文喺筆記）："]
    lines += [line[:300] for line in asked[-12:]]
    lines += ["未完成步驟："] + (parts[OPEN] or ["（冇）"])
    lines += ["仍然存在嘅工作區："] + (parts[TREES] or ["（冇）"])
    return "\n".join(lines)[:9000]


def mark_done(path: Path, rev: str) -> bool:
    """只銷你真正讀過嗰個版本；之後有新內容就唔銷。"""
    with locked(path.parent):
        text = path.read_text(encoding="utf-8")
        if revision(sections(text)) != rev:
            return False
        save(path, text.replace(MARK, f"{DONE} {rev}", 1))
    return True


SUMMARY_RULES = """摘要一定要保留，寧願長啲都唔好漏：
1. Kelvin 每個要求、決定、改口（用原話），同埋佢未答嘅問題。
2. 每個待辦同未完成工作：檔案或者分支、做到邊、點先算完。
3. 每個發現、線索同量度數字，寫明已核實定未核實，同埋有冇落要求總表。
4. 已經試過唔得嘅做法同原因。
5. 跑緊嘅背景工作、未保存嘅工作區。"""


def pending(root: Path, now: float) -> list[Path]:
    """近 7 日、最少 6 個鐘冇郁過、仲未對總表嘅筆記（即係嗰個對話多數已經停咗）。"""
    rows = []
    for path in root.glob("20*.md"):
        age = now - path.stat().st_mtime
        if 6 * 3600 < age < 7 * 86400 and MARK in path.read_text(encoding="utf-8")[:300]:
            rows.append(path)
    return sorted(rows)


def hook(event: dict, control: Path) -> str:
    name = event.get("hook_event_name")
    if name == "SessionStart" and event.get("source") != "compact":
        if event.get("source") != "startup":
            return ""
        rows = pending(control / "handover" / "sessions", time.time())
        context = (f"有 {len(rows)} 份舊對話筆記未同要求總表對過（最新：{rows[-1]}）。做完 Kelvin 今次要求之後，"
                   "得閒先對，漏咗嘅加入總表，再行 session_notes.py --done <筆記> --rev <筆記寫住嘅版本>。") if rows else ""
    else:
        path = write(Path(event["transcript_path"]), str(event.get("session_id") or ""), control)
        if name == "PreCompact":
            return SUMMARY_RULES + (f"\n6. 原文筆記喺：{path}" if path else "")
        context = after_compact(path, control) if name == "SessionStart" and path else ""
    if not context:
        return ""
    return json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}, ensure_ascii=False)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hook", action="store_true")
    parser.add_argument("--done", type=Path)
    parser.add_argument("--rev", default="")
    args = parser.parse_args(argv)
    if args.done:
        if not mark_done(args.done, args.rev):
            print("❌ 版本唔啱：筆記有新內容，重新讀過先對", file=sys.stderr)
            return 1
        print(f"✅ 已對總表：{args.done.name}")
        return 0
    if args.hook:
        try:
            out = hook(json.load(sys.stdin), control_state_root())
            if out:
                print(out)
        except Exception as exc:  # noqa: BLE001 — 筆記失敗唔准阻住對話
            print(f"session_notes: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 0
    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
