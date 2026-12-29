#!/usr/bin/env python3
"""改善空間清單（Kelvin 2026-11-26：「唔好假設已經係最好」—— 網球被講「試晒」，但其實好多輸入欄好耐冇填）。

每週（`review_ai.weekly` 之前自動跑；亦可以人手跑）將「仲有咩可以改善」擺晒出嚟，唔靠任何一個 agent 記得謙虛：
  1. **輸入欄缺口**（四個 domain）：最新一週填充率 < 80%、或者證據弱率 > 50%、或者同 8 週前比跌咗 ≥ 20pp 嘅欄。
     賽馬讀 `<資料根>/<AU|HKJC>_Field_Health.jsonl`；NBA／網球讀 `field_health_sports.weekly_table`。
     0% 嘅欄照當缺口；只有 `resources/known_retired_fields.json` 列明（原因＋實驗）嘅刻意停用欄先隱藏。
  2. **觀察中嘅假設**（`learning/hypotheses.jsonl` state = watching）。
  3. **舊 REJECT**：`docs/experiments/INDEX.md` 入面 60 日以前判 REJECT 嘅記錄（按 domain 分）—— 只係嗰個做法喺嗰批數據唔得，
     樣本多咗／資料來源變咗就值得重評（重評要新登記、新數據，唔准用舊數據救）。60 日內 INDEX 有一行假設欄寫
     「重評 EXP-…」，嗰啲 EXP 就唔再列（重評記錄本身 60 日後如果仍係 REJECT 會再出現）。
輸出 `<WongChoiControl>/learning/gap_report.json`。每週 Opus 總結一定要由呢度揀最少 3 項「下一步可以做」。

    python3 gap_report.py [--today YYYY-MM-DD]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RACING = REPO / ".agents" / "skills" / "shared_racing" / "scripts"
for _p in (str(HERE), str(RACING), str(REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

LOW_FILL, HIGH_WEAK, DROP = 0.80, 0.50, 0.20
OLD_REJECT_DAYS = 60
MAX_PER_DOMAIN = 15

# 延遲補數欄（results_csv Time，EXP-20261127-10）嘅成熟週同 field_health.trend() 共用：
# FH.LAGGED_FIELDS ＋ FH._expected_check_week（按 today 週曆計，唔睇實際存在邊幾週）。

# 事件／條件欄：只喺事件發生（或者條件成立）先有值，填充率天然 <100%，唔係缺口（2026-11-30）。field → 原因。
EVENT_FIELDS = {
    "換騎": "HKJC adjustment：冇換騎就冇記錄",
    "evidence.quote.line": "網球獨贏盤冇讓分線，只有有線嘅 family 先有",
}

# 舊記錄口徑唔當抓取 lag（health_sweep 共用同一標準）
IGNORED_FIELDS = frozenset({"source_lag.tennismylife_history"})
# 網球 profile 嘅實際採用場地口徑（空值推算回退全場地／冇指定場地，歸 information 唔當缺口）
TENNIS_SURFACE_RE = re.compile(r"evidence\.profiles\.serve_return\.<id\d+>\.surface")


def _week_start(week: str) -> Date:
    y, w = week.split("-W")
    return Date.fromisocalendar(int(y), int(w), 1)


def _iso_week(day: Date) -> str:
    y, w, _ = day.isocalendar()
    return f"{y}-W{w:02d}"


def _numeric_segment(field: str) -> bool:
    """欄名有純數字 segment（例如 `…serve_return.7.hold`）= 夾咗真球員 ID，每日轉人 → 「冇咗」係假。"""
    return any(seg.isdigit() for seg in str(field).split("."))


def control_root() -> Path:
    return Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (Path.home() / "WongChoiData" / "WongChoiControl"))


def _racing_rows(platform: str) -> list[dict]:
    import model_probability as M
    name = {"au": "AU_Field_Health.jsonl", "hkjc": "HKJC_Field_Health.jsonl"}[platform]
    try:
        text = (M.default_root(platform) / name).read_text(encoding="utf-8")
    except OSError:
        return []
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def _sports_rows(domain: str, today: str) -> list[dict]:
    import field_health_sports as F
    return F.weekly_table(domain, weeks=9, today=today)


KNOWN = HERE / "resources" / "known_retired_fields.json"


def known_retired(domain: str) -> list[dict]:
    try:
        return [f for f in json.loads(KNOWN.read_text(encoding="utf-8"))["fields"] if f.get("domain") == domain]
    except (OSError, ValueError, KeyError):
        return []


def _is_known(field: str, known: list[dict]) -> bool:
    for k in known:
        pat = str(k.get("field") or "")
        if field == pat or (pat.endswith("*") and field.startswith(pat[:-1])):
            return True
    return False


def field_gaps(rows: list[dict], known: list[dict] | None = None, today: str | None = None) -> dict:
    """→ 缺口清單，用最新一週對 8 週前。**只有** `known_retired_fields.json` 列明嘅欄先隱藏（要寫原因＋實驗）；
    其他 0% 欄（一直空、或者近 3 週變 0%）照當缺口 —— 「睇落似停用」唔可以靠估（Kelvin 2026-11-26）。"""
    import field_health as FH
    known = known or []
    as_of = Date.fromisoformat(today) if today else Date.today()
    current = _iso_week(as_of)
    rows = [r for r in rows if r["week"] < current]          # 未完結嘅週樣本未齊（週一 W49 令 11 欄「冇咗」）
    weeks = sorted({r["week"] for r in rows})
    if not weeks:
        return {"week": None, "gaps": [], "gaps_total": 0, "known_retired_hidden": [], "known_retired_total": 0}
    latest = weeks[-1]
    by = defaultdict(dict)
    for r in rows:
        by[(r.get("source"), r["field"])][r["week"]] = r
    gaps, hidden, information, measured, baseline_missing = [], [], [], {}, {}
    for (src, field), wk in by.items():
        if field in IGNORED_FIELDS:  # 舊記錄以賽事開始日計，不可當抓取 lag
            continue
        if field in EVENT_FIELDS or _numeric_segment(field):
            continue
        lat = latest
        if (src, field) in FH.LAGGED_FIELDS:                 # 延遲補數欄：成熟週同 field_health.trend() 一樣計
            lat = FH._expected_check_week(latest, src, field, as_of)
            if lat not in wk and not _is_known(field, known):  # 嗰週冇資料 = 未判，唔准退去舊週當健康
                gaps.append({"field": field, "source": src, "fill_rate": None, "weak_rate": None, "n": 0,
                             "why": f"未判（缺 {lat} 資料）"})
                continue
        earlier = [w for w in weeks if w < lat]
        prev = earlier[-1] if earlier else None
        now = wk.get(lat)
        if TENNIS_SURFACE_RE.fullmatch(field):
            if now and now.get("fill_rate") is not None:
                information.append({"field": field, "source": src, "n": now.get("n"),
                                    "fallback_rate_inferred": round(1 - now["fill_rate"], 4),
                                    "why": "surface 空值推算同場地樣本不足而回退全場地；亦可能冇指定場地，並非已確認回退"})
            continue
        if not now:
            if prev and prev in wk and not _is_known(field, known):    # 上週仲有、今週冇咗（Sol）
                measured[f"{src}:{field}"] = lat
                gaps.append({"field": field, "source": src, "fill_rate": None, "weak_rate": None, "n": 0,
                             "why": f"{lat} 冇咗呢欄（{prev} 仲有）"})
            continue
        if _is_known(field, known):
            hidden.append(field)
            continue
        fills = [w.get("fill_rate") for w in wk.values()
                 if w.get("fill_rate") is not None and w.get("scope") == now.get("scope")]
        if str(field).startswith("source_lag."):          # 來源新鮮度（網球歷史源）：落後 ≥7 日 = 缺口
            lag = now.get("mean")
            if lag is not None and lag >= 7:
                gaps.append({"field": field, "source": src, "fill_rate": None, "weak_rate": None, "n": now.get("n"),
                             "why": f"來源最新資料落後 {lag:.0f} 日"})
            continue
        reasons = []
        fill, weak = now.get("fill_rate"), now.get("weak_rate")
        if fill is not None:
            measured[f"{src}:{field}"] = lat
        first = _iso_week(_week_start(lat) - timedelta(weeks=8))
        old = wk.get(first) or {}
        if old.get("fill_rate") is None or old.get("scope") != now.get("scope"):
            baseline_missing[f"{src}:{field}"] = first
        if now.get("scope") == "fg3m" and now.get("scope_missing_dates"):
            missing = "、".join(d[5:] for d in now["scope_missing_dates"])
            reasons.append(f"{missing} 有其他預測但冇三分球專用統計，請核對當日開盤及資料")
        if fill is not None and fills and max(fills) == 0:
            reasons.append("一直都係 0%（從來冇填過）")
        elif fill is not None and fill < LOW_FILL:
            reasons.append(f"填充率 {fill:.0%}")
        if weak is not None and weak > HIGH_WEAK:
            reasons.append(f"證據弱率 {weak:.0%}")
        if (fill is not None and old.get("fill_rate") is not None and old.get("scope") == now.get("scope")
                and old["fill_rate"] - fill >= DROP):
            reasons.append(f"由 {first} {old['fill_rate']:.0%} 跌到 {fill:.0%}")
        if reasons and re.match(r"evidence\.profiles\.serve_return\.<id2>\.", field):
            reasons.append("TML 只有 ATP（含 Challenger），冇 WTA／ITF")
        if reasons:
            gaps.append({"field": field, "source": src, "fill_rate": fill, "weak_rate": weak, "n": now.get("n"),
                         "why": "；".join(reasons)})
    gaps.sort(key=lambda g: (-(1 if ("跌到" in g["why"] or "冇咗" in g["why"]) else 0),
                             g["fill_rate"] if g["fill_rate"] is not None else 0))
    short = {f"{g['source']}:{g['field']}" for g in gaps}
    healthy = sorted(set(measured) - short)                  # 連埋每欄實際量度邊個星期：上線後核實「真係好返」用
    return {"week": latest, "healthy": healthy, "measured_weeks": measured, "gaps": gaps[:MAX_PER_DOMAIN], "gaps_total": len(gaps),
            "known_retired_hidden": sorted(hidden), "known_retired_total": len(hidden), "information": information,
            "baseline_missing": baseline_missing}


def tml_freshness(today: str, root: Path | None = None, db: Path | None = None) -> dict:
    """用明確成功的 stage 與 manifest 完成時間；內容日期只供參考。"""
    from field_health_sports import tennis_db

    end = datetime.combine(Date.fromisoformat(today) + timedelta(days=1), datetime.min.time(), ZoneInfo("Australia/Sydney"))
    successes = []
    base = (root or control_root()) / "runs" / "tennis"
    for path in base.glob("*/*/*/attempt-*.json"):
        try:
            manifest = json.loads(path.read_text(encoding="utf-8"))
            stamp = datetime.fromisoformat(manifest["completed_at"].replace("Z", "+00:00"))
            if stamp.tzinfo is None or stamp >= end:
                continue
            def has_success(obj):
                if isinstance(obj, dict):
                    stages = obj.get("stage_timings") or []
                    if any(isinstance(s, dict) and s.get("stage") == "history_lowtier" and s.get("status") == "ok" for s in stages):
                        issues = (obj.get("errors") or []) + (obj.get("warnings") or [])
                        return not any(isinstance(x, dict) and x.get("source") == "history_lowtier"
                                       and x.get("warning") not in ("identity_conflicts_summary", "identity_conflict_held") for x in issues)
                    return any(has_success(v) for v in obj.values())
                return isinstance(obj, list) and any(has_success(v) for v in obj)
            if has_success(manifest):
                successes.append((stamp, manifest))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    latest = max(successes, key=lambda x: x[0], default=None)
    last = latest[0] if latest else None
    def held_count(obj):
        if isinstance(obj, dict):
            if obj.get("source") == "history_lowtier" and obj.get("warning") == "identity_conflicts_summary":
                return int(obj.get("held_identity_conflicts") or 0)
            return max((held_count(v) for v in obj.values()), default=0)
        if isinstance(obj, list):
            return max((held_count(v) for v in obj), default=0)
        return 0
    content = None
    try:
        con = sqlite3.connect(f"file:{db or tennis_db()}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT MAX(match_date) FROM player_match_history WHERE source_provider=? AND match_date<=?",
                              ("tennismylife_history", today)).fetchone()
            content = row[0] if row else None
        finally:
            con.close()
    except sqlite3.Error:
        pass
    local_day = last.astimezone(ZoneInfo("Australia/Sydney")).date() if last else None
    return {"field": "source_lag.tennismylife_history", "last_success_at": last.isoformat() if last else None,
            "lag_days": (Date.fromisoformat(today) - local_day).days if local_day else None,
            "latest_content_date": content, "held_identity_conflicts": held_count(latest[1]) if latest else None,
            "why": "以成功抓取 run 完成時間計；最新內容日期為已匯入資料，未核實上游" if last else "冇搵到成功抓取紀錄；新鮮度未知"}


def tennis_profile_breakdown(week: str, db: Path | None = None) -> dict:
    """One observation per match/player; use the same as-of metadata resolver as pricing."""
    from field_health_sports import tennis_db
    sys.path.insert(0, str(REPO / "tennis-wong-choi" / "src"))
    from tennis_wc.pricing.props import _match_meta, tier_of

    start = _week_start(week)
    end = start + timedelta(days=7)
    con = sqlite3.connect(f"file:{db or tennis_db()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    counts = defaultdict(lambda: defaultdict(int))
    try:
        rows = con.execute("SELECT match_id, priced_at, pricing_evidence_json FROM prop_tracker "
                           "WHERE match_date >= ? AND match_date < ? AND pricing_evidence_json IS NOT NULL ORDER BY id",
                           (start.isoformat(), end.isoformat()))
        seen = set()
        for row in rows:
            try:
                ev = json.loads(row["pricing_evidence_json"])
                profiles = ev.get("profiles", {}).get("serve_return", {})
                asof = row["priced_at"] or ev.get("priced_at")
                if not asof or not profiles:
                    continue
                meta = _match_meta(con, row["match_id"], asof)
                if not meta:
                    continue
                tier = tier_of(meta.get("tournament_name"), meta.get("tournament_level"))
                ordered_ids = sorted((pid for pid in profiles if str(pid).isdigit()), key=lambda x: int(x))
                for pid, profile in profiles.items():
                    key = (row["match_id"], pid)
                    if key in seen or not isinstance(profile, dict):
                        continue
                    seen.add(key)
                    requested, used = meta.get("surface"), profile.get("surface")
                    bucket = counts[tier]
                    bucket["players"] += 1
                    bucket["hold_available"] += int(profile.get("serve", {}).get("hold_rate") is not None)
                    bucket["ace_available"] += int(profile.get("serve", {}).get("ace_count") is not None)
                    if len(ordered_ids) > 1 and pid == ordered_ids[1]:
                        bucket["id2_players"] += 1
                        bucket["id2_hold_available"] += int(profile.get("serve", {}).get("hold_rate") is not None)
                    reason = ("used_surface" if used else "insufficient_surface_samples" if requested
                              else "fixture_surface_unknown")
                    bucket[reason] += 1
                    bucket["fixture_surface_known"] += int(bool(requested))
                    bucket["fixture_surface:" + str(requested or "unknown")] += 1
                    bucket["adopted_surface:" + str(used or "all_or_unknown")] += 1
            except (ValueError, TypeError, AttributeError):
                continue
    finally:
        con.close()
    return {"field": "tennis_profile_breakdown", "week": week, "by_tier": {k: dict(v) for k, v in sorted(counts.items())},
            "why": "每場每球員一次；id2 按數字 ID 排序。用定價 metadata resolver 重建賽事場地及級別，部分 metadata 非時間快照，可能受其後更改影響；profile 記錄實際採用場地。"}


DOMAIN_KEYS = {"au": (r"\bAU\b",), "hkjc": (r"HKJC",), "nba": (r"\bNBA\b",), "tennis": (r"Tennis", r"網球")}


def old_rejects(today: str, index: Path | None = None, limit: int | None = 8) -> dict[str, list[dict]]:
    index = index or (REPO / "docs" / "experiments" / "INDEX.md")
    cutoff = (Date.fromisoformat(today) - timedelta(days=OLD_REJECT_DAYS)).isoformat()
    out = defaultdict(list)
    try:
        lines = index.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {}
    reevaluated = set()                     # 60 日內有新記錄寫明「重評 EXP-…」就當已重評（Kelvin 2026-11-27）
    for line in lines:
        m = re.search(r"EXP-(\d{4})(\d{2})(\d{2})-[\w-]+", line)
        if (not m or not cutoff < f"{m.group(1)}-{m.group(2)}-{m.group(3)}" <= today
                or "重評" not in line):     # 補跑舊日期：today 之後先登記嘅重評唔計
            continue
        span = line.split("重評", 1)[1].split("|", 1)[0]   # 只睇「重評」後面同一格，唔計判決欄提到嘅其他實驗
        reevaluated.update(re.findall(r"EXP-\d{8}-[\w]+", span))
    for line in lines:
        if "REJECT" not in line:          # INDEX 判決一律大楷；細楷「reject」可能係描述
            continue
        m = re.search(r"EXP-(\d{4})(\d{2})(\d{2})-[\w-]+", line)
        if not m:
            continue
        d = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        if d > cutoff:
            continue
        if m.group(0) in reevaluated:
            continue
        if any(x["id"] == m.group(0) for v in out.values() for x in v):
            continue                        # INDEX 有兩種格式重複記同一個 EXP
        for dom, pats in DOMAIN_KEYS.items():
            if any(re.search(p, line) for p in pats):
                text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line).strip("-| ").strip()
                out[dom].append({"id": m.group(0), "date": d, "text": text[:220]})
                break
    return {k: (v[-limit:] if limit else v)[::-1] for k, v in out.items()}


# Explicit aliases avoid guessing that a broad concept is the same field.
FIELD_ALIASES = {
    "trial_score": ("trial score", "試閘分", "試閘"),
    "人馬歷史": ("人馬往績", "ts_history", "jockey horse history", "jockey-horse history"),
}


def _field_mentioned(text: str, field: str) -> bool:
    for term in (field, *FIELD_ALIASES.get(field, ())):
        pattern = re.escape(term)
        if term.isascii():
            pattern = r"(?<![\w])" + pattern + r"(?![\w])"
        if re.search(pattern, text, re.IGNORECASE):
            return True
    return False


def _experiment_status(text: str) -> str | None:
    # Only an unambiguous status in the header qualifies; body mentions are not verdicts.
    for line in text.splitlines()[:20]:
        match = re.match(r"^\s*(?:[-*]\s*)?(?:\*\*)?狀態(?:\*\*)?\s*[:：]\s*(.*)$", line)
        if match:
            status = match.group(1).replace("**", "").strip()
            if re.match(r"^(?:NEEDS MORE TESTING|進行中)(?=$|[\s。；;（(／/—-])", status, re.I):
                return "ongoing"
            return None
    return None


def attach_experiments(domains: dict, rejects: dict, directory: Path | None = None) -> None:
    directory = directory or REPO / "docs" / "experiments"
    files = {}
    for path in sorted(directory.glob("EXP-*.md")):
        match = re.match(r"(EXP-\d{8}-\w+)", path.name)
        if not match:
            continue
        try:
            files[match.group(1)] = path.read_text(encoding="utf-8")
        except OSError:
            continue
    for domain, data in domains.items():
        candidates = rejects.get(domain, [])
        for gap in data.get("gaps", []):
            field = gap["field"]
            # Require the experiment itself to identify its domain, not merely another record.
            ongoing = [exp for exp, body in files.items()
                       if _experiment_status(body) == "ongoing"
                       and any(re.search(p, body[:2000], re.I) for p in DOMAIN_KEYS[domain])
                       and _field_mentioned(body, field)]
            if ongoing:
                gap["ongoing_experiments"] = sorted(ongoing, reverse=True)[:3]
            else:
                related = [r["id"] for r in candidates
                           if r["id"] in files and _field_mentioned(files[r["id"]], field)]
                if related:
                    gap["related_rejects"] = related[:3]


def watching(root: Path, *, full: bool = False) -> list[dict]:
    p = root / "learning" / "hypotheses.jsonl"
    rows = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                h = json.loads(line)
            except ValueError:
                continue
            if isinstance(h, dict) and h.get("state") == "watching":
                rows.append(h if full else {k: h.get(k) for k in ("id", "domain", "born", "title", "cohort", "direction")})
    return rows


def build(today: str | None = None) -> dict:
    today = today or Date.today().isoformat()
    domains = {}
    for dom in ("au", "hkjc", "nba", "tennis"):
        try:
            rows = _racing_rows(dom) if dom in ("au", "hkjc") else _sports_rows(dom, today)
            domains[dom] = field_gaps(rows, known_retired(dom), today)
            if dom == "tennis":
                freshness = tml_freshness(today)
                domains[dom].setdefault("information", []).append(freshness)
                if domains[dom].get("week"):
                    try:
                        domains[dom]["information"].append(tennis_profile_breakdown(domains[dom]["week"]))
                    except (sqlite3.Error, ImportError, OSError) as exc:
                        domains[dom]["information"].append({"field": "tennis_profile_breakdown", "error": str(exc)})
                lag = freshness["lag_days"]
                if lag is not None and lag >= 7:
                    domains[dom]["gaps"].append({"field": freshness["field"], "source": "run_manifest", "fill_rate": None,
                                                  "weak_rate": None, "n": 1, "why": f"最近成功抓取落後 {lag} 日"})
                    domains[dom]["gaps_total"] += 1
        except Exception as exc:  # noqa: BLE001 — 一個 domain 讀唔到唔阻其他
            domains[dom] = {"error": f"{type(exc).__name__}: {exc}"}
    # Queue preflight gaps describe unavailable research inputs, not field-health outages.
    scorecard = control_root() / "learning" / "source_scorecard.json"
    if scorecard.exists():
        try:
            extra = json.loads(scorecard.read_text(encoding="utf-8"))
            for dom, data in extra.get("domains", {}).items():
                if dom not in domains or not isinstance(data, dict):
                    continue
                gaps = [g for g in data.get("gaps", []) if isinstance(g, dict)
                        and isinstance(g.get("field"), str) and g.get("source") == "learning_preflight"]
                domains[dom].setdefault("gaps", []).extend(gaps)
                domains[dom]["gaps_total"] = domains[dom].get("gaps_total", 0) + len(gaps)
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    rej = old_rejects(today, limit=None)
    attach_experiments(domains, rej)
    for dom in domains:
        domains[dom]["old_rejects"] = rej.get(dom, [])[:8]
    from self_repair_weekly import weekly_self_repair
    repair = weekly_self_repair(control_root(), today)
    return {"self_repair_weekly": repair, "version": "gap-report-v1", "date": today, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "rule": "唔准講「已經做晒」：呢度係仲未補嘅輸入、仲喺觀察嘅假設、可以重評嘅舊 REJECT（Kelvin 2026-11-26）",
            "domains": domains, "watching_hypotheses": watching(control_root())}


def write(report: dict) -> Path:
    p = control_root() / "learning" / "gap_report.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--today")
    a = ap.parse_args(argv)
    r = build(a.today)
    p = write(r)
    for dom, d in r["domains"].items():
        print(f"{dom}: 缺口 {d.get('gaps_total', '?')}、確認停用（隱藏）{d.get('known_retired_total', 0)}、舊 REJECT {len(d.get('old_rejects') or [])}"
              + (f"（{d['error']}）" if d.get("error") else ""))
    print(f"觀察中假設 {len(r['watching_hypotheses'])} → {p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
