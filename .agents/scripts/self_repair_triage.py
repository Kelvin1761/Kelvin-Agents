#!/usr/bin/env python3
"""自動維修第二層：Hydrogen、Terra、Luna、agy Sonnet、Sonnet 按額度排序做唯讀診斷。

`self_repair.py --live --allow-llm-diagnosis` 見到唔識修嘅問題、寫咗診斷包之後，背景開呢個（每日最多一次，喺 origin/main 嘅
detached worktree 入面跑，等 AI 讀到最新 code）：
  1. **Hydrogen**（`codex_delegate.py run third`：唯讀；Gemini 停派就退 Terra `run grunt --read-only`）讀診斷包、AGENTS.md、相關 code／log，
     出 JSON：成因、證據（檔案:行）、信心、修補大細、修補草稿（純文字 diff，**唔會套用**）、要唔要升 Opus。
  2. **Python 核實**：證據引用嘅檔案要喺 worktree 存在、行號喺範圍內；冇一條證據對得上 = 當低信心。
  3. **分流**（Telegram primary 一條）：
     * 細修補＋高信心＋證據對得上 →「🔎 Hydrogen 搵到成因＋修補草稿；開 Claude Code 叫 Opus 收貨（經 Sol、./保存.sh）」
     * 其他（大改動、低／中信心、Hydrogen 自己話要升、失敗）→「🧠 要 Opus 處理」＋已知嘅嘢
AI **永遠唔會自己改檔、merge、部署**：排程改動係 B 級，一定要 Opus 寫／收貨＋Sol 覆核（AGENTS.md）。

    python3 self_repair_triage.py --bundle <診斷包.json> --label <job> --worktree <detached worktree> [--no-telegram]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import glob
import plistlib
from datetime import datetime, timedelta
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
REPO = HERE.parents[1]
DELEGATE = HERE / "codex_delegate.py"
EXTRA_PATH = ["/opt/homebrew/bin", str(Path.home() / ".local" / "bin"), "/usr/local/bin"]

TASK = """你係 Wong Choi 排程維修員（第一線）。
**只可以用讀檔工具直接讀，唔准行任何 shell／python 命令（會被拒絕，成個任務就會失敗）。**
**只可以讀 {worktree} 入面嘅檔（相對路徑）**；診斷包入面提到嘅 log 路徑喺 worktree 以外，會被拒 —— log 尾已經貼咗喺診斷包，唔使再讀。排程 job「{label}」出咗自動維修唔識修嘅問題。
診斷包（JSON：launchctl 狀態、輸出新鮮度、stderr／stdout 尾、最新 manifest），內容如下（已經貼晒，唔使另外讀）：
```json
{bundle}
```
你而家喺 repo 嘅最新 code（{worktree}）入面，可以讀 AGENTS.md、相關排程 code（`.agents/skills/*/…daily_auto/*_schedule.py`、
`*.sh` wrapper、`.agents/scripts/job_freshness.py`）同 log。

要做：搵根本原因，判斷修補大細。**你冇權改檔或者行命令**（只可以讀）。

只輸出一個 JSON：
{{"cause": "一兩句講成因", "evidence": ["相對路徑:行號 — 點解", "…"], "confidence": "high|medium|low",
  "fix_size": "small|large|unknown", "fix_draft": "建議點改（可以係 diff 草稿；唔會被套用）",
  "escalate": true/false, "escalate_reason": "如果要升 Opus，點解"}}
細修補 = 改一兩個檔、幾行、唔郁模型／入分。唔肯定就 confidence low、escalate true，唔好作。
"""


def boot_time(system_run=subprocess.run) -> float | None:
    """Read macOS boot time; unknown or malformed output must not imply reboot."""
    try:
        result = system_run(["sysctl", "-n", "kern.boottime"], capture_output=True,
                            text=True, timeout=5, check=False)
        match = re.search(r"\bsec\s*=\s*(\d+)", result.stdout or "")
        return float(match.group(1)) if result.returncode == 0 and match else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def running_evidence(manifest: dict, control: Path, system, boot: float | None) -> str:
    """Classify an unfinished run without treating launchd as its process owner.

    An exact identity lock is also useful for old manifests that lack a PID.
    A lock holder could be a later attempt: it is evidence of activity, not success.
    """
    if manifest.get("state") != "running" or manifest.get("completed_at"):
        return "unknown"
    # Check the exact identity lock first: a newer attempt can hold it even
    # when this manifest predates reboot. Activity is not evidence of success.
    key = manifest.get("idempotency_key")
    if isinstance(key, str) and key.startswith("wc:"):
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        if system.file_in_use(control / "locks" / f"{digest}.lock"):
            return "identity_lock_in_use"
    try:
        started = datetime.fromisoformat(manifest["started_at"].replace("Z", "+00:00"))
        if started.tzinfo is None:
            return "unknown"
        if boot is not None and started.timestamp() < boot:
            return "interrupted_by_reboot"
    except (KeyError, ValueError, TypeError, OverflowError):
        return "unknown"
    pid = manifest.get("pid")
    token = manifest.get("process_start_token")
    if (boot is not None and type(pid) is int and pid > 1 and isinstance(token, str) and token
            and system.pid_alive(pid) and system.process_start_token(pid) == token):
        return "pid_alive"
    return "unknown"


def _has_publication_rejected(obj) -> bool:
    if isinstance(obj, dict):
        if obj.get("publication_rejected"):
            return True
        reasons = obj.get("reasons")
        if isinstance(reasons, list) and any(r in {"publication_rejected", "hard_temporary"} for r in reasons):
            return True
        return any(_has_publication_rejected(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_publication_rejected(v) for v in obj)
    return False


def _has_retryable_defer_step(obj) -> bool:
    allowed_reasons = {"odds_missing", "display_issues", "retryable"}
    if isinstance(obj, dict):
        if obj.get("detail") == "下一次排程會接住做":
            reasons = obj.get("reasons")
            if reasons is None or (isinstance(reasons, list) and all(r in allowed_reasons for r in reasons)):
                return True
        return any(_has_retryable_defer_step(v) for v in obj.values())
    if isinstance(obj, list):
        return any(_has_retryable_defer_step(v) for v in obj)
    return False


def _manifest_mode(data: dict) -> str | None:
    mode = data.get("mode") or data.get("operation")
    if mode:
        return str(mode)
    ops = data.get("operations")
    if isinstance(ops, list) and ops and isinstance(ops[0], dict):
        op = ops[0].get("operation") or (ops[0].get("detail") or {}).get("mode")
        if op:
            return str(op)
    return None


def _manifest_day(data: dict, path: Path | None = None, root: Path | None = None) -> str | None:
    for key in ("target_date", "date", "run_date"):
        val = data.get(key)
        if isinstance(val, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
            return val
    for key in ("idempotency_key", "run_id"):
        val = data.get(key)
        if isinstance(val, str):
            m = re.search(r":(\d{4}-\d{2}-\d{2})(?::|$)", val)
            if m:
                return m.group(1)
    if path is not None and root is not None:
        try:
            first = path.relative_to(root).parts[0]
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", first):
                return first
        except (ValueError, IndexError):
            pass
    for key in ("completed_at", "started_at"):
        val = data.get(key)
        if isinstance(val, str) and re.match(r"\d{4}-\d{2}-\d{2}", val):
            return val[:10]
    return None


def known_cause(manifest: dict | None, stderr: str = "", stdout: str = "") -> tuple[str, str] | None:
    """Only classify evidence from the current run; ambiguous cases remain for review."""
    text = stderr + "\n" + stdout + "\n" + json.dumps(manifest or {}, ensure_ascii=False)
    if "storageQuotaExceeded" in text:
        return "kelvin", "Google Drive 儲存空間已滿，需要 Kelvin 處理帳戶容量"
    if re.search(r"\binvalid_grant\b|\bunauthorized_client\b|\bpayment_required\b", text, re.I):
        return "kelvin", "外部帳戶登入或付款需要 Kelvin 處理"
    match = re.search(r"(?:^|\n)(?:[^\n:]+:\s*)?(?:line \d+:\s*)?([^\s:]+):\s*command not found", text, re.I)
    if match:
        return "opus", f"環境缺工具：{match.group(1)}"
    data = manifest or {}
    if str(data.get("state") or data.get("status") or "").lower() == "partial":
        if _has_publication_rejected(data):
            return None
        if _has_retryable_defer_step(data):
            return "benign", "下一次排程會接住做"
    return None


def later_success(manifest: dict, runs_root: Path, manifest_path: Path | str | None = None) -> bool:
    """A later successful run in the same domain, day, and mode supersedes a partial run."""
    try:
        if _has_publication_rejected(manifest):
            return False
        domain = manifest.get("domain")
        if not isinstance(domain, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", domain):
            return False
        completed = manifest.get("completed_at")
        if not isinstance(completed, str) or not completed:
            return False
        mode = _manifest_mode(manifest)
        domain_root = runs_root / domain
        src_path = Path(manifest_path) if manifest_path else (
            Path(manifest["path"]) if isinstance(manifest.get("path"), str) else None
        )
        day = _manifest_day(manifest, src_path, domain_root)
        before = datetime.fromisoformat(completed.replace("Z", "+00:00")).timestamp()
        for path in domain_root.glob("*/*/*/attempt-*.json"):
            try:
                other = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(other, dict) or other.get("domain") != domain:
                    continue
                if day is not None and _manifest_day(other, path, domain_root) != day:
                    continue
                if mode is not None and _manifest_mode(other) != mode:
                    continue
                other_completed = other.get("completed_at")
                if not isinstance(other_completed, str) or not other_completed:
                    continue
                at = datetime.fromisoformat(other_completed.replace("Z", "+00:00")).timestamp()
                if (at > before and
                        str(other.get("state") or other.get("status") or "").lower() in {"ok", "success", "succeeded"}):
                    return True
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return False


def termination_benign(manifest: dict, plist: Path, patterns: list[str], now: float, max_age: float) -> bool:
    """Only defer a terminated run if a verifiable next calendar slot is near.

    Unknown schedules and repeated terminated slots are escalated conservatively.
    """
    if not any(re.search(r"SchedulerTerminated|SIGTERM", str(e), re.I) for e in manifest.get("errors", [])):
        return False
    try:
        spec = plistlib.loads(plist.read_bytes())
        calendars = spec.get("StartCalendarInterval")
        calendars = calendars if isinstance(calendars, list) else [calendars]
        if not calendars or any(not isinstance(c, dict) or not c for c in calendars):
            return False
        if any(set(c) - {"Minute", "Hour", "Weekday", "Day", "Month"} for c in calendars):
            return False
        t = datetime.fromtimestamp(now).astimezone().replace(second=0, microsecond=0) + timedelta(minutes=1)
        found = False
        for _ in range(int(float(max_age) * 60)):
            values = {"Minute": t.minute, "Hour": t.hour, "Weekday": (t.weekday() + 1) % 7,
                      "Day": t.day, "Month": t.month}
            if any(all((v == values[k] or (k == "Weekday" and v == 7 and values[k] == 0)) for k, v in c.items()) for c in calendars):
                found = True
                break
            t = (t + timedelta(minutes=1)).astimezone()
        if not found:
            return False
        start = datetime.fromisoformat(manifest["started_at"].replace("Z", "+00:00")).timestamp()
        slot = (manifest.get("target_date"), manifest.get("scheduled_slot"))
        if not all(slot):
            return False
        prior = []
        for pattern in patterns:
            for path in glob.iglob(pattern):
                try:
                    data = json.loads(Path(path).read_text(encoding="utf-8"))
                    ts = datetime.fromisoformat(data["started_at"].replace("Z", "+00:00")).timestamp()
                    key = (data.get("target_date"), data.get("scheduled_slot"))
                    if ts < start and all(key) and key != slot:
                        prior.append((ts, data))
                except (OSError, ValueError, TypeError, KeyError):
                    continue
        if prior:
            previous = max(prior, key=lambda row: row[0])[1]
            if any(re.search(r"SchedulerTerminated|SIGTERM", str(e), re.I) for e in previous.get("errors", [])):
                return False
        return True
    except (OSError, ValueError, TypeError, KeyError, plistlib.InvalidFileException, OverflowError):
        return False


def _env() -> dict:
    env = os.environ.copy()
    env["PATH"] = ":".join(EXTRA_PATH + [env.get("PATH", "")])
    return env


def _json_from(text: str) -> dict | None:
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    cand = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1] if "{" in text else ""
    try:
        out = json.loads(cand)
        return out if isinstance(out, dict) else None
    except ValueError:
        return None


def _sonnet_fallback(prompt: str, worktree: Path, timeout: int = 600) -> tuple[dict | None, str]:
    """用鎖定唯讀 Sonnet 做診斷。"""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return None, "pytest skip sonnet"
    try:
        sys.path.insert(0, str(REPO / ".agents" / "skills" / "shared_wong_choi"))
        import review_ai  # noqa: PLC0415
        text, err = review_ai._claude(prompt, "sonnet", timeout=min(timeout, 600), read_dirs=(worktree,))
        if err or not text:
            return None, err or "Sonnet 冇回覆"
        data = _json_from(text)
        return (data, "") if data else (None, "Sonnet 冇出合法 JSON")
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"


def ask_ai(label: str, bundle: Path, worktree: Path, timeout: int = 900) -> tuple[dict | None, str, str]:
    work = Path(tempfile.mkdtemp(prefix="sr_triage_"))
    try:
        # 診斷包直接貼入 brief：Gemini 喺 worktree 跑，讀唔到 worktree 以外嘅檔（2026-11-26 試跑撞到）
        text = Path(bundle).read_text(encoding="utf-8", errors="replace")
        brief = work / "brief.md"
        prompt_text = TASK.format(label=label, bundle=text, worktree=worktree)
        brief.write_text(prompt_text, encoding="utf-8")
        import codex_delegate
        roles = {"hydrogen": ("third", "Hydrogen", []),
                 "terra": ("analyze", "Terra", ["--provider", "codex", "--effort", "low"]),
                 "luna": ("quick", "Luna", ["--provider", "codex"]),
                 "agy_sonnet": ("agy_sonnet", "agy_sonnet", [])}
        errors = []
        for label_key in codex_delegate.automation_order(["hydrogen", "terra", "luna", "agy_sonnet", "sonnet"]):
            if label_key == "sonnet":
                data, err = _sonnet_fallback(prompt_text, worktree, timeout)
                if data:
                    return data, "", "Sonnet"
                errors.append(f"Sonnet: {err}")
                continue
            role, who, extra = roles[label_key]
            out = work / f"out_{role}.md"
            try:
                proc = subprocess.run([sys.executable, str(DELEGATE), "run", role, *extra, "--cd", str(worktree),
                                       "--prompt-file", str(brief), "--out", str(out), "--title", f"排程維修診斷 {label}（{who}）",
                                       "--reply-limit", "3000", "--timeout", str(timeout)],
                                      capture_output=True, text=True, encoding="utf-8", errors="replace",
                                      timeout=timeout + 180, env=_env())
                data = _json_from(out.read_text(encoding="utf-8")) if out.exists() else None
                if proc.returncode == 0 and data:
                    return data, "", who
                err = ((proc.stderr or "") + (proc.stdout or "")).strip()[-300:] or f"rc={proc.returncode}"
            except (OSError, subprocess.SubprocessError) as exc:
                err = f"{type(exc).__name__}: {exc}"
            errors.append(f"{who}: {err}")
        return None, "; ".join(errors)[-400:], ""
    except (OSError, subprocess.SubprocessError) as exc:
        return None, f"{type(exc).__name__}: {exc}", ""
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_evidence(evidence, worktree: Path) -> tuple[list[str], list[str]]:
    """→ (對得上, 對唔上)。「路徑:行號」要喺 worktree 存在、行號喺檔案範圍入面。"""
    ok, bad = [], []
    for e in evidence if isinstance(evidence, list) else []:
        m = re.match(r"\s*([^\s:]+):(\d+)", str(e))
        if not m:
            bad.append(str(e))
            continue
        path = (worktree / m.group(1)).resolve()
        try:
            inside = path.is_relative_to(worktree.resolve())
            lines = len(path.read_text(encoding="utf-8", errors="replace").splitlines()) if inside and path.is_file() else 0
        except OSError:
            lines = 0
        (ok if 0 < int(m.group(2)) <= lines else bad).append(str(e))
    return ok, bad


def route(data: dict | None, ok_ev: list[str], bad_ev: list[str] | None = None) -> str:
    """→ "opus_review"（Hydrogen 有草稿，Opus 收貨）或者 "opus_handle"（升 Opus 處理）。
    要**全部**證據都核實到（Sol：一條真證據唔可以替捏造嘅成因過關）。"""
    bad_ev = bad_ev or []
    if not data:
        return "opus_handle"
    if (data.get("fix_size") == "small" and data.get("confidence") == "high" and ok_ev and not bad_ev
            and not data.get("escalate") and str(data.get("fix_draft") or "").strip()):
        return "opus_review"
    return "opus_handle"


def _clean(text, n: int = 200) -> str:
    """AI 文字入 Telegram：剷網址、限長度（防注入文字原樣轉發）。"""
    t = re.sub(r"https?://\S+|www\.\S+", "〔網址已刪〕", str(text or ""))
    return t if len(t) <= n else t[: n - 1] + "…"


def message(label: str, data: dict | None, err: str, who: str, ok_ev: list[str], bad_ev: list[str],
            decision: str, out_md: Path) -> str:
    if not data:
        return (f"🧠 排程 {label}：Hydrogen／Terra 診斷失敗（{_clean(err, 120)}），要 Opus 處理。\n診斷包同 log：{out_md.parent}")
    head = ("🔎 排程 {l}：{w} 搵到成因＋修補草稿，請開 Claude Code 叫 Opus 收貨（經 Sol 覆核、./保存.sh）"
            if decision == "opus_review" else "🧠 排程 {l}：要 Opus 處理（{w} 已初步診斷）").format(l=label, w=who)
    lines = [head, f"成因：{_clean(data.get('cause'))}",
             f"信心：{data.get('confidence')}・修補：{data.get('fix_size')}・證據對得上 {len(ok_ev)}／{len(ok_ev) + len(bad_ev)}"]
    if data.get("escalate_reason") and decision == "opus_handle":
        lines.append(f"升級原因：{_clean(data.get('escalate_reason'))}")
    lines.append(f"全文：{out_md}")
    return "\n".join(lines)


def render_md(label: str, data: dict | None, err: str, who: str, ok_ev, bad_ev, decision: str) -> str:
    L = [f"# 排程維修診斷：{label}（{who or '—'}）", "", f"分流：**{decision}**", ""]
    if not data:
        return "\n".join(L + [f"診斷失敗：{err}"]) + "\n"
    L += [f"**成因**：{data.get('cause')}", "", f"信心 {data.get('confidence')}；修補 {data.get('fix_size')}", "", "**證據**："]
    L += [f"- ✅ {e}" for e in ok_ev] + [f"- ❓（檔案／行號對唔上）{e}" for e in bad_ev]
    L += ["", "**修補草稿（未套用）**：", "", "```", str(data.get("fix_draft") or "—"), "```"]
    if data.get("escalate_reason"):
        L += ["", f"**升級原因**：{data.get('escalate_reason')}"]
    return "\n".join(L) + "\n"


def worktree_lock_path(wt: Path) -> Path:
    """逐棵診斷 worktree 嘅鎖（放喺 worktree 外面）：triage 用緊就揸住，清理要攞到先刪。"""
    wt = Path(wt)
    return wt.parent / f".{wt.name}.lock"


def worktree_owner_path(wt: Path) -> Path:
    """self_repair 開樹成功後喺樹外寫低嘅 ownership 紀錄；冇呢個檔嘅樹一律只報唔刪。"""
    wt = Path(wt)
    return wt.parent / f".{wt.name}.owner.json"


TOKEN_NAME = "wongchoi-self-repair-token"


def _admin_dir(wt: Path) -> Path | None:
    """worktree 喺主 repo `.git/worktrees/<id>` 嘅管理目錄；樹一剷，呢個目錄連 token 一齊冇。"""
    try:
        gitfile = (Path(wt) / ".git").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not gitfile.startswith("gitdir:"):
        return None
    admin = Path(gitfile.split(":", 1)[1].strip())
    if not admin.is_absolute():
        admin = (Path(wt) / admin).resolve()
    return admin if admin.is_dir() else None


def write_owner_record(wt: Path, label: str, now: float) -> None:
    """開樹成功後：喺 git 管理目錄寫隨機 token，樹外原子寫 ownership 紀錄（同一 token）。

    同名重開嘅新樹有新管理目錄、冇 token，舊紀錄對唔上 → 唔刪。
    """
    import os
    import secrets
    admin = _admin_dir(wt)
    if admin is None:
        raise OSError(f"cannot find git admin dir for {wt}")
    token = secrets.token_hex(16)
    (admin / TOKEN_NAME).write_text(token, encoding="utf-8")
    target = worktree_owner_path(wt)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps({"created_by": "self_repair", "label": label, "created_at": now, "token": token}),
                   encoding="utf-8")
    os.replace(tmp, target)


def owner_matches(wt: Path) -> bool:
    try:
        rec = json.loads(worktree_owner_path(wt).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    admin = _admin_dir(wt)
    if not (isinstance(rec, dict) and rec.get("created_by") == "self_repair" and rec.get("token") and admin):
        return False
    try:
        return (admin / TOKEN_NAME).read_text(encoding="utf-8").strip() == rec["token"]
    except OSError:
        return False


def removable_self_repair_worktree(wt: Path) -> str | None:
    """→ None = 可以刪；否則係唔刪嘅原因。

    只接受 `<repo>/.claude/worktrees/self-repair-*`、唔係 symlink、git 有登記而且係 detached
    （self_repair 一律用 `worktree add --detach` 開）。掛住 branch 嘅一律唔郁 —— 可能係人哋嘅工作。
    """
    wt = Path(wt)
    if not (wt.name.startswith("self-repair-") and wt.parent.name == "worktrees"
            and wt.parent.parent.name == ".claude"):
        return "not_self_repair_path"
    if wt.is_symlink() or not wt.is_dir():
        return "absent_or_symlink"
    if not owner_matches(wt):
        return "no_matching_owner_record"
    repo = wt.parent.parent.parent
    try:
        proc = subprocess.run(["git", "-C", str(repo), "worktree", "list", "--porcelain"],
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"git_list_failed:{type(exc).__name__}"
    if proc.returncode != 0:
        return "git_list_failed"
    target = str(wt.resolve())
    for block in proc.stdout.split("\n\n"):
        lines = block.strip().splitlines()
        if lines and lines[0] == f"worktree {target}":
            return None if "detached" in lines else "not_detached"
    return "not_registered"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--worktree", required=True)
    ap.add_argument("--no-telegram", action="store_true")
    a = ap.parse_args(argv)
    bundle, wt = Path(a.bundle), Path(a.worktree)
    # A triage invocation is also an observation; the regular sweep handles quiet periods.
    sys.path.insert(0, str(REPO / ".agents/skills/shared_wong_choi"))
    import self_repair_worker
    import job_freshness
    try:
        observation = json.loads(bundle.read_text(encoding="utf-8"))
        def notify_regression(text):
            if a.no_telegram:
                return False
            sys.path.insert(0, str(REPO / ".agents/skills/shared_racing/scripts"))
            import racing_telegram
            return racing_telegram.send_message(text, audience="primary")
        self_repair_worker.verify_saved(bundle.parent.parent.parent, [observation], job_freshness.check,
                                        notify_regression, allow_completion=False)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"post-save verification failed: {exc}", file=sys.stderr)
    import fcntl
    try:
        lock = worktree_lock_path(wt).open("a")
    except OSError:
        print(f"{a.label}: cannot open worktree lock → skip", file=sys.stderr)
        return 2
    fcntl.flock(lock.fileno(), fcntl.LOCK_EX)        # 揸住到用完；self_repair 舊樹清理攞唔到就唔刪
    if not wt.is_dir():                              # 等鎖期間畀清理剷咗 → 唔好喺一棵唔存在嘅樹度診斷
        print(f"{a.label}: worktree gone while waiting for lock → skip", file=sys.stderr)
        lock.close()
        return 2
    data, err, who = ask_ai(a.label, bundle, wt)
    ok_ev, bad_ev = check_evidence((data or {}).get("evidence"), wt)
    # 唔喺度刪樹：AI worker timeout 後未必全部退出。舊樹由 self_repair 過期清理（要攞到同一把鎖＋ownership）。
    lock.close()
    decision = route(data, ok_ev, bad_ev)
    out_md = bundle.with_suffix(".diagnosis.md")
    out_md.write_text(render_md(a.label, data, err, who, ok_ev, bad_ev, decision), encoding="utf-8")
    (bundle.with_suffix(".triage.json")).write_text(json.dumps(
        {"label": a.label, "decision": decision, "checked_by": who or None, "ai": data, "error": err or None,
         "evidence_ok": ok_ev, "evidence_bad": bad_ev}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{a.label}: {decision} → {out_md}")
    if not a.no_telegram:
        sys.path.insert(0, str(REPO / ".agents/skills/shared_racing/scripts"))
        import racing_telegram
        racing_telegram.send_message(message(a.label, data, err, who, ok_ev, bad_ev, decision, out_md), audience="primary")
    return 0


if __name__ == "__main__":
    sys.exit(main())
