#!/usr/bin/env python3
"""每日數據健康總檢（Kelvin 2026-11-30：「確保唔再有死數據」）。四個 Wong Choi 一個地方睇晒。

點解要多一個：2026-11-06 網球重建靜靜剷咗 WTA 官方發球數據抓取，之後 25 日 WTA 冇發球數據，冇任何警號 ——
`field_health_sports` 只睇「欄位由有變冇」同歷史表最新賽日，而 `wta_match_stats` 唔喺佢範圍；「從來冇填過」嘅欄亦唔會當死。

呢個腳本**唔重寫任何門檻**（AGENTS.md「一樣嘢只准有一個標準」），只做三件事：
  1. 來源層新鮮度（新）：`build_sources()` 登記表 —— 每個來源最後一次成功抓取／寫出。「今日應否有數據」由**獨立訊號**決定，
     唔信來源自己嘅脈搏：nba／au = 排程資料抓取 mode 嘅 run manifest（按時間戳揀最新一個
     succeeded／partial = 活躍、dormant = 休季；今日 dormant 贏昨日 succeeded；冇 run／全部失敗／manifest 讀唔到 = 未能確認 → error）；
     tennis = 資料庫今日賽程；AU 逐場 = AU run 自己確認嘅今日場次（dashboard_validation；未開盤場次沿用 `odds_quality.split_unopened_markets` 結果豁免）；
     hkjc = HKJC 排程 racecard watch 見到嘅下一賽日（賽前 2 日內要有產物）＋ pit_sections.json `last_date` 對應該入庫賽日。
     活躍而來源過期 = ❌ dead；休季 = 💤；讀唔到（SQLite 撞鎖／超時、路徑讀唔到）= ❌ error，永遠唔會變休季。
     TennisMyLife 睇匯入表 ATP／Challenger 最新 match_date 有冇前進（唔係 created_at）。
     SQLite 一律 mode=ro＋3 秒 timeout＋查詢死線；raw_api_responses 先睇最新 rowid 窗、搵唔到放寬全表（唔會因其他 provider 推高 id 就報冇數據）。
     WTA 官方發球數據 2026-11-06 起刻意唔用（EXP-20261026-04 REJECT；EXP-20261127-70），**唔登記、唔報警**。
  2. 整合現有檢查：NBA／網球欄位警報（只報告 —— `field_health_sports` 自己已推 primary）、排程輸出新鮮度（`job_freshness.classify`）。
  3. 模型輸入覆蓋率（只列缺口，唔報警）：最近一日 fill < `gap_report.LOW_FILL` 嘅欄位（已退役欄除外），餵改善空間。

新來源／新 job 一定要喺同一個改動加入 `SOURCES`（同 job_freshness.REGISTRY 一樣嘅規矩）。

    python3 data_health_daily.py                 # 印表
    python3 data_health_daily.py --json
    python3 data_health_daily.py --write --telegram   # 寫全份日報；新嘅人手事項或逾三日未有結果先推 primary
"""
from __future__ import annotations

import argparse
import fcntl
import fnmatch
import glob
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for _p in (str(HERE), str(REPO), str(REPO / ".agents/skills"), str(REPO / ".agents/skills/shared_wong_choi"), str(REPO / ".agents/skills/shared_racing/scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from racing_telegram import confirmed_sent

VERSION = 2
HOME = Path.home()
DATA = HOME / "WongChoiData"
H = 3600.0
RUN_WINDOW_H = 36                  # 「今日有冇做嘢」睇最近 36 鐘內嘅 run manifest
ACTIVE_STATES = {"succeeded", "partial", "complete", "completed", "ok"}
SQL_ID_WINDOW = 100_000            # 先睇最新 N 個 rowid；搵唔到先放寬到全表（其他 provider 推高 id 唔等於「冇數據」）
SQL_DEADLINE_S = 8.0               # 單條查詢死線（progress handler 中斷 → OperationalError → error，唔會卡死排程）
HK_CARD_LEAD_DAYS = 2              # 賽前幾日內要有排位表
HK_SECTIONS_GRACE_DAYS = 2         # 賽後幾日內容許分段表未重建（賽果入庫＋背景更新要時間）
TML_COVERAGE_MAX_LAG_DAYS = 21     # TennisMyLife ATP／Challenger 最新賽日落後超過呢個日數 = 匯入冇前進
# 每個 domain 睇邊啲 mode 嘅 manifest 去判「今日有冇嘢做」（recovery／health／card／postgame 等唔係資料抓取，唔計）
ACTIVITY_MODES = {"tennis": {"daily"}, "nba": {"pregame"}, "au": {"morning", "evening", "evening-analyse"}}
HK_VENUES = {"ShaTin", "HappyValley"}


def control_root() -> Path:
    return Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (DATA / "WongChoiControl"))


def coverage_gap_threshold() -> float:
    """覆蓋缺口門檻只有一個：gap_report.LOW_FILL（AGENTS.md「一樣嘢只准有一個標準」）。"""
    import gap_report as G
    return float(G.LOW_FILL)


def _au_root() -> Path:
    try:
        import wongchoi_paths as W
        return Path(W.AU_RACING)
    except Exception:  # noqa: BLE001
        return DATA / "Wong Choi Horse Race Analysis" / "AU_Racing"


def _hk_root() -> Path:
    try:
        import wongchoi_paths as W
        return Path(W.HK_RACING)
    except Exception:  # noqa: BLE001
        return DATA / "Wong Choi Horse Race Analysis" / "HK_Racing"


def _tennis_db() -> Path:
    try:
        import field_health_sports as F
        return Path(F.tennis_db())
    except Exception:  # noqa: BLE001
        return REPO / "tennis-wong-choi" / "tennis_wc.db"


def hk_today(now: float | None = None) -> Date:
    """香港日期（AGENTS.md：賽日一律 HK）。有 live_priors 就用佢，冇就自己計。"""
    if now is None:
        try:
            sys.path.insert(0, str(REPO / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"))
            from hkjc_racing_engine import live_priors as LP
            return LP.hk_today()
        except Exception:  # noqa: BLE001
            pass
    from zoneinfo import ZoneInfo
    t = datetime.now(ZoneInfo("Asia/Hong_Kong")) if now is None else datetime.fromtimestamp(now, ZoneInfo("Asia/Hong_Kong"))
    return t.date()


def _hk_midnight_ts(d: Date) -> float:
    from zoneinfo import ZoneInfo
    return datetime(d.year, d.month, d.day, tzinfo=ZoneInfo("Asia/Hong_Kong")).timestamp()


# ---------------------------------------------------------------- 讀「最後一次」嘅方法

def _iso_ts(s: str | None) -> float | None:
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _glob_checked(pattern: str) -> list[str]:
    """Expand wildcards without hiding directory or stat errors."""
    path = Path(pattern)
    parts = path.parts
    paths = [Path(parts[0])] if path.is_absolute() else [Path('.')]
    for part in parts[1:] if path.is_absolute() else parts:
        found = []
        for parent in paths:
            if glob.has_magic(part):
                try:
                    with os.scandir(parent) as entries:
                        found.extend(Path(e.path) for e in entries if fnmatch.fnmatchcase(e.name, part))
                except FileNotFoundError:
                    continue
            else:
                found.append(parent / part)
        paths = found
    return [str(p) for p in paths]


def newest_mtime(patterns: list[str]) -> float | None:
    best = None
    for pat in patterns:
        for p in _glob_checked(pat):
            try:
                m = os.path.getmtime(p)
            except FileNotFoundError:
                continue
            best = m if best is None or m > best else best
    return best


def _ro(db: Path | None) -> sqlite3.Connection:
    """唯讀、短 timeout：撞鎖就拋錯（→ status error），唔會當休季。progress handler 做單條查詢死線。"""
    con = sqlite3.connect(f"file:{db or _tennis_db()}?mode=ro", uri=True, timeout=3)
    deadline = time.monotonic() + SQL_DEADLINE_S
    con.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 100_000)
    return con


def tennis_provider_last(provider: str, endpoint_like: str | None = None, db: Path | None = None) -> float | None:
    """raw_api_responses 冇 provider 索引：先掃最新 SQL_ID_WINDOW 個 rowid（`id > ?` = rowid range）。
    窗內搵唔到**唔等於冇數據**（其他 provider 寫得密會推高 id）→ 放寬到全表再問一次；全表都冇先回 None。
    查詢有 progress-handler 死線，慢到超時 = OperationalError（→ error）。"""
    con = _ro(db)
    try:
        mx = con.execute("SELECT MAX(id) FROM raw_api_responses").fetchone()[0] or 0   # MAX(rowid) = O(1)
        q = ("SELECT fetched_at FROM raw_api_responses NOT INDEXED WHERE id > ? AND provider_name=? "
             "AND (status_code IS NULL OR status_code < 400)")
        extra: list = []
        if endpoint_like:
            q += " AND endpoint LIKE ?"
            extra.append(endpoint_like)
        q += " ORDER BY id DESC LIMIT 1"
        row = None
        for floor in (max(0, mx - SQL_ID_WINDOW), 0):
            row = con.execute(q, [floor, provider, *extra]).fetchone()
            if row or floor == 0:
                break
    finally:
        con.close()
    return _iso_ts(row[0]) if row else None


def tennis_history_coverage(source_provider: str, group: str = "ATP", db: Path | None = None) -> float | None:
    """匯入結果（模型用嘅 player_match_history）嗰個 provider 嘅 ATP／Challenger 各自最新 match_date（UTC 午夜 epoch）。
    TennisMyLife 全部寫 tour='ATP'，Challenger 靠 tournament_level='CHALLENGER' 分（2026-12-01 實測：兩組各自 max 11-22／11-23）。
    group='ATP' = 非 Challenger（ATP_250／500／1000／FINALS／GRAND_SLAM／UNKNOWN）；'CHALLENGER' = 只 Challenger。
    唔睇 created_at：成功匯入相同資料會原樣返回、冇新行，created_at 唔郁都係健康；睇「覆蓋有冇前進」先對。
    用 UNIQUE(source_provider, …) 自動索引 prefix，只掃呢個 provider 嘅行，其他來源推高 id 唔影響。"""
    cond = "tournament_level = 'CHALLENGER'" if group == "CHALLENGER" else "COALESCE(tournament_level,'') <> 'CHALLENGER'"
    con = _ro(db)
    try:
        row = con.execute(f"SELECT MAX(match_date) FROM player_match_history WHERE source_provider=? AND {cond}",   # noqa: S608 —— 常數條件
                          (source_provider,)).fetchone()
    finally:
        con.close()
    return _iso_ts(f"{row[0]}T00:00:00Z") if row and row[0] else None


def tennis_activity(now: float, db: Path | None = None) -> tuple[bool | None, str]:
    """Sportsbet fixtures for Sydney today, using actual start where available."""
    from zoneinfo import ZoneInfo
    zone = ZoneInfo("Australia/Sydney")
    today = datetime.fromtimestamp(now, zone).date()
    start = datetime.combine(today, datetime.min.time(), zone).timestamp()
    end = datetime.combine(today + timedelta(days=1), datetime.min.time(), zone).timestamp()
    con = _ro(db)
    try:
        rows = con.execute("SELECT match_date, start_time_utc FROM matches WHERE COALESCE(fixture_status, 'ACTIVE') <> 'NOT_LISTED' AND match_date BETWEEN ? AND ?",
                           ((today - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat())).fetchall()
        captures = con.execute("SELECT fetched_at FROM raw_api_responses WHERE provider_name='sportsbet' AND endpoint='/mock/odds' AND entity_external_id=? AND status_code < 400", (today.isoformat(),)).fetchall()
    finally:
        con.close()
    for day, actual in rows:
        ts = _iso_ts(actual)
        if (ts is not None and start <= ts < end) or (ts is None and day == today.isoformat()):
            return True, "Sportsbet 賽程有今日比賽"
    if any((ts := _iso_ts(row[0])) is not None and now - 6 * H <= ts <= now for row in captures):
        return False, "最近 6 小時成功抓取 Sportsbet 列表，今日零場"
    return None, "冇最近 6 小時成功 Sportsbet 列表抓取紀錄，未能確認"


def tennis_event_odds_activity(now: float, db: Path | None = None) -> tuple[bool | None, str]:
    """單場盤口只抓主要賽事（K253）：今日全部係低級別（同抓價用同一個 tier_policy）就唔應該有新抓取。
    級別未明或者讀唔到 = 照當應該有，警報唔會靜靜收埋。"""
    active, reason = tennis_activity(now, db)
    if active is not True:
        return active, reason
    from zoneinfo import ZoneInfo
    src = str(REPO / "tennis-wong-choi" / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    from tennis_wc.sources.ingest_odds import tier_policy
    today = datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney")).date()
    con = _ro(db)
    try:
        con.row_factory = sqlite3.Row
        ids = [row["id"] for row in con.execute(
            "SELECT rowid AS id FROM matches WHERE COALESCE(fixture_status, 'ACTIVE') <> 'NOT_LISTED' AND match_date BETWEEN ? AND ?",
            ((today - timedelta(days=1)).isoformat(), (today + timedelta(days=1)).isoformat()))]
        if ids and all(tier_policy(con, match_id) == "skip" for match_id in ids):
            return False, f"前後一日 {len(ids)} 場全部低級別，按規則唔抓單場盤口"
    finally:
        con.close()
    return active, reason


def tennis_group_activity(now: float, group: str, db: Path | None = None) -> tuple[bool, str]:
    from zoneinfo import ZoneInfo
    today = datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney")).date()
    cutoff = (today - timedelta(days=TML_COVERAGE_MAX_LAG_DAYS)).isoformat()
    cond = "tournament_level = 'CHALLENGER'" if group == "CHALLENGER" else "COALESCE(tournament_level,'') <> 'CHALLENGER'"
    con = _ro(db)
    try:
        row = con.execute(f"SELECT 1 FROM player_match_history WHERE tour='ATP' AND source_provider <> 'tennismylife_history' AND {cond} AND match_date BETWEEN ? AND ? LIMIT 1", (cutoff, today.isoformat())).fetchone()
        if not row:
            op = "=" if group == "CHALLENGER" else "<>"
            row = con.execute(f"SELECT 1 FROM matches m JOIN tournament_levels t ON t.tournament_id=m.tournament_id AND t.tour=m.tour WHERE m.tour='ATP' AND t.level {op} 'CHALLENGER' AND m.match_date BETWEEN ? AND ? LIMIT 1", (cutoff, today.isoformat())).fetchone()
    finally:
        con.close()
    return bool(row), f"{group} 最近 21 日" + ("有其他來源賽果" if row else "冇其他來源賽果")


def tennis_import_warning(now: float, runs: Path | None = None, group: str | None = None) -> str | None:
    rows, bad = scan_manifests("tennis", now, runs, ACTIVITY_MODES["tennis"])
    def result(obj):
        """None = 冇記錄；False = 正常；字串 = 警告。匯入成功但有場次因身份撞名扣起，唔可以叫「匯入失敗」。"""
        found, held = [], []
        def visit(value):
            if isinstance(value, dict):
                name = value.get("stage") or value.get("step") or value.get("source")
                if name == "history_lowtier":
                    kind = str(value.get("kind") or "").upper()
                    applies = not kind or group is None or (kind == "CHALLENGER") == (group == "CHALLENGER")
                    if applies:
                        if value.get("warning") in ("identity_conflicts_summary", "identity_conflict_held") and not value.get("error"):
                            held.append(int(value.get("held_identity_conflicts") or 0))
                        elif value.get("status") in ("failed", "error") or value.get("error") or value.get("warning"):
                            found.append(True)
                        elif value.get("status") in ("ok", "succeeded", "success", "complete", "completed"):
                            found.append(False)
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)
        visit(obj)
        if any(found):
            return "最新 history_lowtier 匯入失敗"
        if held:
            return "最新 history_lowtier 有匯入，但有場次因球員身份撞名扣起" + (f"（全部組別合共 {max(held)} 場）" if max(held) else "")
        return False if found else None

    events = []
    for row in rows:
        outcome = result(row["manifest"])
        if outcome is not None:
            events.append((row["ts"], outcome))
    con = _ro(None)
    try:
        records = con.execute("SELECT fetched_at, response_json FROM raw_api_responses WHERE provider_name='tennis_wc_pipeline' AND endpoint='/run-daily/source-errors' ORDER BY id DESC").fetchall()
    finally:
        con.close()
    for fetched, payload in records:
        ts = _iso_ts(fetched)
        data = json.loads(payload)
        outcome = result(data)
        # A complete pipeline source-errors record reports all stage failures and warnings.
        if outcome is None and isinstance(data, dict) and 'errors' in data:
            outcome = False
        if ts is not None and ts <= now and outcome is not None:
            events.append((ts, outcome))
    latest = max(events, default=None, key=lambda event: event[0])
    if bad and (latest is None or max(t for t, _ in bad) > latest[0]):
        return "最新網球 manifest 讀唔到"
    return (latest[1] or None) if latest else None


def tennis_latest_row(table: str, column: str, db: Path | None = None) -> float | None:
    """最新一行（rowid 倒序 LIMIT 1，O(1)）嘅時間欄。"""
    con = _ro(db)
    try:
        row = con.execute(f"SELECT {column} FROM {table} ORDER BY id DESC LIMIT 1").fetchone()   # noqa: S608 —— 常數名
    finally:
        con.close()
    return _iso_ts(row[0]) if row else None


# ---------------------------------------------------------------- domain 今日應否活躍（獨立訊號，唔靠來源自己嘅脈搏）

def scan_manifests(domain: str, now: float, runs: Path | None = None, modes: set[str] | None = None) -> tuple[list[dict], list[tuple[float, str]]]:
    """窗內（最近 RUN_WINDOW_H 鐘）嘅 run manifest，**按時間戳**揀（唔係按日曆日資料夾：34 鐘前可以跨兩三個日曆日）。
    回 (讀到嘅 manifest 由新到舊, 讀唔到嘅 [(mtime, path)])。目錄讀唔到 = 拋 OSError（→ error），唔會當冇 run。"""
    base = (runs or (control_root() / "runs")) / domain
    out: list[dict] = []
    bad: list[tuple[float, str]] = []
    try:
        days = sorted(p for p in base.iterdir() if p.is_dir())
    except FileNotFoundError:
        return [], []
    for dday in days[-5:]:                                  # 夠覆蓋 36 鐘＋時區差；再舊嘅日子冇可能入窗
        for p in sorted(_glob_checked(str(dday / "*" / "*" / "attempt-*.json"))):
            mode = Path(p).parent.parent.name
            if modes is not None and mode not in modes:
                continue
            try:
                mt = os.path.getmtime(p)
                m = json.loads(Path(p).read_text(encoding="utf-8"))
                if not isinstance(m, dict):
                    raise ValueError("manifest 唔係 object")
            except (OSError, ValueError):
                try:
                    bad.append((os.path.getmtime(p), p))
                except OSError:
                    bad.append((now, p))
                continue
            ts = _iso_ts(m.get("completed_at") or m.get("started_at")) or mt
            if not (now - RUN_WINDOW_H * H <= ts <= now + H):
                continue
            out.append({"ts": ts, "state": str(m.get("state") or "").lower(), "mode": mode, "manifest": m, "path": p})
    out.sort(key=lambda r: r["ts"], reverse=True)
    bad = [(t, p) for t, p in bad if now - RUN_WINDOW_H * H <= t <= now + H]
    return out, bad


def manifest_activity(domain: str, now: float, runs: Path | None = None, modes: set[str] | None = None) -> tuple[bool | None, str]:
    """最新一個有效訊號話事：最近一個 succeeded／partial = 活躍；最近一個 dormant = 休季（今日 dormant 贏昨日 succeeded）。
    只睇該 domain 資料抓取 mode（ACTIVITY_MODES）。冇 run／全部失敗／有更新嘅 manifest 讀唔到 = 未能確認（None）。"""
    modes = ACTIVITY_MODES.get(domain) if modes is None else modes
    rows, bad = scan_manifests(domain, now, runs, modes)
    today = datetime.fromtimestamp(now).date().isoformat()
    # Explicit target dates take precedence over completion time; an evening run
    # for tomorrow cannot decide whether today's card is active.
    def relevant(r):
        m = r["manifest"]
        if domain == "tennis":
            return not m.get("target_date") or m["target_date"] in {today, (datetime.fromtimestamp(now).date() - timedelta(days=1)).isoformat(), (datetime.fromtimestamp(now).date() - timedelta(days=2)).isoformat()}
        if domain == "au":
            days = [step.get("race_day") for op in m.get("operations", []) if isinstance(op, dict)
                    for step in ((op.get("detail") or {}).get("source_payload") or {}).get("steps", [])
                    if step.get("step") == "discover" and step.get("race_day")]
            return today in days if days else not m.get("target_date") or m["target_date"] == today
        return not m.get("target_date") or m["target_date"] == today
    rows = [r for r in rows if relevant(r)]
    signal = next((r for r in rows if r["state"] in ACTIVE_STATES or r["state"] == "dormant"), None)
    if bad and (signal is None or max(t for t, _ in bad) > signal["ts"]):
        return None, f"{domain} 有 {len(bad)} 個 run manifest 讀唔到（{Path(bad[0][1]).name}…），未能確認今日應否有數據"
    if signal is None:
        if not rows:
            return None, f"最近 {RUN_WINDOW_H} 鐘冇 {domain} run manifest"
        states = "、".join(sorted({r["state"] for r in rows}))
        return None, f"{domain} 最近 run 全部失敗／未完成（{states}），未能確認今日應否有數據"
    if signal["state"] == "dormant":
        if domain == "nba" and any(step.get("reason") == "all_games_started" for op in signal["manifest"].get("operations", []) if isinstance(op, dict) for step in ((op.get("detail") or {}).get("source_payload") or {}).get("steps", [])):
            return True, "NBA 賽事已開賽，並非無賽"
        return False, "排程最新一個 run 報休眠（dormant）"
    return True, f"最新有效 run {signal['state']}（{signal['mode']}）"


_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def au_expected(now: float, runs: Path | None = None) -> dict:
    """AU 今日（悉尼）預期場次：用 AU 排程自己 run manifest 入面 `dashboard_validation`（meetings＋odds_not_open）。
    odds_not_open 由 `odds_quality.split_unopened_markets` 算（run 同 healthcheck 共用同一條規則）。
    回 {"meetings": [(date, venue)], "odds_not_open": {key}, "known": bool, "reason": str}。"""
    from zoneinfo import ZoneInfo
    today = datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney")).date().isoformat()
    rows, bad = scan_manifests("au", now, runs, ACTIVITY_MODES["au"])
    meetings: dict[str, str] = {}
    unopened: set[str] = set()
    seen_validation = False
    schedule = None
    for r in rows:                                          # 新 → 舊；unopened 以最新一個列到嗰場嘅 run 為準
        for op in r["manifest"].get("operations") or []:
            sp = ((op.get("detail") or {}).get("source_payload") or {}) if isinstance(op, dict) else {}
            if not isinstance(sp, dict):
                continue
            for step in sp.get("steps") or []:
                if (schedule is None and step.get("step") == "discover" and step.get("status") == "ok"
                        and step.get("race_day") == today and isinstance(step.get("api_venues"), list)):
                    if step["api_venues"]:
                        schedule = {str(v) for v in step["api_venues"] if v}
            dv = sp.get("dashboard_validation")
            if not isinstance(dv, dict):
                continue
            seen_validation = True
            keys = [str(k) for k in dv.get("meetings") or []]
            for key in keys:
                d, _, venue = str(key).partition("|")
                if d == today and venue and venue not in HK_VENUES and key not in meetings:
                    meetings[key] = venue
                    if key in (dv.get("odds_not_open") or []):
                        unopened.add(key)
    if schedule is not None:
        meetings = {f"{today}|{v}": v for v in schedule}
        return {"meetings": sorted((today, v) for v in schedule), "odds_not_open": unopened,
                "known": True, "reason": f"AU discover 確認今日 {len(schedule)} 個場次"}
    if bad and not meetings:
        return {"meetings": [], "odds_not_open": set(), "known": False, "reason": f"AU 有 {len(bad)} 個 run manifest 讀唔到"}
    if not seen_validation:
        return {"meetings": [], "odds_not_open": set(), "known": False, "reason": "最近 36 鐘冇 AU run 嘅 dashboard_validation，未能確認今日場次"}
    if not meetings:
        return {"meetings": [], "odds_not_open": set(), "known": False,
                "reason": "dashboard 冇今日場次，未有完整 discover 名單確認有冇賽事"}
    return {"meetings": sorted((today, v) for v in meetings.values()), "odds_not_open": unopened, "known": False,
            "reason": "只有 dashboard 場次，冇今日完整 discover 名單，未能確認場次"}


def au_meeting_dir(root: Path, day: str, venue: str) -> Path | None:
    """場次資料夾（主目錄或 Archive）：`<日期> <場地> Race …`。"""
    for base in (root, root / "Archive"):
        try:
            for p in sorted(base.iterdir()):
                if p.is_dir() and p.name.startswith(f"{day} {venue} "):
                    return p
        except FileNotFoundError:
            continue
    return None


def au_first_start(folder: Path | None) -> float | None:
    if folder is None:
        return None
    try:
        data = json.loads((folder / "Race_Start_Times.json").read_text(encoding="utf-8"))
        times = [float(v) for v in data.get("races", {}).values() if float(v) > 0]
        return min(t / 1000 if t > 1e11 else t for t in times) if times else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def hk_meeting_dirs(root: Path) -> list[tuple[Date, Path]]:
    out = []
    for p in root.iterdir():                      # 讀唔到 = 拋錯 → error
        m = re.match(r"^(\d{4}-\d{2}-\d{2})_(ShaTin|HappyValley)", p.name)
        if p.is_dir() and m:
            out.append((Date.fromisoformat(m.group(1)), p))
    return sorted(out)


def hk_fixture(now: float, runs: Path | None = None) -> dict:
    """下一個賽日：用 HKJC 排程自己嘅 racecard watch（`discover_next_meeting`）寫喺 manifest 嘅結果。
    state = fixture（有下一賽日）｜none（官方站冇未來排位表 = 休季）｜unknown（watch 冇跑／讀唔到／全部失敗）。"""
    rows, bad = scan_manifests("hkjc", now, runs, {"watch"})
    sig = None
    for r in rows:
        for op in r["manifest"].get("operations") or []:
            sp = ((op.get("detail") or {}).get("source_payload") or {}) if isinstance(op, dict) else {}
            if r["state"] in ACTIVE_STATES and isinstance(sp, dict) and sp.get("meeting"):
                sig = (r["ts"], "fixture", str(sp["meeting"]))
            elif r["state"] == "dormant":
                sig = (r["ts"], "none", "")
            if sig:
                break
        if sig:
            break
    if bad and (sig is None or max(t for t, _ in bad) > sig[0]):
        return {"state": "unknown", "reason": f"HKJC watch manifest 讀唔到（{len(bad)} 個）"}
    if sig is None:
        return {"state": "unknown", "reason": f"最近 {RUN_WINDOW_H} 鐘冇成功嘅 HKJC racecard watch"}
    if sig[1] == "none":
        return {"state": "none", "reason": "排程報官方站冇未來排位表（休季）"}
    d, _, venue = sig[2].partition("|")
    return {"state": "fixture", "date": Date.fromisoformat(d), "venue": venue, "reason": f"排程 watch 見到下一賽日 {sig[2]}"}


def hk_scheduler_race_days() -> set[Date]:
    """HKJC 排程自己（`hkjc_daily_state.json` 嘅 `meetings`，key = `日期|場地`／`日期_場地`）見過嘅賽日。
    唔靠賽日資料夾：整個場次冇建資料夾都會喺度（Sol：missing race day）。讀唔到／冇檔 = 空集（再靠資料夾）。"""
    cands = [os.environ.get("WC_HKJC_STATE"),
             str(REPO / ".agents/skills/hkjc_racing/hkjc_daily_auto/state/hkjc_daily_state.json")]
    for c in cands:
        if not c or not Path(c).exists():
            continue
        try:
            st = json.loads(Path(c).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out = set()
        keys = list((st.get("meetings") or {})) if isinstance(st, dict) else []
        if isinstance(st, dict):
            keys.append((st.get("notifications") or {}).get("racecard_available", ""))
        for k in keys:
            m = re.match(r"^(\d{4}-\d{2}-\d{2})[|_](ShaTin|HappyValley)", str(k))
            if m:
                out.add(Date.fromisoformat(m.group(1)))
        return out
    return set()


def hk_watch_race_days(runs: Path | None = None) -> set[Date]:
    """Read retained watch manifests, including days no longer in scheduler state."""
    base = (runs or (control_root() / "runs")) / "hkjc"
    out = set()
    for path in _glob_checked(str(base / "*" / "watch" / "*" / "attempt-*.json")):
        try:
            manifest = json.loads(Path(path).read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        for op in manifest.get("operations") or []:
            payload = ((op.get("detail") or {}).get("source_payload") or {}) if isinstance(op, dict) else {}
            m = re.match(r"^(\d{4}-\d{2}-\d{2})\|(ShaTin|HappyValley)$", str(payload.get("meeting", "")))
            if m and manifest.get("state") in ACTIVE_STATES:
                out.add(Date.fromisoformat(m.group(1)))
    return out


def hk_sections_expected(root: Path, now: float | None = None, runs: Path | None = None) -> Date | None:
    """pit_sections 應該已覆蓋嘅最後一個賽日 = 最近一個已過 HK_SECTIONS_GRACE_DAYS 日嘅賽日
    （賽日資料夾 ∪ 排程 state 見過嘅賽日，所以資料夾缺失都唔會漏）。"""
    cutoff = hk_today(now) - timedelta(days=HK_SECTIONS_GRACE_DAYS)
    ds = {d for d, _ in hk_meeting_dirs(root) if d <= cutoff} | {d for d in hk_scheduler_race_days() | hk_watch_race_days(runs) if d <= cutoff}
    return max(ds) if ds else None


def hk_sections_last_covered(root: Path) -> float | None:
    """pit_sections.json 內容寫住嘅 `last_date`（最後覆蓋賽日，HKT 午夜 epoch）。唔睇檔案 mtime（重寫但冇前進都會變新）。"""
    p = root / "HKJC_Sections" / "pit_sections.json"
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    ld = d.get("last_date") if isinstance(d, dict) else None
    return _hk_midnight_ts(Date.fromisoformat(str(ld))) if ld else None


# ---------------------------------------------------------------- 登記表

@dataclass(frozen=True)
class Source:
    domain: str
    name: str
    max_age_h: float | None       # None = 由 `since` 決定（按賽程，唔係固定鐘數）
    reader: object                # callable() -> epoch | None（可拋錯 → error）
    model_input: bool = True      # 有冇入模型（冇入 = 只係顯示／記錄）
    note: str = ""
    since: object = None          # callable() -> epoch | None：reader 結果要 >= 呢個時間先算新鮮
    warning: object = None        # callable() -> str | None, overrides freshness
    active: object = None         # callable() -> (bool|None, reason)：覆蓋 domain 活躍判斷（例如按賽程）


def _g(*pats):
    return lambda: newest_mtime(list(pats))


def build_sources(now: float | None = None, runs: Path | None = None) -> list[Source]:
    au, hk = _au_root(), _hk_root()
    nba = DATA / "Wong Choi NBA Analysis"
    T = tennis_provider_last
    now_ = now or time.time()
    memo: dict = {}

    def au_exp() -> dict:
        if "au" not in memo:
            memo["au"] = au_expected(now_, runs)
        return memo["au"]

    def hk_fix() -> dict:
        if "hk" not in memo:
            memo["hk"] = hk_fixture(now_, runs)
        return memo["hk"]

    # ── AU：預期場次來自 AU 排程 run 自己確認嘅場次；逐場核對產物（冇資料夾 = 缺）
    def au_reader(pats: list[str], skip_unopened: bool = False):
        def f():
            e = au_exp()
            if not e["known"]:
                raise RuntimeError(e["reason"])
            ts = []
            for d, v in e["meetings"]:
                if skip_unopened and f"{d}|{v}" in e["odds_not_open"]:
                    continue
                dirp = au_meeting_dir(au, d, v)
                t = newest_mtime([str(dirp / pat) for pat in pats]) if dirp else None
                if t is None:
                    return None
                ts.append(t)
            return min(ts) if ts else None
        return f

    def au_active(skip_unopened: bool = False):
        def f():
            e = au_exp()
            if not e["known"]:
                return None, e["reason"]
            todo = [m for m in e["meetings"] if not (skip_unopened and f"{m[0]}|{m[1]}" in e["odds_not_open"])]
            if not e["meetings"]:
                return False, "AU run 確認今日冇澳洲場次"
            if not todo:
                return False, "今日場次全部 Sportsbet 未開盤（odds_quality.split_unopened_markets）"
            return True, e["reason"]
        return f

    def betfair_state():
        e = au_exp()
        if not e["known"] and not e["meetings"]:
            return None, e["reason"]
        due, unknown = [], []
        for d, v in e["meetings"]:
            folder = au_meeting_dir(au, d, v)
            start = au_first_start(folder)
            if start is None:
                unknown.append((d, v, folder))
            elif now_ >= start - H:
                due.append((d, v, folder))
        return (due, unknown), "Betfair 首場開跑前 60 分鐘到期"

    def betfair_reader():
        state, _ = betfair_state()
        if state is None:
            return None
        due, unknown = state
        times = [newest_mtime([str(folder / "betfair_odds_history.json")]) if folder else None
                 for _, _, folder in due + unknown]
        return min(times) if times and all(t is not None for t in times) else None

    def e_meetings():
        return au_exp()["meetings"]

    def betfair_active():
        state, reason = betfair_state()
        if state is None:
            return None, reason
        due, unknown = state
        if not e_meetings():
            return False, "AU 確認今日無賽"
        if not due and not unknown:
            return True, "Betfair 未到期（首場開跑前 60 分鐘）"
        return True, reason

    def betfair_warning():
        state, reason = betfair_state()
        if state is None:
            return reason
        due, unknown = state
        if any(not folder or (newest_mtime([str(folder / "betfair_odds_history.json")]) or 0) < now_ - 30 * H for _, _, folder in due):
            return None
        if not au_exp()["known"]:
            return au_exp()["reason"]
        if unknown:
            return "未能確認首場開跑時間"
        return None

    def betfair_effective_reader():
        state, _ = betfair_state()
        if state is not None and e_meetings() and not state[0] and not state[1]:
            return now_
        return betfair_reader()

    # ── HKJC：下一賽日來自 HKJC 排程 racecard watch；賽前 HK_CARD_LEAD_DAYS 日內要有產物
    def hk_card_reader(pat: str):
        def f():
            fx = hk_fix()
            if fx["state"] != "fixture":
                return None
            dirs = sorted(Path(hk).glob(f"{fx['date'].isoformat()}_{fx['venue']}*"))
            return newest_mtime([str(d / pat) for d in dirs if d.is_dir()])
        return f

    def hk_card_active(lead: int = HK_CARD_LEAD_DAYS):
        def f():
            fx = hk_fix()
            if fx["state"] == "unknown":
                return None, fx["reason"]
            if fx["state"] == "none":
                return False, fx["reason"]
            days = (fx["date"] - hk_today(now_)).days
            if days < 0:
                return None, f"watch 報嘅下一賽日 {fx['date']} 已過（watch 資料過期）"
            if days > lead:
                return False, f"下一賽日 {fx['date']} 未到出產物時間（賽前 {lead} 日內先有）"
            return True, fx["reason"]
        return f

    def hk_sections_since():
        e = hk_sections_expected(hk, now_, runs)
        return None if e is None else _hk_midnight_ts(e)

    def hk_sections_active():
        e = hk_sections_expected(hk, now_, runs)
        return (True, f"應已覆蓋賽日 {e}") if e else (False, "冇已過緩衝嘅賽日資料夾")

    return [
        # ── 網球（raw_api_responses：每個 provider 最後一次成功抓取；WTA 官方數據 2026-11-06 起刻意唔用 —— EXP-20261026-04 REJECT／EXP-20261127-70，唔登記）
        Source("tennis", "Sportsbet 賽前盤口", 30, lambda: T("sportsbet", "/event-odds%"),
               active=lambda: tennis_event_odds_activity(now_)),
        # 路名叫 /mock/odds 係舊名，內容係真 Sportsbet 賽事列表（天天都抓，低級別日子都要有）。
        Source("tennis", "Sportsbet 網球賽事列表", 30, lambda: T("sportsbet", "/mock/odds")),
        Source("tennis", "TennisMyLife 抓取（HTTP）", 30, lambda: T("tennismylife_history")),
        Source("tennis", "TennisMyLife 匯入覆蓋（ATP 最新賽日）", TML_COVERAGE_MAX_LAG_DAYS * 24,
               lambda: tennis_history_coverage("tennismylife_history", "ATP"),
               note="睇匯入表最新 match_date 有冇前進（唔睇 created_at：成功匯入相同資料冇新行）",
               active=lambda: tennis_group_activity(now_, "ATP"), warning=lambda: tennis_import_warning(now_, runs, "ATP")),
        Source("tennis", "TennisMyLife 匯入覆蓋（Challenger 最新賽日）", TML_COVERAGE_MAX_LAG_DAYS * 24,
               lambda: tennis_history_coverage("tennismylife_history", "CHALLENGER"),
               note="Challenger 同 ATP 分開睇：一邊停咗唔會被另一邊蓋住",
               active=lambda: tennis_group_activity(now_, "CHALLENGER"), warning=lambda: tennis_import_warning(now_, runs, "CHALLENGER")),
        Source("tennis", "TennisExplorer 賽果", 30, lambda: T("tennisexplorer")),
        Source("tennis", "排名（composite）", 8 * 24, lambda: T("composite", "/rankings%")),
        Source("tennis", "Betfair 網球價（紙上 forward）", 1, lambda: tennis_latest_row("betfair_price_snapshots", "fetched_at"),
               model_input=False),
        # ── NBA（檔案 mtime；季內每日都有）
        Source("nba", "Sportsbet NBA 盤口", 30, _g(str(nba / "*/Sportsbet_Odds_*.json"))),
        Source("nba", "ESPN 比賽數據包", 30, _g(str(nba / "*/nba_game_data_*.json"))),
        Source("nba", "ESPN 快照", 30, _g(str(DATA / "NBA_ESPN_Snapshots" / "*"))),
        Source("nba", "引擎 sidecar（market_legs）", 30, _g(str(nba / "*/*.market_legs.json")), model_input=False),
        # ── AU：按 AU run 確認嘅今日場次逐個產物查（資料夾都冇 = 缺）
        Source("au", "Racecard（每個今日場次都要有）", 36, au_reader(["*Racecard.md"]), active=au_active()),
        Source("au", "Formguide（每個今日場次都要有）", 36, au_reader(["*Formguide.md"]), active=au_active()),
        Source("au", "Sportsbet 賠率快照（逐場；未開盤場次豁免）", 30, au_reader(["odds_history.json", "Odds.json"], True),
               active=au_active(True)),
        Source("au", "Betfair 賠率（逐場）", 30, betfair_effective_reader,
               active=betfair_active, warning=betfair_warning),
        Source("au", "賽果語料（CSV）", 48, _g(str(au / "AU_Historical_Raw_Race_Results.csv"))),
        Source("au", "Sportsbet 全場時間事件", 72, _g(str(au / "AU_SB_FullTime_Events.json.gz"))),
        Source("au", "WinningTime 速度基準", 8 * 24, _g(str(au / "AU_Speed_Reference.json"))),
        # ── HKJC：按排程 watch 見到嘅下一賽日睇（一星期兩個賽日，固定鐘數必誤報或漏報）
        Source("hkjc", "HKJC 排位表（下一賽日）", None, hk_card_reader("*排位表.md"),
               since=lambda: 0, active=hk_card_active()),
        Source("hkjc", "HKJC 賽績（下一賽日）", None, hk_card_reader("*賽績.md"),
               since=lambda: 0, active=hk_card_active()),
        Source("hkjc", "HKJC 晨操（下一賽日；賽前 1 日內）", None, hk_card_reader("*晨操.json"),
               since=lambda: 0, active=hk_card_active(1)),
        Source("hkjc", "HKJC 逐駒分段（pit_sections.json last_date；賽後重建）", None, lambda: hk_sections_last_covered(hk),
               since=hk_sections_since, active=hk_sections_active),
    ]


# ---------------------------------------------------------------- 判斷

def domain_activity(now: float) -> dict:
    out = {}
    for d in ("tennis", "nba", "au"):
        try:
            out[d] = tennis_activity(now) if d == "tennis" else manifest_activity(d, now)
        except Exception as exc:  # noqa: BLE001
            out[d] = (None, f"{type(exc).__name__}: {exc}")
    out["hkjc"] = (True, "按賽程逐項判斷")
    return out


def _valid_epoch(value) -> bool:
    # bool is a subclass of int. Avoid coercing arbitrary-size integers to float.
    return type(value) in (int, float) and 0 <= value < 253402300800  # start of year 10000


def check_sources(sources: list[Source], now: float | None = None, activity: dict | None = None) -> list[dict]:
    live = now is None
    now = time.time() if live else now
    activity = activity if activity is not None else domain_activity(now)
    rows = []
    for s in sources:
        err = None
        ts = None
        failed = False
        clock_error = None
        read_at = now
        try:
            ts = s.reader()
            if live:
                read_at = time.time()
            if ts is not None:
                if not _valid_epoch(ts):
                    clock_error = "來源時間格式無效"
                elif ts > read_at:
                    clock_error = "來源時間遲過檢查時間，請核對時區同系統時鐘"
                if clock_error:
                    ts = None
        except Exception as exc:  # noqa: BLE001 —— 一個來源讀唔到唔阻其他；但係唔會當休季（SQLite 撞鎖、路徑讀唔到都係問題）
            failed = True
            err = f"{type(exc).__name__}: {exc}"
        age = None if ts is None else (read_at - ts) / H
        try:
            since = s.since() if s.since else None
            if since is not None and not _valid_epoch(since):
                since = None
                clock_error = "檢查時限格式無效"
        except Exception as exc:  # noqa: BLE001
            failed = True
            since, err = None, err or f"{type(exc).__name__}: {exc}"
        if s.since:
            fresh = ts is not None and (since is None or ts >= since)
        else:
            fresh = age is not None and age <= (s.max_age_h or 0)
        try:
            act, why = s.active() if s.active else activity.get(s.domain, (None, "未知 domain"))
        except Exception as exc:  # noqa: BLE001
            failed = True
            act, why, err = None, "", err or f"{type(exc).__name__}: {exc}"
        try:
            warning = s.warning() if s.warning else None
        except Exception as exc:  # noqa: BLE001
            failed = True
            warning = f"{type(exc).__name__}: {exc}"
        if clock_error:
            status, err, fresh = "error", clock_error, False
        elif warning:
            status, err = "warn", warning
        elif err:
            status = "error"
        elif act is None and s.domain in ("tennis", "au"):
            status, err = "warn", why
        elif act is False and s.domain == "tennis":
            status = "dormant"
        elif fresh:
            status = "ok"
        elif act is True:
            status = "dead"
        elif act is False:
            status = "dormant"
        else:
            status = "error"
            err = why or "未能確認 domain 今日應否活躍"
        rows.append({"domain": s.domain, "source": s.name, "model_input": s.model_input, "max_age_h": s.max_age_h,
                     "age_h": None if age is None else round(age, 1), "fresh": fresh, "active": act, "active_reason": why,
                     "error": err, "status": status, "note": s.note, "read_failure": failed})
    return rows


FIELD_LEDGER_MAX_LAG_DAYS = 3   # NBA 休息日／網球 D−2 記錄都唔誤報


def field_alerts(day: str) -> dict:
    """判每個 domain 最近一個已記錄嘅日子（網球 18:00 先記前一日，所以朝早最新係 D−2）。
    最近記錄舊過 FIELD_LEDGER_MAX_LAG_DAYS 先當「冇數據」。只報告（`field_health_sports` 自己已經推 primary）。"""
    d0 = Date.fromisoformat(day)
    out = {}
    try:
        import field_health_sports as F
    except Exception as exc:  # noqa: BLE001
        return {"error": f"field_health_sports import: {type(exc).__name__}: {exc}"}
    for d in ("nba", "tennis"):
        try:
            dates = sorted({r["date"] for r in F.load(d) if r.get("date") and r["date"] < day})
            if not dates:
                out[d] = [{"field": "（全部欄位）", "kind": "empty", "detail": "欄位健康帳冇任何記錄"}]
                continue
            lag = (d0 - Date.fromisoformat(dates[-1])).days
            if lag > FIELD_LEDGER_MAX_LAG_DAYS:
                out[d] = [{"field": "（全部欄位）", "kind": "empty",
                           "detail": f"最近記錄 {dates[-1]}（{lag} 日前，上限 {FIELD_LEDGER_MAX_LAG_DAYS} 日）"}]
                continue
            out[d] = F.alerts(d, dates[-1])
        except Exception as exc:  # noqa: BLE001
            out[d] = [{"field": "（讀唔到）", "kind": "error", "detail": str(exc)}]
    return out


def coverage_gaps(day: str) -> dict:
    """最近一日 fill < gap_report.LOW_FILL 嘅欄（已退役除外）—— 缺口清單，唔報警。"""
    try:
        import field_health_sports as F
        thr = coverage_gap_threshold()
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    out = {}
    for d in ("nba", "tennis"):
        try:
            rows = F.load(d)
        except Exception as exc:  # noqa: BLE001
            out[d] = {"error": str(exc)}
            continue
        if not rows:
            continue
        last = max(r["date"] for r in rows if r["date"] <= day) if any(r["date"] <= day for r in rows) else None
        known = F._known(d)
        gaps = [{"field": r["field"], "fill_rate": r["fill_rate"], "n": r["n"]} for r in rows
                if r["date"] == last and not r["field"].startswith("source_lag.")
                and r.get("fill_rate") is not None and r["fill_rate"] < thr and r.get("n", 0) >= 20
                and not F._is_known(r["field"], known)]
        out[d] = {"date": last, "threshold": thr, "gaps": sorted(gaps, key=lambda g: g["fill_rate"])[:30]}
    return out


def launchd_last_exit(label: str) -> int | None:
    """launchd 自己記住嘅 `last exit code`（同 健康.sh 一樣）。讀唔到 = None（classify 當冇退出碼）。"""
    import subprocess
    try:
        r = subprocess.run(["launchctl", "print", f"gui/{os.getuid()}/com.antigravity.{label}"],
                           capture_output=True, text=True, timeout=10, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"launchctl 查詢失敗: {exc}") from exc
    if r.returncode:
        raise RuntimeError(f"launchctl 服務未載入／查詢失敗 (exit {r.returncode})")
    m = re.search(r"last exit code = (-?\d+)", r.stdout or "")
    return int(m.group(1)) if m else None


JOB_CHECK_UNAVAILABLE = "（job_freshness 讀唔到）"


def schedule_freshness(levels: dict | None = None) -> list[dict]:
    """沿用 job_freshness.classify（同 健康.sh 同一個判斷），而且帶埋 launchd 真實退出碼：
    只有舊輸出而今次崩潰，唔會報健康直到輸出過期。回「bad」清單；`levels` 傳入嘅話逐個 job 記低觀察結果
    （ok｜warn｜bad｜removed＝刻意暫停／未安裝），畀 Telegram 去重判斷恢復。"""
    try:
        import job_freshness as J
    except Exception as exc:  # noqa: BLE001
        return [{"label": JOB_CHECK_UNAVAILABLE, "check_failed": True, "level": "bad", "message": str(exc)}]
    out = []
    plist_dir = HOME / "Library" / "LaunchAgents"
    for label in J.REGISTRY:
        if label not in J.STEP_LABELS and not (plist_dir / f"com.antigravity.{label}.plist").exists():
            if levels is not None:
                levels[label] = "removed"              # 刻意暫停／未安裝（例如 research-review 11-25 暫停）
            continue
        check_failed = False
        try:
            level, msg = J.classify(label, None if label in J.STEP_LABELS else launchd_last_exit(label))
        except Exception as exc:  # noqa: BLE001
            check_failed = True
            level, msg = "warn", f"{type(exc).__name__}: {exc}"
        if levels is not None:
            levels[label] = level
        if level in ("bad", "warn"):
            out.append({"label": label, "level": level, "message": msg, **({"check_failed": True} if check_failed else {})})
    return out


REQUIRED_SCHEDULE_UNVERIFIED = "（未能核對）"


def required_schedule_check(agents: Path | None = None) -> dict:
    """必要排程 plist 有冇唔見咗／壞咗：沿用 runtime_launchd 嘅應裝清單同函式（同 健康.sh 一樣），唔另寫名單。
    schedule_freshness 見 plist 唔見咗只會當「removed」靜靜清警報，所以缺漏要喺呢度另外報。
    讀唔到（import 失敗、LaunchAgents 目錄讀唔到）回 {"error": …} = 未能核對，唔當正常。"""
    agents = agents or HOME / "Library" / "LaunchAgents"
    try:
        import runtime_launchd as R
        os.listdir(agents)   # 目錄讀唔到就拋錯；唔係 exists() 會全部 False，扮晒「唔見咗」
        paused = R.paused_launchd_labels(strict=True)
        missing = R.missing_plists(agents, paused=paused)
        aux = R.required_auxiliary_status(agents, paused_labels=paused)
        labels = [label for group in (*R.DOMAIN_LABELS.values(), R.CENTRAL_LABELS) for label in group]
        labels += list(R.REQUIRED_AUXILIARY_LABELS)
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}
    missing += [item["label"] for item in aux if item["status"] == "missing"]
    invalid = [item["label"] for item in aux if item["status"] == "invalid"]
    return {"labels": [label for label in labels if label not in paused], "missing": missing, "invalid": invalid, "paused": [label for label in labels if label in paused]}


def tennis_output_checks(day: str, db: Path | None = None, now: float | None = None) -> list[dict]:
    """Compare the latest scheduled settlement date with its seven preceding days."""
    from statistics import median

    local_now = datetime.fromtimestamp(time.time() if now is None else now, ZoneInfo("Australia/Sydney"))
    target = Date.fromisoformat(day) - timedelta(days=1 if local_now.hour >= 18 else 2)
    start = (target - timedelta(days=7)).isoformat()
    end = target.isoformat()
    checks = []
    con = _ro(db)
    try:
        scheduled = con.execute("SELECT 1 FROM prop_tracker WHERE match_date = ? LIMIT 1", (end,)).fetchone() is not None
        queries = {
            "TennisExplorer 賽果有效行": """SELECT m.match_date, COUNT(*) FROM match_results r
                JOIN matches m ON m.id=r.match_id WHERE r.source_provider='tennisexplorer'
                AND r.winner_player_id IS NOT NULL AND m.match_date BETWEEN ? AND ? GROUP BY m.match_date""",
            "TennisExplorer 歷史有效行": """SELECT match_date, COUNT(*) FROM player_match_history
                WHERE source_provider='tennisexplorer' AND history_status='ACTIVE'
                AND match_date BETWEEN ? AND ? GROUP BY match_date""",
        }
        for name, query in queries.items():
            counts = dict(con.execute(query, (start, end)).fetchall())
            # 有賽程就應該有行；唔可以要求「之前七日有行」，否則來源斷滿七日就會自己變返「休眠」。
            bad = scheduled and not counts.get(end, 0)
            checks.append((name, "dead" if bad else ("ok" if counts.get(end, 0) else "dormant"),
                           f"{end} 有效行 {counts.get(end, 0)}；之前七日 {sum(v for d, v in counts.items() if d < end)}"))
        rows = con.execute("""SELECT match_date, COUNT(*),
            SUM(CASE WHEN result_status IN ('WIN','LOSS','WON','LOST','VOID') THEN 1 ELSE 0 END)
            FROM prop_tracker WHERE match_date BETWEEN ? AND ? GROUP BY match_date""", (start, end)).fetchall()
        rates = {d: settled / total for d, total, settled in rows if total}
        prior = [v for d, v in rates.items() if d < end]
        current = rates.get(end)
        current_total = next((total for d, total, _ in rows if d == end), 0)
        baseline = median(prior) if prior else None
        sufficient = current_total >= 20
        bad = sufficient and current is not None and baseline is not None and current < .5 and baseline > .8
        # 絕對下限：滾動中位數會跟住故障跌（12-27 試過結算率 0% 都報 ok）。
        warn = sufficient and current is not None and (current < .5 or (
            baseline is not None and current < .8 and baseline - current > .15))
        detail = f"{end} 結算率 {current:.1%}" if current is not None else f"{end} 沒有 prop 記錄"
        if not sufficient:
            detail += f"，樣本不足（{current_total}/20）"
        detail += f"，之前七日中位數 {baseline:.1%}" if baseline is not None else "，之前七日資料不足"
        checks.append(("網球 prop 結算率", "dead" if bad else ("warn" if warn else ("ok" if sufficient and current is not None and baseline is not None else "dormant")), detail))
    finally:
        con.close()
    return [{"domain": "tennis", "source": name, "status": status, "error": detail,
             "model_input": False, "max_age_h": None, "age_h": None, "fresh": status == "ok",
             "active": status != "dormant", "active_reason": "", "note": "", "measurement": True}
            for name, status, detail in checks]


def hk_live_price_checks(now: float, *, root: Path | None = None) -> list[dict]:
    """Cover both days: the daily check can run before Hong Kong racing begins."""
    tag = {"domain": "hkjc", "source": "港馬臨場收價"}
    try:
        for path in (REPO / ".agents/skills", REPO / ".agents/skills/hkjc_racing/hkjc_daily_auto"):
            if str(path) not in sys.path:
                sys.path.insert(0, str(path))
        from hkjc_live_windows import audit_meeting
        at = datetime.fromtimestamp(now, ZoneInfo("Asia/Hong_Kong"))
        days = {at.date(), at.date() - timedelta(days=1)}
        pairs = hk_meeting_dirs(root or _hk_root())
    except Exception as exc:
        return [{**tag, "status": "error", "error": type(exc).__name__,
                 "runtime": {"code": "hk_live_unreadable"}}]
    result = []
    for day, folder in pairs:
        if day not in days or not re.fullmatch(r"\d{4}-\d\d-\d\d_(ShaTin|HappyValley)", folder.name):
            continue
        source = {**tag, "source": f"港馬臨場收價 {folder.name}"}
        try:
            record = audit_meeting(folder, at)
            n, matched = record["samples"], record["both"]
            gaps = set(record["ordinary_missing"]) | set(record["exotic_missing"])
            races = sorted({int(s.split("/")[0][1:]) for s in gaps})
            message = f"已過 {n} 格，獨贏位置同組合盤都有收價 {matched} 格"
            for key, kind in (("ordinary_missing", "獨贏或位置"), ("exotic_missing", "連贏或位置 Q")):
                if record[key]:
                    message += f"，{kind}欠 " + "、".join(record[key][:8])
            if not record["timetable_verified"]:
                message += "，未能核實全日場數"
            result.append({**source, "status": ("warn" if gaps else "ok" if n or not record["timetable_verified"] else "dormant"),
                           "error": message if n or not record["timetable_verified"] else "等臨場收價",
                           "runtime": {**record, "code": "hk_live", "date": day.isoformat(), "matched": matched, "races": races}})
        except Exception as exc:
            result.append({**source, "status": "error", "error": f"未能核對收價（{type(exc).__name__}）",
                           "runtime": {"code": "hk_live_unreadable", "date": day.isoformat()}})
    return result


HK_FIELD_SOURCE = "港馬組合出賽名單"



def au_sectional_check(now: float, *, root: Path | None = None, runs: Path | None = None) -> dict:
    """昨日逐場賽前封印，不共用前向測試嘅分母，唔會追寫開跑後嘅數據。"""
    zone = ZoneInfo("Australia/Sydney")
    end = datetime.fromtimestamp(now, zone).replace(hour=0, minute=0, second=0, microsecond=0)
    yesterday = end - timedelta(seconds=1)
    day = yesterday.date().isoformat()
    source = {"domain": "au", "source": "賽前分段留證"}
    try:
        scripts = str(REPO / ".agents/skills/au_racing/au_wong_choi_auto/scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        import au_sectional_audit
        expected = au_expected(yesterday.timestamp(), runs)
        venues = [v for d, v in expected["meetings"] if d == day]
        report = au_sectional_audit.audit_day(root or _au_root(), day, expected_venues=venues,
                                              after_day=datetime.fromtimestamp(now, zone))
        stats = report["verified"]
        total = report.get("expected", 0)
        sealed = stats.get("races", 0)
        missing = report.get("missing_meetings", 0)
        pages = stats.get("unavailable_races", 0)
        horses = stats.get("horses", 0)
        ok = stats.get("ok", 0)
        history = stats.get("no_history", 0)
        identity = stats.get("identity_mismatch", 0)
        input_errors = stats.get("input_error", 0)
        changed = stats.get("missing_moved", 0)
        legacy = report["creation_only"].get("races", 0)
        summary = [f"{day} 有完成時間嘅封存 {sealed}/{total} 場"]
        if report.get("cancelled"):
            summary.append(f"已核實取消 {report['cancelled']} 場，分開記錄")
        if horses:
            summary.append(f"{ok}/{horses} 匹有分段數據，{history} 匹冇往績")
        splits = report.get("segments") or {}
        source_problems = au_sectional_audit.source_problems(splits, sealed)
        if exposure := au_sectional_audit.input_summary(splits):
            summary.append(exposure)
        if source_problems:
            summary.append(au_sectional_audit.source_summary(source_problems))
        if splits.get("unavailable"):
            summary.append("未能核對逐段往績")
        elif splits:
            summary.append(f"逐段對到 {splits['verified_races']}/{total} 場、{splits['verified_runners']} 匹"
                           f"（往績有首段 200 米 {splits['runner_first']} 匹、正中 200 米 {splits['runner_middle']} 匹、"
                           f"末段 200 米 {splits['runner_last']} 匹，同一仗三段齊 {splits['runner_all_three_same_run']} 匹）")
            if splits['cell_invalid']:
                summary.append(f"異常分段 {splits['cell_invalid']} 格，冇計入覆蓋")
        if legacy:
            summary.append(f"{legacy} 場舊格式只有建立時間，另列唔計")
        if missing:
            summary.append(f"{missing} 個馬場搵唔到資料夾")
        if not expected["known"]:
            summary.append("未核實完整馬場名單")
        if pages:
            summary.append(f"{pages} 場評分時全場未用到分段頁")
        if partial := au_sectional_audit.partial_summary(stats):
            summary.append(partial)
        if input_errors:
            summary.append(f"{input_errors} 匹分段輸入讀取失敗")
        if identity:
            summary.append(f"{identity} 匹身份對唔上")
        if changed:
            summary.append(f"{changed} 匹冇分段數據但分數有變")
        if report.get("unverified_cancellation"):
            summary.append("取消場次未能核實，保留原場數")
        if missing or sealed + legacy != total or identity or changed or splits.get("placeholder_impact"):
            state = "error"
        elif (legacy or not expected["known"] or pages or input_errors or stats.get("no_prerace_page")
              or splits.get("unavailable") or splits.get("cell_invalid") or exposure or source_problems
              or report.get("unverified_cancellation")):
            state = "warn"
        else:
            state = "ok" if total else "dormant"
        return {**source, "status": state, "error": "，".join(summary),
                "runtime": {"code": "sectional", "samples": total, "sealed": sealed, "pages": pages, "legacy": legacy,
                            "horses": horses, "covered": ok, "no_history": history, "input_error": input_errors,
                            "moved": changed, "missing_venues": missing, "mismatched": identity,
                            "invalid_cells": splits.get("cell_invalid", 0),
                            "placeholder_impact": splits.get("placeholder_impact", 0),
                            "placeholder_unverified": splits.get("placeholder_unverified", 0),
                            "partial_races": stats.get("partial_races", 0),
                            "partial_missing_horses": stats.get("partial_missing_horses", 0),
                            "segments": splits, "unverified_segments": sum(source_problems.values()),
                            "cancelled": report.get("cancelled", 0),
                            "known": bool(expected["known"]), "date": day}}
    except Exception as exc:
        return {**source, "status": "error", "error": f"{day} 未完成核對（{type(exc).__name__}）",
                "runtime": {"code": "read_error"}}


def daily_observations(day, now):
    """Additional source evidence, separate from alarms and repair decisions."""
    elapsed = datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney"))
    if elapsed.date().isoformat() != day:
        return {}
    out = {}
    try:
        from fixed_quote_health import FOLDER, audit
        # Only folders explicitly present in today's active AU root. Absence
        # cannot distinguish no meeting from an incomplete scheduling pass.
        folders = [folder for folder in _au_root().glob(day + " *")
                   if FOLDER.fullmatch(folder.name) and not folder.is_symlink() and folder.is_dir()]
        if folders:
            out["fixed_q"] = audit(folders, day=day, now=elapsed)
    except Exception:
        out["fixed_q"] = {"code": "check_unavailable"}
    return out



def build(day: str | None = None, now: float | None = None) -> dict:
    day = day or Date.today().isoformat()
    now = now or time.time()
    src = check_sources(build_sources(now), now)
    try:
        src.extend(tennis_output_checks(day, now=now))
    except Exception as exc:  # noqa: BLE001
        src.append({"domain": "tennis", "source": "網球有效行及結算率檢查", "status": "error", "check_failed": True,
                    "error": f"{type(exc).__name__}: {exc}", "model_input": False,
                    "max_age_h": None, "age_h": None, "fresh": False, "active": None,
                    "active_reason": "", "note": ""})
    fa = field_alerts(day)
    cg = coverage_gaps(day)
    job_levels: dict = {}
    import experiment_branch_audit
    try:
        experiments = {"missing": experiment_branch_audit.missing_experiments(experiment_branch_audit.REPO)}
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        experiments = {"error": str(exc)}
    rep = {"version": VERSION, "date": day, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "sources": src, "field_alerts": fa, "coverage_gaps": cg, "stale_jobs": schedule_freshness(job_levels),
           "job_levels": job_levels, "required_schedules": required_schedule_check(),
           "runtime_checks": [au_sectional_check(now), *hk_live_price_checks(now)],
           "source_observations": daily_observations(day, now), "experiment_branches": experiments}
    errors = [s for s in src if s["status"] in ("error", "warn")]
    dead = [s for s in src if s["status"] == "dead"]
    check_errors = ([fa["error"]] if isinstance(fa.get("error"), str) else []) + \
                   ([f"coverage: {cg['error']}"] if isinstance(cg.get("error"), str) else [])
    # 個別 domain 讀／檢查出錯（欄位帳讀唔到、覆蓋表讀唔到）= 檢查本身有問題，總結唔可以全綠
    for d, v in fa.items():
        if isinstance(v, list):
            check_errors += [f"field_alerts[{d}]: {a.get('detail') or a.get('field')}" for a in v if a.get("kind") == "error"]
    for d, v in cg.items():
        if isinstance(v, dict) and v.get("error"):
            check_errors.append(f"coverage[{d}]: {v['error']}")
    rs = rep["required_schedules"]
    if rs.get("error"):
        check_errors.append(f"必要排程未能核對：{rs['error']}")
    missing_jobs = len(rs.get("missing") or []) + len(rs.get("invalid") or [])
    runtime_bad = [r for r in rep["runtime_checks"] if r.get("status") in ("error", "warn", "dead", "failed")]
    nfa = sum(len(v) for v in fa.values() if isinstance(v, list))
    rep["summary"] = {"dead_sources": len(dead), "error_sources": len(errors), "check_errors": check_errors,
                      "dormant_domains": sorted({s["domain"] for s in src if s["status"] == "dormant"}),
                      "field_alerts": nfa, "stale_jobs": len(rep["stale_jobs"]), "runtime_issues": len(runtime_bad),
                      "missing_schedules": missing_jobs,
                      "ok": not dead and not errors and not check_errors and not runtime_bad and nfa == 0
                      and not rep["stale_jobs"] and not missing_jobs}
    return rep


# ---------------------------------------------------------------- 輸出

def render(rep: dict) -> str:
    L = [f"📊 每日數據健康（{rep['date']}）"]
    s = rep["summary"]
    experiments = rep.get("experiment_branches") or {}
    if experiments.get("error"):
        L.append(f"  ⚠️ 實驗記錄分支檢查失敗：{experiments['error']}")
    missing = experiments.get("missing") or {}
    if missing:
        examples = [f"{name}（{branch}）" for name in sorted(missing) for branch in sorted(missing[name])]
        L.append(f"  ⚠️ 實驗記錄未見於 origin/main：{len(missing)} 份；" + "、".join(examples[:3]))
    L.append(f"死來源 {s['dead_sources']}｜讀唔到／未能確認 {s.get('error_sources', 0)}｜欄位警報 {s['field_alerts']}｜過期排程 {s['stale_jobs']}"
             + f"｜必要排程缺漏 {s.get('missing_schedules', 0)}"
             + (f"｜休季／冇賽事：{'、'.join(s['dormant_domains'])}" if s["dormant_domains"] else ""))
    for e in s.get("check_errors", []):
        L.append(f"  ❌ 檢查本身出錯：{e}")
    for r in rep["sources"]:
        icon = {"ok": "✅", "dead": "❌", "dormant": "💤", "error": "❌", "warn": "⚠️"}[r["status"]]
        age = "從未" if r["age_h"] is None else f"{r['age_h']:.0f} 鐘前"
        lim = "按賽程" if r["max_age_h"] is None else f"上限 {r['max_age_h']:g} 鐘"
        extra = f" 〔{r['error']}〕" if r["error"] else ""
        display = r["error"] if r.get("measurement") else f"{age}（{lim}）"
        if r.get("measurement"):
            extra = ""
        L.append(f"  {icon} [{r['domain']}] {r['source']}：{display}"
                 + ("" if r["model_input"] else "〔唔入模型〕") + extra
                 + (f" — {r['note']}" if r["note"] and r["status"] != "ok" else ""))
    for r in rep.get("runtime_checks") or []:
        if r.get("status") in ("warn", "error", "dead", "failed"):
            L.append(f"  ⚠️ [{r.get('domain')}] {r.get('source')}：{r.get('error')}")
    for d, al in rep["field_alerts"].items():
        if isinstance(al, list):
            for a in al:
                L.append(f"  ❌ [{d}] 欄位 {a['field']}：{a.get('kind')} {a.get('detail', '')}")
    for j in rep["stale_jobs"]:
        L.append(f"  ❌ 排程 {j.get('label')}：{j.get('message')}")
    rs = rep.get("required_schedules") or {}
    for label in rs.get("missing") or []:
        L.append(f"  ❌ 必要排程 {label.removeprefix('com.antigravity.')}：plist 唔見咗（要人手核實裝返；刻意停就放入 paused-launchd）")
    for label in rs.get("invalid") or []:
        L.append(f"  ❌ 必要排程 {label.removeprefix('com.antigravity.')}：plist 讀唔到／格式壞")
    for d, g in rep["coverage_gaps"].items():
        if isinstance(g, dict) and g.get("gaps"):
            L.append(f"  📝 [{d}] 填唔滿嘅輸入欄 {len(g['gaps'])} 個（{g['date']}，<{g.get('threshold', 0):.0%}），最低：" +
                     "、".join(f"{'.'.join(x['field'].split('.')[-2:])} {x['fill_rate']:.0%}" for x in g["gaps"][:3]))
    return "\n".join(L)


def _alarm_state(rep: dict) -> dict[str, str]:
    """來源及排程 key → bad|ok|gone。欄位同其他檢查喺 _followup 補入 open。
    ok = 確實觀察到健康（來源新鮮、排程 job level ok）；dead→dormant／error 唔係恢復，所以唔記。
    gone = job 刻意暫停／未安裝：靜靜清走舊警報，唔當恢復。"""
    m: dict[str, str] = {}
    for r in rep["sources"]:
        k = f"src:{r['domain']}:{r['source']}"
        if r["status"] in ("dead", "error", "warn"):
            m[k] = "bad"
        elif r["status"] == "ok":
            m[k] = "ok"
    for r in rep.get("runtime_checks") or []:
        if not isinstance(r, dict) or not r.get("source"):
            continue
        k = f"runtime:{r.get('domain')}:{r['source']}"
        if r.get("status") in ("warn", "error", "dead", "failed"):
            m[k] = "bad"
        elif r.get("status") == "ok":
            m[k] = "ok"
    if rep.get("job_levels"):
        m[f"job:{JOB_CHECK_UNAVAILABLE}"] = "ok"
    for label, level in (rep.get("job_levels") or {}).items():
        k = f"job:{label}"
        if level == "ok":
            m[k] = "ok"
        elif level == "removed":
            m[k] = "gone"
    for j in rep["stale_jobs"]:
        m[f"job:{j.get('label')}"] = "bad"
    rs = rep.get("required_schedules") or {}
    if rs.get("error"):
        m[f"sched:{REQUIRED_SCHEDULE_UNVERIFIED}"] = "bad"     # 未能核對 ≠ 正常；亦唔將任何 label 當恢復
    elif rs:
        m[f"sched:{REQUIRED_SCHEDULE_UNVERIFIED}"] = "ok"
        for label in rs.get("paused") or []:
            m[f"sched:{label}"] = "gone"
        bad = set(rs.get("missing") or []) | set(rs.get("invalid") or [])
        for label in rs.get("labels") or []:
            m[f"sched:{label}"] = "bad" if label in bad else "ok"
        for label in bad - set(rs.get("labels") or []):
            m[f"sched:{label}"] = "bad"
    return m


def _runtime_fingerprint(entry: dict) -> str:
    runtime = entry.get("runtime") or {}
    if runtime.get("code") in ("hk_live", "hk_live_unreadable"):
        problem = {"code": runtime.get("code"), "races": sorted(runtime.get("races") or []),
                   "ordinary_missing": sorted(runtime.get("ordinary_missing") or []),
                   "exotic_missing": sorted(runtime.get("exotic_missing") or []),
                   "unverified_reason": runtime.get("unverified_reason")}
    else:
        problem = runtime
    return json.dumps({"status": entry.get("status"), "runtime": problem}, sort_keys=True, ensure_ascii=False)


def _followup(rep):
    """每件警報嘅下游說明，同 code 可以確定嘅人手動作。"""
    from self_repair_triage import known_cause

    details, actions = {}, {}
    for kind, rows in (("src", rep["sources"]), ("runtime", rep.get("runtime_checks", []))):
        for row in rows:
            if row.get("status") not in ("warn", "dead", "failed", "error") or not row.get("source"):
                continue
            key = f"{kind}:{row['domain']}:{row['source']}"
            error = row.get("error") or ""
            details[key] = error or row["status"]
            cause = known_cause(None, error)
            if cause and cause[0] == "kelvin":
                actions[key] = f"{row['source']}：{cause[1]}"
            elif re.search(r"\b(?:HTTP(?: status| error)?[ :=]+40[12]|401 Unauthorized|402 Payment Required|(?<!no )login required|not logged in)\b", error, re.I):
                actions[key] = f"{row['source']}：請核實來源帳戶登入或付款要求"
            elif row.get("check_failed") or (row.get("runtime") or {}).get("code") == "read_error":
                actions[key] = f"請核對 {row['source']}，檢查本身讀取失敗"
    dormant = set((rep.get("summary") or {}).get("dormant_domains") or ())
    for domain, alerts in rep.get("field_alerts", {}).items():
        if isinstance(alerts, list):
            for alert in alerts:
                if alert.get("kind") == "empty" and domain in dormant:
                    continue            # 休季欄位帳冇記錄係預期，唔開警報（覆核甲5）；完整報告照列
                if alert.get("kind") != "error":
                    details[f"field:{domain}:{alert['field']}"] = f"{alert['field']}：{alert.get('detail') or alert.get('kind')}"
    for job in rep["stale_jobs"]:
        key = f"job:{job['label']}"
        details[key] = job.get("message") or job["label"]
        if job.get("check_failed"):
            actions[key] = f"請核對排程檢查 {job['label']}：{details[key]}"
    required = rep.get("required_schedules") or {}
    for field, action in (("missing", "plist 唔見咗，請核實是否裝返"), ("invalid", "plist 讀唔到，請核實修復")):
        for label in required.get(field, []):
            key = f"sched:{label}"
            details[key] = actions[key] = f"{action}：{label.removeprefix('com.antigravity.')}"
    if required.get("error"):
        key = f"sched:{REQUIRED_SCHEDULE_UNVERIFIED}"
        details[key] = actions[key] = "必要排程檢查失敗，請核對：" + required["error"]
    for err in rep.get("summary", {}).get("check_errors", []):
        if not err.startswith("必要排程未能核對："):
            key = "check:" + err.partition(":")[0]
            details[key] = actions[key] = "請核對失敗嘅檢查：" + err
    experiments = rep.get("experiment_branches") or {}
    if experiments.get("error"):
        details["check:experiment_branches"] = actions["check:experiment_branches"] = "實驗分支檢查失敗，請核對檢查器"
    if experiments.get("missing"):
        details["experiments:missing"] = f"實驗記錄未入 main：{len(experiments['missing'])} 份，見報告 experiment_branches.missing"
    return details, actions


def render_telegram(lines):
    from itertools import islice
    return "\n".join(["📊 資料健康｜要你跟進", *[" ".join(line.split())[:90] for line in islice(lines, 7)]])


def write_and_notify(rep: dict, telegram: bool, *, check_failed=False) -> dict:
    from shared_wong_choi import board_intake
    from ledger_io import atomic_write_text

    out_dir = control_root() / "data_health"
    out_dir.mkdir(parents=True, exist_ok=True)
    day = rep["date"]
    output = out_dir / (f"{day}.failed.json" if check_failed else f"{day}.json")
    result = {"written": str(output), "telegram_sent": 0}
    with (out_dir / ".lock").open("a") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        payload = json.dumps(rep, ensure_ascii=False, indent=1)
        atomic_write_text(output, payload)
        state_p = out_dir / "alert_state.json"
        try:   # 同舊版一樣：讀唔到就當冇 state，日報照出（覆核甲6）
            state = json.loads(state_p.read_text()) if state_p.exists() else {}
        except (OSError, ValueError) as exc:
            print(f"alert_state.json 讀唔到，當冇去重紀錄重建：{type(exc).__name__}: {exc}", file=sys.stderr)
            state = {}
        if not isinstance(state, dict):
            state = {}
        if max(state.get("date", ""), state.get("last_attempt", "")) > day:      # 歷史補跑只重建當日報告
            return result
        state["last_attempt"] = day
        if not check_failed:
            atomic_write_text(out_dir / "latest.json", payload)
        cur = _alarm_state(rep)
        details, actions = _followup(rep)
        opened = state.setdefault("open", {})
        receipts = state.setdefault("notified", {key: day for key in opened if key in actions})
        escalated = state.setdefault("escalated", {})
        dormant = set((rep.get("summary") or {}).get("dormant_domains") or ())
        for key in (() if check_failed else opened):
            if key.startswith("field:") and key not in details:
                domain = key.split(":", 2)[1]
                rows = rep.get("field_alerts", {}).get(domain)
                if isinstance(rows, list) and not any(r.get("kind") in ("empty", "error") for r in rows):
                    cur[key] = "ok"
                elif isinstance(rows, list) and domain in dormant and not any(r.get("kind") == "error" for r in rows):
                    cur[key] = "gone"       # 休季：舊欄位警報收起（唔當恢復），唔會長留 open
            if key.startswith("check:") and key not in details:
                cur[key] = "ok"
        if "missing" in (rep.get("experiment_branches") or {}) and not rep["experiment_branches"].get("error"):
            cur["experiments:missing"] = "ok"
        cur.update(dict.fromkeys(details, "bad"))
        due = {}
        overdue = []
        # 同 board_intake 維修門檻一致：只有 dead／error 來源會開維修單，所以只有佢哋可以「維修冇結果」。
        repairable = {f"src:{r['domain']}:{r['source']}" for r in rep["sources"] if r.get("status") in ("dead", "error")}
        for key, status in cur.items():
            if status in ("ok", "gone"):
                for mapping in (opened, receipts, escalated):
                    mapping.pop(key, None)
                continue
            first = opened.setdefault(key, day)
            if key in actions and key not in receipts:
                due[key] = actions[key]
            elif (key not in actions and key not in escalated and key in repairable
                  and (Date.fromisoformat(day) - Date.fromisoformat(first)).days > 3):
                overdue.append(key)
            if key not in actions:
                receipts.pop(key, None)
        if overdue:
            # 只升級真係交咗維修隊（board_intake 門檻）嘅警報；觀察項目留喺板上。合併做一行（覆核甲2）。
            results = board_intake.health_results(control_root())
            overdue = [key for key in overdue if results.get(board_intake.health_key(key), "") < opened[key]]
            if overdue:
                names = "、".join(overdue[:2]) + ("…" if len(overdue) > 2 else "")
                due["escalation"] = f"維修隊逾三日未有結果 {len(overdue)} 件：{names}（詳見 self_repair/boards.json）"
        if check_failed:
            state.setdefault("details", {}).update(details)
            state.setdefault("observed", {}).update(cur)
        else:
            state.update(date=day, observed=cur, details=details, runtime={
                f"runtime:{r.get('domain')}:{r['source']}": _runtime_fingerprint(r)
                for r in rep.get("runtime_checks", []) if r.get("source") and r.get("status") in ("warn", "error", "dead", "failed")})
        atomic_write_text(state_p, json.dumps(state, ensure_ascii=False))
        batch = list(due)[:7]
        if telegram and batch:
            import racing_telegram
            if confirmed_sent(racing_telegram.send_message(render_telegram(due[k] for k in batch), audience="primary")):
                for key in batch:
                    if key == "escalation":
                        escalated.update(dict.fromkeys(overdue, day))     # 每件只升級一次
                    else:
                        receipts[key] = day
                atomic_write_text(state_p, json.dumps(state, ensure_ascii=False))
                result["telegram_sent"] = 1
    return result


def main(argv=None) -> int:
    """退出碼：0 = 全部正常；1 = 搵到問題（設計如此）；2 = 檢查本身崩潰（唔准當成「搵到問題」）。"""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)
    rep = None
    try:
        try:
            rep = build(a.date)
        except Exception as exc:
            if a.write:
                incident = {"date": a.date or Date.today().isoformat(), "sources": [], "stale_jobs": [],
                            "summary": {"check_errors": [f"daily_run: {type(exc).__name__}: {exc}"]}}
                write_and_notify(incident, a.telegram, check_failed=True)
            raise
        if a.write:
            rep["output"] = write_and_notify(rep, a.telegram)
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        if rep is not None:
            print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else render(rep))
        print(f"data_health_daily 崩潰：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else render(rep))
    return 0 if rep["summary"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
