"""Small public read model for reviewed decisions and daily data health.

No ledger writes, prompts, source quotes, file paths, internal exceptions, chat
identity or private review payloads are embedded in this projection.
"""
from __future__ import annotations

import json
import math
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

_DOMAINS = ("au", "hkjc", "nba", "tennis")
_STATUS = ("ok", "unknown", "warning", "failed", "not_due", "no_events")
_CHECKS = ("sources", "field_alerts", "review", "domain_read", "field_profile", "midday_lock", "runtime")
_SYDNEY = ZoneInfo("Australia/Sydney")
_REPO = Path(__file__).resolve().parents[3]


def _object(path):
    try:
        obj = json.loads(path.read_bytes())
        return obj if isinstance(obj, dict) else {}
    except (ValueError, OSError):
        return {}


def _time(text):
    try:
        stamp = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        if stamp.utcoffset() is not None:
            return stamp
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _date(text):
    return text if isinstance(text, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", text) else None


def _count(n):
    return n if type(n) is int and 0 <= n <= 10**10 else None


def _n(values):
    return len(values) if isinstance(values, list) else None


def _public_title(value):
    if not isinstance(value, str) or re.search(
        r"(?i)https?://|(?:[A-Z]:)?[/\\](?:users|home|private|tmp|volumes|var)\b|"
        r"@\w+|(?:token|password|secret|bearer|api[_ -]?key)\b|\b[a-f0-9]{40,}\b", value
    ):
        return "研究建議"
    return " ".join(value.split())[:120] or "研究建議"


def _decisions(root, source):
    rows = source.dashboard_summary(root)
    result = {"status": "ok", "pending": [], "resolved": []}
    for state in ("pending", "resolved"):
        for row in rows[state]:
            if row.get("domain") not in _DOMAINS or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", row.get("id", "")):
                raise ValueError("invalid decision identity")
            item = {"domain": row["domain"], "title": _public_title(row.get("title")), "id": row["id"]}
            if state == "pending":
                selector = row["selector"]
                if not re.fullmatch(re.escape(row["id"]) + "-[0-9a-f]{16}", selector):
                    raise ValueError("invalid version")
                ev = row["evidence"]
                interval = ev["result"]["ci_pp"]
                if len(interval) != 2 or not all(type(x) in (float, int) and math.isfinite(x) for x in interval):
                    raise ValueError("invalid interval")
                item.update(selector=selector, judged_at=_date(ev["judged_at"]), ci_pp=interval,
                            days=_count(ev["progress"]["days"]), n=_count(ev["progress"]["n"]))
            else:
                stamp = _time(row.get("decided_at"))
                if row.get("action") not in ("yes", "no") or not stamp:
                    raise ValueError("invalid decision")
                item.update(action=row["action"], decided_at=stamp.astimezone(_SYDNEY).date().isoformat())
            result[state].append(item)
    result["resolved"] = result["resolved"][:12]
    return result


def _health(root, health, now):
    path = root / "learning" / "daily_data_health.json"
    report = _object(path)
    day = now.astimezone(_SYDNEY).date().isoformat()
    generated = _time(report.get("generated_at"))
    fresh = (report.get("version") == health.VERSION and report.get("date") == day
             and generated is not None and now - timedelta(hours=24) < generated <= now)
    if not fresh:
        # The first deploy may precede the first scheduled export. Read the same
        # source files without touching any state. Mark this fallback explicitly.
        report = health.build_report(root, now=now)
    system = report.get("system") or {}
    status = system.get("status")
    out = {"source": "daily" if fresh else "live_check", "date": _date(report.get("date")),
           "source_date": _date(system.get("source_date")), "domains": {},
           "system": status if status in _STATUS and system.get("source_date") == day else "unknown",
           "late_jobs": _n(system.get("stale_jobs")), "errors": _n(system.get("check_errors"))}
    for key in _DOMAINS:
        raw = (report.get("domains") or {}).get(key) or {}
        checks = []
        for row in raw.get("checks") or []:
            kind, state = row.get("id"), row.get("status")
            if kind not in _CHECKS:
                continue
            check = {"id": kind, "status": state if state in _STATUS else "unknown",
                     "date": _date(row.get("date")), "count": _count(row.get("count"))}
            if kind == "sources":
                check["issues"] = _n((row.get("details") or {}).get("issues"))
            if kind == "field_profile":
                details = row.get("details") or {}
                if key in ("au", "hkjc"):
                    check["gaps"] = _count(row.get("count"))
                ratio = (details.get("round") or {}).get("fill_rate")
                if key == "tennis" and type(ratio) in (float, int) and 0 <= ratio <= 1:
                    check["round_fill"] = ratio
            if kind == "runtime":
                details = row.get("details") or {}
                code = details.get("code")
                if code in ("locked", "timeout", "overdue", "partial", "near_limit", "slower", "failed",
                            "missing_log", "incomplete", "ambiguous", "unreadable", "read_error", "sectional", "missed", "hk_field", "hk_field_error",
                            "hk_live", "hk_live_unreadable",
                            "au_results", "au_benter", "au_benter_error", "au_review",
                            "ai_missing", "ai_pending_old", "ai_older_than_numeric", "ai_invalid",
                            "ai_unreadable", "review_read_error"):
                    check["code"] = code
                if code == "hk_live" and details.get("unverified_reason") in ("missing_readiness", "invalid_readiness"):
                    check["unverified_reason"] = details["unverified_reason"]
                if code in ("hk_field", "hk_live") and isinstance(details.get("races"), list):
                    check["races"] = sorted({n for n in details["races"] if type(n) is int and 1 <= n <= 14})
                if re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(details.get("slot") or "")):
                    check["slot"] = details["slot"]
                for field in ("seconds", "limit", "locked", "baseline_seconds", "recent_seconds", "issues",
                              "sealed", "pages", "moved", "missing_venues", "mismatched", "legacy", "unverified_segments",
                              "partial_races", "partial_missing_horses", "invalid_cells", "placeholder_impact",
                              "placeholder_unverified", "input_error", "horses",
                              "podiums", "pending", "pending_races", "pending_priced", "irregular", "finish_gaps",
                              "stale", "matched", "void", "unpaired", "missing_place", "settle_errors",
                              "expected", "missing_meetings"):
                    if _count(details.get(field)) is not None:
                        check[field] = details[field]
            if kind == "midday_lock":
                check["timed_out"] = row.get("reason") == "午更等鎖超時"
            checks.append(check)
        label = raw.get("status")
        if not checks or label not in _STATUS or (label == "ok" and out["system"] == "unknown"):
            label = "unknown"
        entry = {"status": label, "checks": checks}
        if raw.get("observation") and out["source_date"] == day:
            observation = health.source_observation(key, raw["observation"], now.astimezone(_SYDNEY).date())
            if observation:
                entry["observation"] = observation
        out["domains"][key] = entry
    return out


def _research(root, now):
    base = root / "learning"
    work_path = base / "research_update_status.json"
    work = _object(work_path)
    loop = _object(base / "research_loop.json")
    failed = _time(_object(base / "research_update_failure.json").get("at"))
    done = _time(work.get("completed_at"))
    started = _time(work.get("started_at"))
    stamp = _time(loop.get("as_of"))
    stage = loop.get("dev_screen") if isinstance(loop.get("dev_screen"), dict) else {}
    counts = stage.get("counts") if isinstance(stage.get("counts"), dict) else {}
    state = "unknown"
    if work.get("status") == "error" or (failed and (not done or failed > done)):
        state = "error"
    elif work.get("status") == "running":
        state = "running" if started and timedelta(0) <= now - started < timedelta(minutes=5) else "stale"
    elif work_path.exists() and (work.get("status") != "ok" or not done or done > now):
        state = "unknown"
    elif stamp and loop.get("research_only") is True:
        if not timedelta(0) <= now - stamp <= timedelta(hours=36):
            state = "stale"
        elif stage.get("status") == "invalid_input" or loop.get("approval_check") != "ok":
            state = "error"
        elif stage.get("status") == "blocked_no_verified_full_dev":
            state = "blocked"
        elif stage.get("status") == "empty":
            state = "empty"
        elif stage.get("status") == "missing_queue":
            state = "missing_queue"
    totals = {}
    if state in ("blocked", "empty") and "worklist" in stage:
        from research_counts import counts_for_display
        try:
            totals = {"intake": counts_for_display(stage)}
        except ValueError:
            state = "error"
            counts = {}
    # A past report can still be on disk while an update is in progress or failed.
    if state not in ("blocked", "empty"):
        stage = {"evaluated": 0} if state == "missing_queue" and _count(stage.get("evaluated")) == 0 else {}
        loop = counts = {}
    return {"status": state, **totals, "date": stamp.astimezone(_SYDNEY).date().isoformat() if stamp else None,
            "leads": _n(loop.get("leads")), "evaluated": _count(stage.get("evaluated")),
            "missing_evidence": _count(counts.get("blocked_full_dev_unverified")),
            "missing_adapter": _count(counts.get("blocked_no_dev_adapter")),
            "approved": _n(loop.get("approved_research"))}



def _kelvin(root, source):
    raw = source.summary(root)
    result = {"status": "error" if raw["errors"] else "ok", "errors": len(raw["errors"])}
    for group in ("pending", "later", "approved", "resolved"):
        result[group] = [{"n": r["n"], "digest12": r["digest12"],
                          **{k: r["item"][k] for k in ("kind", "domain", "title", "what", "gain", "risk", "recommend", "if_yes")},
                          **{k: r[k] for k in ("action", "decided_at", "shipped") if k in r}}
                         for r in raw[group]]
    return result

def export_center(root, *, now=None):
    shared = str(_REPO / ".agents/skills/shared_wong_choi")
    if shared not in sys.path:
        sys.path.insert(0, shared)
    import daily_data_health
    import learning_decisions
    import kelvin_decisions
    now = now or datetime.now(timezone.utc)
    result = {}
    for key, call in (("kelvin_decisions", lambda: _kelvin(root, kelvin_decisions)),
                      ("decisions", lambda: _decisions(root, learning_decisions)),
                      ("health", lambda: _health(root, daily_data_health, now)),
                      ("research", lambda: _research(root, now))):
        try:
            result[key] = call()
        except (OSError, TypeError, KeyError, ValueError, AttributeError, RuntimeError, OverflowError):
            result[key] = {"status": "unavailable"}
    return result
