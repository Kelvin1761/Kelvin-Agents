"""Daily diagnostics for the *same* production slot over successive days.

No SLO changes. A later production run can cover a missed warmup for the
customer and still leave a repeatable capacity problem in the 19:00 slot.
Only read local metadata and return bounded labels, never stderr or records.
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import job_freshness

_SKILLS = Path(__file__).resolve().parents[1] / "skills"
if str(_SKILLS) not in sys.path:
    sys.path.insert(0, str(_SKILLS))
from shared_wong_choi.registry import adapter_spec  # noqa: E402
from shared_wong_choi.schedule_policy import jobs_for  # noqa: E402

SYDNEY = ZoneInfo("Australia/Sydney")
WINDOW = 14


def _slot_catalog():
    """Use actual control-plane identities, including aliases and the installed AU midday job."""
    # Roles mapping to the same identity (e.g. a later production catch-up)
    # are one slot. Pollers and stand-alone logs have their own health checks.
    names = {
        "nba": {"warmup": "預熱", "production": "賽前", "final-refresh": "臨場更新",
                "health": "健康檢查", "postgame": "賽後"},
        "au": {"morning": "晨更", "midday": "午更", "evening": "翌日賽事"},
        "hkjc": {"watch": "賽期檢查", "prerace": "賽前", "postrace": "賽後"},
        "tennis": {"daily": "每日覆盤", "card": "補充"},
    }
    catalog = {key: {} for key in names}
    labels = {}
    for domain, titles in names.items():
        for job in jobs_for(domain):
            role = (job.freshness_role.value.replace("_", "-")
                    if (domain, job.mode) == ("nba", "pregame") else job.mode)
            if role not in titles:
                continue
            configured = tuple(t.strftime("%H:%M") for t in job.times)
            fixed = job_freshness.FIXED_MODE_SLOTS.get((job_freshness.Domain(domain), job.mode))
            if role == "final-refresh":
                slots = job_freshness.NBA_FINAL_REFRESH_SLOTS
            elif domain == "nba" and role in job_freshness.NBA_ROLE_SLOTS:
                slots = (job_freshness.NBA_ROLE_SLOTS[role],)
            else:
                slots = (fixed,) if fixed else configured
            entries = catalog[domain].setdefault(job.mode, {})
            for i, slot in enumerate(slots):
                entries[slot] = titles[role] + ("補核" if role == "postgame" and i else "")
                labels[domain, job.mode, slot] = role
    midday = job_freshness._midday_slot()
    if midday and midday not in catalog["au"]["morning"]:
        catalog["au"]["morning"][midday] = names["au"]["midday"]
        labels["au", "morning", midday] = "midday"
    return catalog, labels


SLOTS, _SLOT_JOBS = _slot_catalog()
STEP_NAMES = {
    "settlement_evidence": "結算證據", "market_ledger": "結算帳", "slips_shadow": "獨立對帳",
    "forward_tracker": "前向追蹤", "post_review": "覆盤", "field_health": "欄位檢查",
    "report_recovery": "補漏", "bet_tracking": "總板", "combo_roi": "組合統計", "dashboard": "網頁更新",
}


def _ts(val):
    ts = datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    if ts.tzinfo is None:
        raise ValueError("missing offset")
    return ts.timestamp()


def _read(path):
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError("expected object")
    return obj


def _slot(text):
    match = re.fullmatch(r"postgame-\d{8}-(\d{2})-(\d{2})", text)
    return ":".join(match.groups()) if match else text


def _hk_comparison(row):
    """The prediction can succeed even when the optional paired comparison fails."""
    if row.get("mode") != "prerace" or row.get("state") not in {"partial", "succeeded"}:
        return None
    candidates = []
    for item in row.get("operations") or ():
        if not isinstance(item, dict) or not isinstance(item.get("detail"), dict):
            continue
        payload = item["detail"].get("source_payload")
        if not isinstance(payload, dict):
            continue
        steps = payload.get("steps")
        if not isinstance(steps, list):
            continue
        candidates.extend(step for step in steps if isinstance(step, dict)
                          and step.get("name") == "scratched_shadow")
    if not candidates:
        return None
    if len(candidates) != 1:
        return "conflict"
    step = candidates[0]
    state, seconds = step.get("result"), step.get("seconds")
    if type(seconds) not in (int, float) or not 0 <= seconds < 86400:
        return "unverified"
    if state in ("complete", "failed", "timeout", "mismatch", "outside_window"):
        return state
    # Pre-instrumentation logs show only elapsed time, never infer a pass.
    return "budget" if state is None and seconds >= 899 else "unverified"


def _hk_comparison_check(groups, now):
    # A retry supersedes the same target and slot, never a separate slate.
    # Missing detail on a failed retry cannot borrow an older success.
    relevant = []
    for (mode, _), rows in groups.items():
        if mode != "prerace":
            continue
        recent = [r for r in rows if 0 <= now - r["start"] <= 48 * 3600]
        comparable = {r["target"] for r in recent
                      if r.get("comparison") not in (None, "outside_window")}
        for row in _daily_runs(recent):
            if row["target"] not in comparable or row.get("comparison") == "outside_window":
                continue
            value = row.get("comparison")
            if row["state"] == "ambiguous":
                value = "conflict"
            elif value is None:
                value = "failed" if row["state"] in ("failed", "error", "blocked") else "unverified"
            relevant.append({**row, "comparison": value})
    relevant.sort(key=lambda row: row["start"])
    if not relevant:
        return _metric("hkjc", "退出紀錄對照", "dormant", "最近未有適合對照嘅賽前分析",
                       code="comparison_wait")
    latest_states = {r["comparison"] for r in relevant if r["start"] == relevant[-1]["start"]}
    last = relevant[-1]["comparison"] if len(latest_states) == 1 else "conflict"
    meanings = {"timeout": "逾時未完成", "failed": "未能完成", "mismatch": "重播同原分析有差異",
                "budget": "用盡 15 分鐘，舊紀錄未能確認結果", "unverified": "未能確認結果",
                "complete": "完成並核對一致", "conflict": "紀錄重複或互相矛盾"}
    problems = sum(x["comparison"] in {"timeout", "failed", "mismatch", "budget", "conflict"} for x in relevant)
    state = "ok" if last == "complete" else ("dormant" if last == "unverified" else "warn")
    return _metric("hkjc", "退出紀錄對照", state,
                   f"最近一次{meanings[last]}，48 小時內 {len(relevant)} 次有 {problems} 次需核對",
                   code="comparison_" + last, samples=len(relevant), issues=problems)


def _runs(root, domain, now):
    groups = defaultdict(dict)
    today = datetime.fromtimestamp(now, SYDNEY).date()
    bad = 0
    for offset in range(-2, WINDOW + 2):
        target = (today - timedelta(days=offset)).isoformat()
        for mode, slots in SLOTS[domain].items():
            folder = root / "runs" / domain / target / mode
            for path in folder.glob("*/attempt-*.json"):
                slot = _slot(unquote(path.parent.name))
                if slot not in slots:
                    continue
                try:
                    if path.is_symlink() or path.parent.is_symlink():
                        raise ValueError("linked run")
                    row = _read(path)
                    attempt = re.fullmatch(r"attempt-([1-9]\d*)\.json", path.name)
                    if (not attempt or ("attempt" in row and (
                            type(row["attempt"]) is not int or row["attempt"] != int(attempt[1])))):
                        raise ValueError("wrong attempt identity")
                    if (row["domain"] != domain or row["mode"] != mode or row["target_date"] != target
                            or row["scheduled_slot"] != unquote(path.parent.name)):
                        raise ValueError("wrong run identity")
                    start = _ts(row["started_at"])
                    if not 0 <= now - start < WINDOW * 86400:
                        continue
                    end = _ts(row["completed_at"]) if row.get("completed_at") else None
                    state = str(row["state"])
                    if end and end > now:
                        end, state = None, "running"
                    if (not end and state != "running") or (end and end < start):
                        raise ValueError("invalid run interval")
                    duration = (end or now) - start
                    info = {"start": start, "seconds": duration, "target": target, "state": state,
                            "attempt_verified": "attempt" in row,
                            "lock": state == "blocked" and job_freshness._is_lock_blocked(row),
                            "timeout": any(isinstance(op, dict) and op.get("status") == "adapter_timeout"
                                           for op in row.get("operations") or [])}
                    if domain == "hkjc" and end:
                        info["comparison"] = _hk_comparison(row)
                except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    bad += 1
                    continue
                # Keep the closed attempts behind a retry for proof reconstruction.
                # Slot duration statistics below still use one observation per day.
                groups[mode, slot][path] = info
    return {key: sorted(v.values(), key=lambda r: r["start"]) for key, v in groups.items()}, bad


def _metric(domain, name, state, message, *, code, **counts):
    return {"domain": domain, "source": name, "status": state, "error": message,
            "model_input": False, "max_age_h": None, "age_h": None, "measurement": True,
            "active": None if state == "dormant" else True, "active_reason": "", "note": "",
            "fresh": state == "ok", "runtime": {"code": code, **counts}}


def _missed_daily_slot(domain, slot, latest, now):
    # HK runners are conditional on the fixture. The job registry separately
    # owns cold/missing jobs. This protects yesterday's green from healing a gap.
    if domain == "hkjc":
        return False
    hour, minute = map(int, slot.split(":"))
    local = datetime.fromtimestamp(now, SYDNEY)
    expected = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if local < expected + timedelta(hours=1):
        expected -= timedelta(days=1)
    return datetime.fromtimestamp(latest["start"], SYDNEY).date() < expected.date()


def _daily_runs(runs):
    """Use one latest attempt per target. Equal timestamps do not establish order."""
    by_day = {}
    for row in sorted(runs, key=lambda r: (r["start"], r["target"])):
        previous = by_day.get(row["target"])
        if previous and previous["start"] == row["start"]:
            row = {"target": row["target"], "start": row["start"], "state": "ambiguous",
                   "seconds": max(previous.get("seconds", 0), row.get("seconds", 0)),
                   "lock": False, "timeout": bool(previous.get("timeout") or row.get("timeout"))}
        by_day[row["target"]] = row
    return sorted(by_day.values(), key=lambda r: (r["start"], r["target"]))


def _slot_health(domain, mode, slot, runs, now):
    limit = adapter_spec(domain).run_timeout_seconds(mode)
    runs = _daily_runs(runs)
    latest = runs[-1]
    duration = latest["seconds"]
    name = f"{slot} {SLOTS[domain][mode][slot]}運行時間"
    locked = sum(r["lock"] for r in runs)
    stats = {"slot": slot, "seconds": round(duration), "limit": limit, "samples": len(runs),
             "locked": locked, "target": latest["target"]}
    if type(limit) not in (int, float) or not limit > 0:
        stats.pop("limit")
        return _metric(domain, name, "error", "未能核對排程時限", code="read_error", **stats)
    active = [r["seconds"] for r in runs if r["state"] in ("succeeded", "partial")]
    state = latest["state"]
    if state == "ambiguous":
        level, code, reason = "error", "ambiguous", "同一開始時間有多次紀錄，未能判定先後"
    elif state == "running" and duration >= limit:
        level, code, reason = "error", "overdue", "已過時限，仍未有完成紀錄"
    elif state == "running" and duration < .8 * limit:
        level, code, reason = "dormant", "running", "進行中，未確認結果"
    elif now - latest["start"] > 48 * 3600 or state == "dormant":
        level, code, reason = "dormant", "inactive", "近日未有可比較嘅同時段工作"
    elif (_missed_daily_slot(domain, slot, latest, now) and state == "succeeded"):
        level, code, reason = "warn", "missed", "上一輪之後未見新紀錄"
    elif latest["lock"]:
        level, code, reason = "warn", "locked", f"今次撞鎖跳過，近 {len(runs)} 次有 {locked} 次"
    elif latest.get("timeout"):
        level, code, reason = "error", "timeout", "超時停咗"
    elif state in ("failed", "error", "blocked"):
        level, code, reason = "error", "failed", "最後一次未成功"
    elif duration >= .8 * limit:
        level, code, reason = "warn", "near_limit", f"已用時限 {duration / limit:.0%}"
    elif state == "partial":
        level, code, reason = "warn", "partial", "只完成部分步驟"
    elif state != "succeeded":
        level, code, reason = "error", "unknown", "未能確認結果"
    elif len(active) >= 7 and min(active[-3:]) >= 300 and (
            statistics.median(active[-3:]) >= 1.5 * statistics.median(active[:-3])
            and statistics.median(active[-3:]) - statistics.median(active[:-3]) >= 300):
        prev = statistics.median(active[:-3])
        recent = statistics.median(active[-3:])
        stats.update(baseline_seconds=round(prev), recent_seconds=round(recent))
        level, code, reason = "warn", "slower", f"近三次中位數由 {prev/60:.0f} 增至 {recent/60:.0f} 分鐘"
    else:
        level, code, reason = "ok", "normal", "已完成"
    return _metric(domain, name, level, f"{latest['target']}　{reason}（{duration/60:.1f}／{limit/60:.0f} 分鐘）",
                   code=code, **stats)

_STAGES = set(STEP_NAMES) | {
    "reflector_archive", "settlement_freeze_artifacts", "settlement_record_evidence",
    "settlement_ledger_settle", "settlement_ledger_evaluate", "settlement_ledger_write_evaluation",
    "featured_shadow_settle", "sgm_edge_settle",
}
_STATES = {"matched", "incomplete", "different", "ok", "created", "duplicate", "failed", "skipped", "blocked", "unavailable",
           "valid", "not_recorded", "error", "settled", "disabled"}


def _logs_for_attempt(log_dir, start, end, day):
    # Do not use the last log on disk. Incremental postgame shares the same
    # name and lock. The full attempt may also wait before writing its log.
    dt = datetime.fromtimestamp(start, SYDNEY)
    local_day = datetime.fromtimestamp(end, SYDNEY).date()
    days = {dt.date(), local_day}
    for calendar in sorted(days):
        for p in sorted(Path(log_dir).glob(f"run-{calendar:%Y%m%d}-*-postgame.json")):
            # Reject unrelated files before reading. Local clocks only
            # narrow the search; timestamps with offsets establish identity.
            match = re.fullmatch(r"run-(\d{8}-\d{6})-postgame\.json", p.name)
            if not match or p.is_symlink():
                continue
            wall = datetime.strptime(match[1], "%Y%m%d-%H%M%S").replace(tzinfo=SYDNEY)
            if not any(start-2 <= wall.replace(fold=f).timestamp() <= end+1 for f in (0, 1)):
                continue
            obj = _read(p)
            if obj.get("target_date") != day or obj.get("mode") != "postgame" or not obj.get("steps"):
                continue
            stamp = _ts(obj.get("started_at"))
            if start-1 <= stamp <= end and any(s.get("step") in _STAGES - {"dashboard", "market_ledger"}
                                              for s in obj["steps"]):
                yield stamp, obj


def nba_failure_progress(manifest, log_dir=None):
    """Bounded, allowlisted facts for the existing incident bundle. No arbitrary text."""
    if (manifest.get("domain") != "nba" or manifest.get("mode") != "postgame"
            or _slot(str(manifest.get("scheduled_slot"))) not in SLOTS["nba"]["postgame"]):
        return None
    try:
        start, end = _ts(manifest["started_at"]), _ts(manifest["completed_at"])
        limit = adapter_spec("nba").run_timeout_seconds("postgame")
        day = manifest["target_date"]
        if not 0 < end - start <= 2 * limit or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return None
        logs = list(_logs_for_attempt(log_dir or _nba_logs(), start, end, day))
        if len(logs) != 1:
            return None
        prev, obj = logs[0]
        output = []
        for step in obj["steps"]:
            at = _ts(step["at"])
            if not prev <= at <= end:
                return None
            name, state = step.get("step"), step.get("status")
            if name in _STAGES:
                row = {"step": name, "status": state if state in _STATES else "other",
                       "gap_since_previous_s": round(at - prev, 1)}
                secs = step.get("elapsed_s")
                if type(secs) in (int, float) and 0 <= secs <= at - start + 1:
                    row["measured_s"] = round(secs, 1)
                output.append(row)
            prev = at
        if output:
            return {"limit_s": limit, "unobserved_tail_s": round(end - prev, 1),
                    "steps": output[-24:]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None
    return None


def _nba_logs():
    return job_freshness.SCHED / ".agents/skills/nba/nba_daily_auto/logs"


def _nba_seal(root, logs, live_root, day, at, *, tomorrow=False):
    """Audit one Sydney slate. A team can have no picks and still be covered."""
    name = "翌日賽前封存" if tomorrow else "今日賽前封存"

    def report(state, code, text, **facts):
        return _metric("nba", name, state, f"{day}　{text}", code=code, target=day, **facts)

    try:
        from nba.nba_daily_auto import nba_production_context, nba_production_health
        folder = Path(live_root) / (day + " NBA Analysis")
        evidence = nba_production_context.collect(day, root, logs, folder, at)
        if evidence["status"] != "context_available":
            return report("warn", "seal_context_missing", "未能將正式賽程、執行紀錄同封存逐份對上")
        info = nba_production_health.inspect(folder, day, at, run_context=evidence["run_context"])
        status = info["status"]
        if status == "zero_games":
            return report("dormant", "seal_no_games", "已確認當日冇賽事")
        if status == "covered":
            n = info["sealed_games"]
            return report("ok", "seal_covered", f"{n} 場賽前分析、名單同開賽時間都核實到", sealed=n)
        if info.get("reason") == "untrusted_starts":
            n, missing = info["sealed_games"], info["missing_starts"]
            return report("warn", "seal_start_unverified",
                          f"{n} 場已封存，有 {missing} 場開賽時間未能核實",
                          sealed=n, unverified=missing)
        if status == "missing":
            return report("error", "seal_missing", "有賽事但未見正式賽前封存")
        if status == "partial":
            return report("warn", "seal_partial", "只有部分賽事完成封存")
        return report("warn", "seal_unverified", "未能核實封存齊全，需核對名單、時間同檔案")
    except Exception:  # Keep unrelated postgame diagnostics, omit paths and payloads.
        return report("error", "seal_unreadable", "賽前封存檢查未能完成")


def _nba_seals(root, logs, groups, now, live_root):
    at = datetime.fromtimestamp(now, SYDNEY)
    day = at.date()
    rows = [_nba_seal(root, logs, live_root, day.isoformat(), at)]
    following = (day + timedelta(days=1)).isoformat()
    runs = [r for (mode, slot), batch in groups.items()
            if mode == "pregame" and slot == job_freshness.NBA_ROLE_SLOTS["production"] for r in batch if r["target"] == following]
    latest = _daily_runs(runs)[-1] if len(runs) > 1 else runs[0] if runs else None
    if latest and latest["state"] not in ("running", "ambiguous"):
        rows.append(_nba_seal(root, logs, live_root, following, at, tomorrow=True))
    return rows


def _nba_forward_receipt_state(step):
    """Interpret bounded tracker metadata, never arm content or decisions."""
    legacy = {"state": "legacy_unverified", "sync": "unverified", "board": "unverified", "registered": "unverified"}
    receipt = step.get("tracker_receipt")
    if not isinstance(receipt, dict) or type(receipt.get("version")) is not int or receipt["version"] != 1:
        return legacy
    keys = ("active_total", "active_checked", "active_deferred", "active_failed", "active_unknown",
            "stopped_total", "stopped_verified", "stopped_unverified", "registered_total",
            "registered_errors", "board_error_rows")
    if (any(type(receipt.get(k)) is not int or not 0 <= receipt[k] <= 10000 for k in keys)
            or receipt["active_total"] < 1
            or receipt["active_total"] != sum(receipt[k] for k in ("active_checked", "active_deferred", "active_failed", "active_unknown"))
            or receipt["stopped_total"] != receipt["stopped_verified"] + receipt["stopped_unverified"]
            or receipt["registered_errors"] > receipt["registered_total"]
            or type(receipt.get("board_published")) is not bool
            or receipt.get("registered_mode") != "deferred"
            or receipt.get("notifications") != "unverified"):
        return legacy
    problems = (receipt["active_failed"] or receipt["active_unknown"] or receipt["stopped_unverified"]
                or receipt["registered_errors"] or receipt["board_error_rows"] or not receipt["board_published"])
    deferred = receipt["active_deferred"] or receipt["registered_mode"] == "deferred"
    return {"state": "partial" if problems else "deferred" if deferred else "unverified",
            "sync": "partial" if problems else "checked",
            "board": ("published_with_errors" if receipt["board_error_rows"] else "published") if receipt["board_published"] else "failed",
            "registered": "deferred"}


def _review_health(root, runs, now):
    """Check a closed postgame day independently of the numeric delivery.

    Never make missing input look like a failed AI call. This diagnostic has
    no retry side effects and cannot change settlement, SLO or selection.
    """
    name = "每日 AI 覆盤"
    cutoff = datetime.fromtimestamp(now, SYDNEY)
    first = (cutoff.date() - timedelta(days=2)).isoformat()
    last = cutoff.date().isoformat()
    eligible = [r["target"] for r in runs
                if r["state"] not in ("dormant", "running")
                and 0 <= now - r["start"] < 48 * 3600 and first <= r["target"] <= last]
    if not eligible:
        return None
    rows = [_review_day(root, day, cutoff, name) for day in sorted(set(eligible), reverse=True)]
    # A later successful day does not heal a missing earlier summary.
    warnings = [item for item in rows if item["status"] in ("warn", "error")]
    if warnings:
        row = next((item for item in warnings if item["status"] == "error"), warnings[0])
        row["runtime"]["affected_days"] = len(warnings)
        row["error"] = "。".join(item["error"] for item in warnings)
        return row
    unresolved = [item for item in rows if item["status"] != "ok"
                  and item["runtime"]["code"] != "no_numeric_events"]
    if unresolved:
        row = unresolved[0]
        row["runtime"]["affected_days"] = len(unresolved)
        row["error"] = "。".join(item["error"] for item in unresolved)
        return row
    return rows[0]


def _review_day(root, day, cutoff, name):
    try:
        from missing_daily_review_audit import audit
        counts = audit(root / "reviews" / "nba", [day], now=cutoff)["counts"]
        ((code, count),) = counts.items()
        if count != 1:
            raise ValueError("review count")
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ImportError, OverflowError):
        return _metric("nba", name, "warn", f"{day}　未能查閱摘要狀態", code="review_read_error")
    labels = {
        "ai_missing": ("warn", "數字覆盤已核對，未見 AI 摘要"),
        "ai_ok": ("ok", "數字覆盤同 AI 摘要都有紀錄"),
        "ai_in_progress_or_locked": ("dormant", "有處理鎖，暫未能核實"),
        "ai_changing": ("dormant", "摘要更新中"),
        "ai_pending_recent": ("dormant", "等候補寫或覆核"),
        "ai_pending_old": ("warn", "等候補寫或覆核超過一小時"),
        "ai_older_than_numeric": ("warn", "摘要早過最近數字覆盤，需核實內容"),
        "ai_invalid": ("warn", "摘要格式、時間或日期未能核實"),
        "ai_unreadable": ("warn", "未能讀取摘要"),
        "numeric_recent": ("dormant", "數字覆盤啱啱產生，等候摘要"),
        "no_numeric_events": ("dormant", "未有可供核對嘅項目"),
    }
    if code.startswith("numeric_") and code != "numeric_recent":
        return _metric("nba", name, "dormant", f"{day}　數字覆盤未核實，暫未判斷摘要", code=code)
    level, state = labels.get(code, ("warn", "未能核實摘要狀態"))
    return _metric("nba", name, level, f"{day}　{state}", code=code)


def _featured_attempt(previous, obj, start, end):
    """Only a later, attributable receipt can repair an earlier failure."""
    rows = [s for s in obj["steps"] if s.get("step") in ("featured_coverage", "featured_postgame")]
    if not rows:
        return previous
    failure = next((s for s in rows if s.get("step") == "featured_postgame"
                    and s.get("status") in ("failed", "error", "blocked", "unavailable")), None)
    if failure is not None:
        return "render_failed" if failure.get("reason") == "render_failed" else "read_failed"
    coverage = [s for s in rows if s.get("step") == "featured_coverage"]
    if any(s.get("status") == "conflict" for s in coverage):
        return "conflict"
    fallback = previous if previous in ("read_failed", "render_failed", "conflict") else "unknown"
    if len(coverage) != 1:
        return fallback
    row = coverage[0]
    try:
        if any(not start - 1 <= _ts(s["at"]) <= end for s in rows):
            return fallback
    except (KeyError, TypeError, ValueError, OverflowError):
        return fallback
    rendered = [s for s in rows if s.get("step") == "featured_postgame"]
    if rendered and (len(rendered) != 1 or rendered[0].get("status") != "ok"):
        return fallback
    if previous == "render_failed" and not rendered:
        return previous
    count = row.get("observed")
    if type(count) is not int:
        return fallback
    if (row.get("status") == "observed" and count > 0 and row.get("reason") == "picks_seen"
            and row.get("coverage") in ("verified", "unverified")):
        return "observed" if row["coverage"] == "verified" else "observed_partial"
    if (row.get("status") == "zero_verified" and count == 0 and row.get("coverage") == "verified"
            and row.get("reason") in ("no_selections", "no_games")):
        return "zero_verified"
    return fallback


def _postgame(log_dir, root, runs, now):
    """One verified day. A dormant 15-min poll or an already-archived no-op cannot heal it."""
    name = "賽後步驟同交付"
    full = [r for r in runs if r["state"] not in ("dormant", "running") and now - r["start"] < 48 * 3600]
    if not full:
        return None
    day = max(r["target"] for r in full)
    active = [r for r in full if r["target"] == day]
    if not log_dir or not Path(log_dir).is_dir():
        return _metric("nba", name, "error", "未能讀取正式執行紀錄", code="missing_log")
    stamps = {}
    for r in active:
        matching = list(_logs_for_attempt(log_dir, r["start"], min(now, r["start"] + r["seconds"]), day))
        if len(matching) == 1:
            for stamp, obj in matching:
                stamps[stamp] = (obj, r["start"], min(now, r["start"] + r["seconds"]))
        elif matching:
            return _metric("nba", name, "error", "同時段有多份賽後紀錄，待核對", code="ambiguous")
    if not stamps:
        return _metric("nba", name, "error", "未有對應賽後步驟紀錄", code="missing_log")
    steps = {}
    featured = "legacy_unknown"
    for _, (obj, attempt_start, attempt_end) in sorted(stamps.items()):
        featured = _featured_attempt(featured, obj, attempt_start, attempt_end)
        # Older scripts only logged failed attempts in warnings. Don't expose the
        # original command or treat a later no-op as proof the check passed.
        slips_warning = any(isinstance(w, str) and w.startswith(("slips shadow:", "slips shadow skipped:"))
                            for w in (obj.get("warnings") or []))
        if slips_warning:
            steps["slips_shadow"] = {"status": "failed"}
        attempt_steps = set()
        for step in obj["steps"]:
            key = step.get("step")
            if key in STEP_NAMES and (key != "market_ledger" or step.get("action") == "settle"):
                if key in attempt_steps:
                    steps[key] = {"status": "duplicate_receipt"}
                    continue
                attempt_steps.add(key)
                if key == "slips_shadow" and slips_warning and step.get("status") == "matched":
                    continue  # A contradictory warning in this attempt cannot prove success.
                # Failures remain visible even if timing metadata is damaged.
                # A positive proof must belong to its actual attempt window.
                if key in ("forward_tracker", "slips_shadow", "market_ledger") and step.get("status") in ("ok", "matched"):
                    try:
                        at = _ts(step["at"])
                        if not attempt_start - 1 <= at <= attempt_end:
                            step = {**step, "status": "unverified"}
                    except (KeyError, TypeError, ValueError, OverflowError):
                        step = {**step, "status": "unverified"}
                steps[key] = step
    evidence = steps.get("settlement_evidence", {})
    duplicates = [STEP_NAMES[key] for key, row in steps.items() if row.get("status") == "duplicate_receipt"]
    if not duplicates and evidence.get("reason") == "no_prediction" and evidence.get("status") == "skipped":
        return _metric("nba", name, "dormant", "當日無預測，毋須結算", code="no_prediction")
    issues = [STEP_NAMES[k] for k, s in steps.items() if s.get("status") in
              ("failed", "error", "blocked", "unavailable") and k not in ("post_review", "bet_tracking", "slips_shadow")]
    issues.extend(label + "紀錄重複" for label in duplicates)
    if evidence.get("status") in ("created", "duplicate"):
        forward = steps.get("forward_tracker", {})
        if not forward:
            issues.append("前向追蹤沒有完成證據")
        elif forward.get("status") == "ok" and ("⚠" in str(forward.get("summary") or "")
                                                or _nba_forward_receipt_state(forward)["state"] == "partial"):
            issues.append("前向追蹤部分項目未完成")
        elif (forward.get("status") == "ok" and "tracker_receipt" in forward
              and _nba_forward_receipt_state(forward)["state"] == "legacy_unverified"):
            issues.append("前向追蹤回執格式未能核實")
        elif forward.get("status") not in ("ok", "failed", "error", "blocked", "unavailable"):
            issues.append("前向追蹤未能核實")
        out = root / "reviews" / "nba"
        try:
            review = _read(out / f"{day}.json")
            from missing_daily_review_audit import numeric_status
            state = numeric_status(review, day, datetime.fromtimestamp(now, SYDNEY))
            valid = (state == "numeric_ok" and (out / f"{day}.md").stat().st_size > 0)
        except (OSError, ValueError, KeyError, TypeError):
            valid = False
        if not valid:
            issues.append("覆盤未齊或未核對")
        try:
            board = _read(root / "roi_board.json")["domains"]
            current = all(board[k]["day"] == day or (board[k]["day"] > day and day in board[k]["days"])
                          for k in ("nba", "nba_featured"))
        except (OSError, ValueError, KeyError, TypeError):
            current = False
        if not current:
            issues.append("總板未齊")
        if (Path(log_dir).parent / "state" / f"dashboard_pending_{day}.json").exists():
            issues.append("網頁待更新")
    else:
        issues.append("結算未核實")
    featured_error = {"conflict": "精選紀錄有衝突", "read_failed": "精選紀錄讀取失敗",
                      "render_failed": "精選摘要未能生成"}.get(featured)
    if featured_error:
        issues.append(featured_error)
    primary = bool(issues)
    if featured == "unknown":
        issues.append("精選紀錄不足，未能確認有冇精選")
    elif featured == "observed_partial":
        issues.append("有精選紀錄，未能確認全日齊全")
    secondary = steps.get("slips_shadow")
    shadow_proof = "missing"
    if secondary:
        state = secondary.get("status")
        if state == "matched":
            values = (secondary.get("differences"), secondary.get("incomplete_reasons"))
            if all(type(v) is int and v == 0 for v in values):
                shadow_proof = "verified"
            elif all(type(v) is int and v >= 0 for v in values):
                shadow_proof = "incomplete"
                issues.append("獨立對帳結果不一致")
            else:
                shadow_proof = "missing"
        else:
            shadow_proof = "incomplete"
            detail = {"different": "獨立對帳有差異", "incomplete": "獨立對帳資料未齊",
                      "skipped": "獨立對帳跳過"}.get(state, "獨立對帳未完成")
            issues.append(detail)
    # Older/disabled shadow versions have no receipt. Do not invent failure,
    # and do not label the separate independent comparison as verified.
    market_proof = "verified" if steps.get("market_ledger", {}).get("status") == "ok" else "unverified"
    # Tracker catches per-arm and board-publication errors, so its enclosing
    # ok is evidence of the step returning, not proof that all arms succeeded.
    forward_step = steps.get("forward_tracker", {})
    forward_detail = (_nba_forward_receipt_state(forward_step) if forward_step.get("status") == "ok"
                      else {"state": "unverified", "sync": "unverified", "board": "unverified", "registered": "unverified"})
    if forward_step.get("status") == "ok" and "⚠" in str(forward_step.get("summary") or ""):
        forward_detail["state"] = "partial"
    forward_proof = forward_detail["state"]
    note = "；獨立對帳沒有完整證據" if shadow_proof == "missing" else ""
    if market_proof == "unverified":
        note += "；結算帳沒有完成證據"
    if featured == "legacy_unknown":
        note += "；未有精選紀錄核對資料"
    return _metric("nba", name, "error" if primary else "warn" if issues else "ok",
                   day + ("　待處理 " + "、".join(issues) if issues else "　已核對覆盤同總板") + note,
                   code="incomplete" if primary else "featured_unverified" if featured in ("unknown", "observed_partial") else
                        "shadow_unverified" if issues else
                        "verified_partial",
                   issues=len(issues), day=day,
                   forward_evidence=forward_proof, forward_sync=forward_detail["sync"],
                   forward_board=forward_detail["board"], forward_registered=forward_detail["registered"],
                   slips_evidence=shadow_proof, market_evidence=market_proof, featured_evidence=featured)


# Only slots already supervised by self_repair. Neither the label nor the diagnostic
# is copied from the daily report. The report merely identifies what to recheck.
def preventive_diagnostics(root, now):
    """Recheck repeated infrastructure symptoms against original manifests, not prose."""
    root = Path(root)
    path = root / "data_health" / "latest.json"
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 2_000_000:
        return []
    report = _read(path)
    day = datetime.fromtimestamp(now, SYDNEY).date().isoformat()
    if (report.get("scheduled_check") is not True or report.get("replay") or report.get("date") != day
            or not 0 <= now - _ts(report["generated_at"]) <= 6 * 3600):
        return []
    signals = set()
    for row in report.get("runtime_checks") or []:
        data = row.get("runtime") or {}
        if row.get("status") == "warn" and data.get("code") in {"locked", "slower", "near_limit"}:
            signals.add((row["domain"], data["slot"], data["target"], data["code"]))
    out = []
    for domain in SLOTS:
        if not any(key[0] == domain for key in signals):
            continue
        groups, bad = _runs(root, domain, now)
        if bad:
            continue
        for (mode, slot), runs in groups.items():
            role = _SLOT_JOBS.get((domain, mode, slot))
            if not role or now - runs[-1]["start"] > 36 * 3600:
                continue
            runs = _daily_runs(runs)
            if any(not r.get("attempt_verified") for r in runs[-max(job_freshness.LOCK_STARVATION_STREAK, 3):]):
                continue
            row = _slot_health(domain, mode, slot, runs, now)
            data = row["runtime"]
            code = data["code"]
            if (domain, slot, data["target"], code) not in signals:
                continue
            if code == "locked":
                k = job_freshness.LOCK_STARVATION_STREAK
                if len(runs) < k or not all(run["lock"] for run in runs[-k:]):
                    continue
                reason = f"同一時段連續至少 {k} 次撞鎖"
            else:
                if len(runs) < 3 or not all(run["state"] == "succeeded" for run in runs[-3:]):
                    continue
                if code == "near_limit" and not all(r["seconds"] >= .8 * data["limit"] for r in runs[-3:]):
                    continue
                reason = "連續三次接近時限" if code == "near_limit" else "近期運行時間持續增加"
            label = f"{domain}-wong-choi.{role}"
            if label not in job_freshness.REGISTRY:
                continue
            # Numeric operational evidence only. No untrusted text, names, paths, or inputs.
            summary = {k: data[k] for k in ("samples", "limit", "seconds", "locked",
                       "baseline_seconds", "recent_seconds") if k in data}
            summary["last_seconds"] = [round(r["seconds"]) for r in runs[-5:]]
            out.append({"label": label, "reason": slot + " " + reason, "timing": summary,
                        "at": datetime.fromtimestamp(now, SYDNEY).isoformat(),
                        "cause": {"label": label, "state": "preventive", "exit": None,
                                  "error": f"{slot}-{code}"}})
    return sorted(out, key=lambda row: (row["label"], row["cause"]["error"]))


def tennis_nights(now, *, directory=None):
    """The two night passes share a log with successful daytime work; verify them separately."""
    titles = {"21:00": "明日精選記錄", "23:00": "主精選"}
    path = Path(directory or job_freshness.TLOG) / "tennis_daily_schedule.log"
    local = datetime.fromtimestamp(now, SYDNEY)
    runs, active = {}, None
    try:
        for file in (path.with_suffix(".log.1"), path):
            if file != path and not file.exists():
                continue
            if file.is_symlink() or not file.is_file() or file.stat().st_size > 16 * 1024 * 1024:
                raise ValueError("no bounded activity log")
            with file.open(encoding="utf-8") as history:
                for line in history:
                    m = re.match(r"^\[([^\]]+)\] (.*)", line)
                    if not m:
                        continue
                    try:
                        stamp = _ts(m[1])
                    except (ValueError, OverflowError, OSError):
                        # Protect an attributable attempt, never invalidate the other night.
                        if active is not None and m[2].startswith(("Starting ", "Analysis complete.",
                                "WARNING:", "HEALTH_JSON ", "Dashboard deploy", "NIGHT ", "精選 ")):
                            active["bad"] = True
                        continue
                    if not 0 <= now - stamp <= 4 * 86400:
                        continue
                    date = datetime.fromtimestamp(stamp, SYDNEY).date()
                    msg = m[2]
                    start = re.fullmatch(r"Starting NIGHT (21:00|23:00) for (\d{4}-\d\d-\d\d)\. "
                                         r"run_source=launchd mode=night", msg)
                    busy = re.match(r"NIGHT (21:00|23:00): scheduler busy ", msg)
                    if start:
                        valid_target = start[2] == (date + timedelta(days=1)).isoformat()
                        active = {"slot": start[1], "start": stamp, "target": start[2],
                                  "analysed": False, "deployed": False, "done": False, "ended": False,
                                  "bad": not valid_target, "holds": 0, "sources": 0}
                        runs[start[1], date] = active
                    elif busy:
                        runs[busy[1], date] = {"busy": True, "start": stamp}
                    elif msg.startswith("Starting "):
                        active = None
                    elif active and stamp >= active["start"]:
                        slot = active["slot"]
                        if msg.startswith("Analysis complete. "):
                            active["analysed"] = True
                        elif msg.startswith("WARNING: ") and "source(s) failed:" in msg:
                            failure_count = re.match(r"WARNING: (\d+) source\(s\) failed:", msg)
                            failures = failure_count[1] if failure_count else "1"
                            held = re.findall(r"RankingIdentityHoldError: ranking identity holds: imported=\d+ held=(\d+)", msg)
                            if len(failures) > 8 or any(len(x) > 8 for x in held):
                                active["bad"] = True
                                continue
                            active["sources"] = max(active["sources"], int(failures))
                            active["holds"] = max(active["holds"], sum(map(int, held)))
                        elif msg.startswith("HEALTH_JSON "):
                            try:
                                report = json.loads(msg.partition(" ")[2])
                                if report["date"] != active["target"]:
                                    raise ValueError("wrong night")
                                quality = report.get("quality", {})
                                if not isinstance(quality, dict):
                                    raise ValueError("invalid night quality")
                                if "state" in quality or "predicted" not in quality:
                                    # Valid diagnostics contain counts, without any state tag.
                                    # Missing legacy fields are not evidence of full coverage.
                                    active["quality_missing"] = True
                                for key in ("predicted", "doubles", "started", "skipped_error",
                                            "missing_predictions", "conflicts", "conflict_examples", "serve_age_days", "missing_families"):
                                    if key in quality:
                                        value = quality[key]
                                        if type(value) is not int or not 0 <= value <= 10000000:
                                            raise ValueError("invalid night count")
                                        active[key] = value
                                for key in ("source_errors", "source_warnings", "analysed", "priced"):
                                    value = report.get(key)
                                    if value is not None:
                                        if type(value) is not int or not 0 <= value <= 10000000:
                                            raise ValueError("invalid health count")
                                        active["rows" if key == "analysed" else key] = value
                                if active.get("conflict_examples", 0) > active.get("source_warnings", 0):
                                    raise ValueError("identity examples exceed warnings")
                                active["sources"] = max(active["sources"], active.get("source_errors", 0))
                            except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
                                active["bad"] = True
                        elif msg.startswith("Dashboard deploy: "):
                            try:
                                deploy = json.loads(msg.partition(": ")[2])
                            except (ValueError, RecursionError):
                                deploy = None
                            if not isinstance(deploy, dict) or deploy.get("status") != "deployed":
                                active["bad"] = True
                            else:
                                active["deployed"] = True
                        elif msg.startswith((f"精選 {slot} failed:", f"NIGHT {slot}: analysis failed:",
                                             "Dashboard deploy failed:", "Dashboard deploy skipped")):
                            active["bad"] = True
                        elif msg.startswith(f"NIGHT {slot}: done,"):
                            active["ended"] = stamp
                            active["done"] = True
                            active = None
    except (OSError, KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return [_metric("tennis", f"{slot} {name}", "error", "未能核對晚間工作紀錄", code="night_unreadable")
                for slot, name in titles.items()]

    records = []
    for slot, title in titles.items():
        scheduled = local.replace(hour=int(slot[:2]), minute=0, second=0, microsecond=0)
        if local < scheduled or (local < scheduled + timedelta(hours=1) and (slot, local.date()) not in runs):
            scheduled -= timedelta(days=1)
        day = scheduled.date()
        r = runs.get((slot, day))
        meta = {"slot": slot, "target": (day + timedelta(days=1)).isoformat()}
        if not r:
            status, code, text = "error", "night_missed", "未見呢一輪開始"
        elif r.get("busy"):
            status, code, text = "error", "night_locked", "等鎖逾時，未能開始"
        elif not r["done"]:
            if now - r["start"] < 2 * 3600 and not r["bad"]:
                status, code, text = "dormant", "running", "進行中，未確認結果"
            else:
                status, code, text = "error", "night_unfinished", "未見有效完成紀錄"
        elif r["bad"] or not (r["analysed"] and r["deployed"]):
            status, code, text = "error", "night_partial", "分析、精選或網頁發佈未能核實"
        elif r.get("skipped_error") or r.get("missing_predictions"):
            status, code, text = "error", "night_missing", "已發佈，有賽前資料或預測缺漏"
        elif r["sources"] or r.get("source_warnings") or r.get("conflicts"):
            status, code, text = "warn", "night_source", "已發佈"
            if r.get("quality_missing"):
                text += "，未能核實分析覆蓋"
        elif r.get("quality_missing"):
            status, code, text = "warn", "night_unverified", "已發佈，未能核實分析覆蓋"
        else:
            status, code, text = "ok", "normal", "分析同網頁發佈有紀錄"
        if r and r.get("done"):
            meta.update(held=r["holds"], source_issues=r["sources"])
            labels = {"predicted": "場有預測", "doubles": "場雙打排除", "started": "場已開賽",
                      "skipped_error": "場因錯誤跳過", "missing_predictions": "場分析後缺預測",
                      "sources": "個資料來源有缺漏", "holds": "行排名待核對", "conflicts": "項低級別賽事身份衝突",
                      "missing_families": "類盤口停更", "serve_age_days": "日未更新發球資料"}
            for key, label in labels.items():
                if r.get(key):
                    text += f"，{r[key]} {label}"
            if r.get("conflict_examples"):
                meta["conflict_examples"] = r["conflict_examples"]
                text += f"，{r['source_warnings']} 項來源提示之中有 {r['conflict_examples']} 個身份衝突例子"
            elif r.get("source_warnings") and not any(r.get(k) for k in ("conflicts", "serve_age_days", "missing_families")):
                text += f"，{r['source_warnings']} 項來源提示待分類"
            meta.update({k: r[k] for k in (*labels, "source_warnings", "rows", "priced") if k in r})
        if r and r.get("ended"):
            meta["seconds"] = round(r["ended"] - r["start"])
        records.append(_metric("tennis", f"{slot} {title}", status, f"{day}　{text}", code=code, **meta))
    return records


def _missing_slots(domain, groups, now):
    """Spot a lost individual firing even if another slot keeps the same job fresh."""
    if not groups:
        return []
    lost = []
    for mode, slots in SLOTS[domain].items():
        for slot in slots:
            cohort = groups.get((mode, slot), ())
            # The scheduler writes a dormant manifest on a quiet day too. Never
            # declare the current run finished or assume a race should exist.
            if not cohort or now - cohort[-1]["start"] > 48 * 3600:
                lost.append(slot)
    return sorted(set(lost))


def check_slots(root, now, *, nba_logs=None, tennis_logs=None, nba_live_root=None):
    root = Path(root)
    findings = []
    for domain in SLOTS:
        try:
            groups, bad = _runs(root, domain, now)
            if not groups or bad:
                findings.append(_metric(domain, "排程紀錄", "error",
                    f"{bad} 份紀錄無法核實" if bad else "近兩星期未有可核實紀錄", code="unreadable"))
            else:
                findings.append(_metric(domain, "排程紀錄", "ok", "近期紀錄可讀", code="readable"))
            if not groups or bad:
                findings.append(_metric(domain, "固定時段覆蓋", "warn",
                    "部分排程紀錄未能核實，時段覆蓋未知", code="slot_unverified", unreadable=bad))
            else:
                missing = _missing_slots(domain, groups, now)
                findings.append(_metric(domain, "固定時段覆蓋", "warn" if missing else "ok",
                    "過去 48 小時未見排程紀錄 " + "、".join(missing) if missing else "各時段都有紀錄",
                    code="slot_missing" if missing else "slot_coverage", missing=len(missing)))
            for (mode, slot), runs in sorted(groups.items()):
                findings.append(_slot_health(domain, mode, slot, runs, now))
            if domain == "hkjc" and groups:
                findings.append(_hk_comparison_check(groups, now))
            if domain == "nba" and groups:
                findings.extend(_nba_seals(root, nba_logs or _nba_logs(), groups, now,
                                           nba_live_root or job_freshness.SCHED))
                closed = [r for (m, _), rs in groups.items() if m == "postgame" for r in rs]
                try:
                    post = _postgame(nba_logs or _nba_logs(), root, closed, now)
                except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
                    post = _metric("nba", "賽後步驟同交付", "error", "賽後步驟紀錄無法核實", code="unreadable")
                if post:
                    findings.append(post)
                summary = _review_health(root, closed, now)
                if summary:
                    findings.append(summary)
        except Exception as exc:  # Keep other domains visible if one local report is broken.
            findings = [row for row in findings if row["domain"] != domain]
            findings.append(_metric(domain, "排程紀錄", "error",
                                    "讀取排程紀錄失敗 " + type(exc).__name__, code="read_error"))
    findings.extend(tennis_nights(now, directory=tennis_logs))
    return findings
