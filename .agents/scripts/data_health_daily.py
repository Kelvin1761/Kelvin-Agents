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
    python3 data_health_daily.py --write --telegram   # 排程用：寫 <WongChoiControl>/data_health/<日>.json，新 ❌ 推 primary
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
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for _p in (str(HERE), str(REPO), str(REPO / ".agents/skills/shared_wong_choi"), str(REPO / ".agents/skills/shared_racing/scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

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
ACTIVITY_MODES = {"tennis": {"daily"}, "nba": {"pregame"}, "au": {"morning", "evening"}}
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
        found = []
        def visit(value):
            if isinstance(value, dict):
                name = value.get("stage") or value.get("step") or value.get("source")
                if name == "history_lowtier":
                    kind = str(value.get("kind") or "").upper()
                    applies = not kind or group is None or (kind == "CHALLENGER") == (group == "CHALLENGER")
                    if applies:
                        if value.get("status") in ("failed", "error") or value.get("error") or value.get("warning"):
                            found.append(True)
                        elif value.get("status") in ("ok", "succeeded", "success", "complete", "completed"):
                            found.append(False)
                for child in value.values():
                    visit(child)
            elif isinstance(value, list):
                for child in value:
                    visit(child)
        visit(obj)
        return any(found) if found else None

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
    return "最新 history_lowtier 匯入失敗" if latest and latest[1] else None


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
        Source("tennis", "Sportsbet 賽前盤口", 30, lambda: T("sportsbet", "/event-odds%")),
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


def schedule_freshness(levels: dict | None = None) -> list[dict]:
    """沿用 job_freshness.classify（同 健康.sh 同一個判斷），而且帶埋 launchd 真實退出碼：
    只有舊輸出而今次崩潰，唔會報健康直到輸出過期。回「bad」清單；`levels` 傳入嘅話逐個 job 記低觀察結果
    （ok｜warn｜bad｜removed＝刻意暫停／未安裝），畀 Telegram 去重判斷恢復。"""
    try:
        import job_freshness as J
    except Exception as exc:  # noqa: BLE001
        return [{"label": "（job_freshness 讀唔到）", "level": "bad", "message": str(exc), "read_failure": True}]
    out = []
    plist_dir = HOME / "Library" / "LaunchAgents"
    for label in J.REGISTRY:
        if label not in J.STEP_LABELS and not (plist_dir / f"com.antigravity.{label}.plist").exists():
            if label == "central-wong-choi.offsite-backup":
                try:
                    from offsite_backup import CONFIG
                    paused = control_root() / "paused-launchd" / f"com.antigravity.{label}.plist"
                    missing = CONFIG.is_file() and not paused.exists()
                except Exception as exc:  # noqa: BLE001 - keep all other job checks running
                    if levels is not None:
                        levels[label] = "bad"
                    out.append({"label": label, "level": "bad", "read_failure": True,
                                "message": f"未能核對異地備份排程（{type(exc).__name__}）"})
                    continue
                if missing:
                    if levels is not None:
                        levels[label] = "bad"
                    out.append({"label": label, "level": "bad",
                                "message": "異地備份已設定，但搵唔到排程，請核對上次成功時間"})
                    continue
            if levels is not None:
                levels[label] = "removed"              # 刻意暫停／未安裝（例如 research-review 11-25 暫停）
            continue
        failed = False
        try:
            level, msg = J.classify(label, None if label in J.STEP_LABELS else launchd_last_exit(label))
        except Exception as exc:  # noqa: BLE001
            failed = True
            level, msg = "warn", f"{type(exc).__name__}: {exc}"
        if levels is not None:
            levels[label] = level
        if level in ("bad", "warn"):
            out.append({"label": label, "level": level, "message": msg, "read_failure": failed})
    return out


def tennis_output_checks(day: str, db: Path | None = None, now: float | None = None) -> list[dict]:
    """Compare the latest scheduled settlement date with its seven preceding days."""
    from statistics import median

    local_now = datetime.fromtimestamp(time.time() if now is None else now, ZoneInfo("Australia/Sydney"))
    target = Date.fromisoformat(day) - timedelta(days=1 if local_now.hour >= 18 else 2)
    start = (target - timedelta(days=7)).isoformat()
    end = target.isoformat()
    checks = []
    con = _ro(db)
    diagnostic_note = ""
    try:
        con.execute("PRAGMA query_only=ON")
        con.execute("BEGIN")  # one consistent read-only snapshot for checks and details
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
            bad = scheduled and not counts.get(end, 0) and any(v for d, v in counts.items() if d < end)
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
        warn = sufficient and current is not None and baseline is not None and current < .8 and baseline - current > .15
        detail = f"{end} 結算率 {current:.1%}" if current is not None else f"{end} 沒有 prop 記錄"
        if not sufficient:
            detail += f"，樣本不足（{current_total}/20）"
        detail += f"，之前七日中位數 {baseline:.1%}" if baseline is not None else "，之前七日資料不足"
        checks.append(("網球 prop 結算率", "dead" if bad else ("warn" if warn else ("ok" if sufficient and current is not None and baseline is not None else "dormant")), detail))
        try:
            from tennis_settlement_diagnostic import diagnose, explain
            diagnostics = diagnose(con, end, local_now)
            diagnostic_note = explain(diagnostics) if diagnostics["pending"] else ""
        except Exception:  # additive details must never alter the established alerts
            diagnostic_note = ""
        if diagnostic_note:
            try:
                from tennis_settlement_diagnostic import pending_data_breakdown, breakdown_note, resolver_gap_note
                detail_counts = pending_data_breakdown(con, end, local_now)
                family_note = breakdown_note(detail_counts, diagnostics["pending"])
                diagnostic_note += family_note
                if family_note:
                    missing_scores = resolver_gap_note(detail_counts)
                    if missing_scores:
                        diagnostic_note += "。" + missing_scores
            except Exception:  # this optional breakdown may never erase the base note
                pass
    finally:
        con.close()
    return [{"domain": "tennis", "source": name, "status": status, "error": detail,
             "model_input": False, "max_age_h": None, "age_h": None, "fresh": status == "ok",
             "active": status != "dormant", "active_reason": "",
             "note": diagnostic_note if name == "網球 prop 結算率" else "", "measurement": True}
            for name, status, detail in checks]


def tennis_round_check(now: float, *, db: Path | None = None) -> dict:
    """Use the target of the most recent card. Do not infer knockout rounds from dates."""
    title = {"domain": "tennis", "source": "掛牌賽事輪次"}
    try:
        from field_health_sports import MISSING_TOKENS
        src = str(REPO / "tennis-wong-choi" / "src")
        if src not in sys.path:
            sys.path.insert(0, src)
        from tennis_wc.sources.fixture_versions import active_fixture_clause
        from tennis_wc.model.features.round_labels import normalise_round
        local = datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney"))
        today = local.date()
        conn = _ro(db)
        try:
            conn.row_factory = sqlite3.Row
            # The 21:00 pass can run for half an hour. Count tomorrow only once
            # the frozen run actually exists, not when the wall clock ticks.
            next_day = (today + timedelta(days=1)).isoformat()
            target = today.isoformat()
            if local.hour >= 21 and conn.execute("""SELECT 1 FROM featured_run_log
                    WHERE match_date=? AND run_label IN ('21:00','23:00')
                    AND julianday(ran_at) <= julianday(?) LIMIT 1""",
                    (next_day, local.isoformat())).fetchone():
                target = next_day
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(matches)")}
            if not {"fixture_status", "round", "match_date"} <= columns:
                raise ValueError("cannot verify fixture scope")
            active = active_fixture_clause(conn)
            rows = conn.execute(f"SELECT {active} AS listed, m.round FROM matches m WHERE match_date=?",
                                (target,)).fetchall()
        finally:
            conn.close()
        listed = [row for row in rows if row["listed"]]
        present = [str(row["round"]).strip() for row in listed
                   if str(row["round"] or "").strip() and
                   str(row["round"]).strip().upper() not in MISSING_TOKENS]
        complete = len(present)
        # Q1, for instance, can still be used by pricing. This measures the
        # round-performance feature only. Do not guess a bracket from a date.
        recognised = sum(normalise_round(value) != "UNKNOWN" for value in present)
        total, excluded = len(listed), len(rows) - len(listed)
        # A partial feed is useful but cannot clear a prior missing-field alert.
        status = "dormant" if not total else "warn" if complete < total else "ok"
        message = (f"{target} 掛牌 {total} 場，有輪次 {complete} 場，"
                   f"輪次表現可辨認 {recognised} 場，另有 {excluded} 場不在名單")
        return {**title, "status": status, "error": message,
                "runtime": {"code": "round_coverage", "target": target, "samples": total,
                            "filled": complete, "excluded": excluded,
                            "round_performance_recognised": recognised,
                            "present_but_unrecognised": complete - recognised}}
    except Exception as exc:  # noqa: BLE001 - diagnostic failures cannot suppress other checks
        return {**title, "status": "error", "read_failure": True,
                "error": f"未能核對網球賽程（{type(exc).__name__}）",
                "runtime": {"code": "round_unreadable"}}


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
            result.append({**source, "status": ("warn" if gaps else "ok" if n else "dormant"),
                           "error": message if n else "等臨場收價",
                           "runtime": {**record, "code": "hk_live", "matched": matched, "races": races}})
        except Exception as exc:
            result.append({**source, "status": "error", "error": f"未能核對收價（{type(exc).__name__}）",
                           "runtime": {"code": "hk_live_unreadable"}})
    return result


HK_FIELD_SOURCE = "港馬組合出賽名單"


def hk_exotic_field_checks(now: float, *, root: Path | None = None, runs: Path | None = None) -> list[dict]:
    """Look at today's and upcoming cards. No writes to forecasts or settlements."""
    tag = {"domain": "hkjc", "source": HK_FIELD_SOURCE}
    try:
        today = hk_today(now)
        end = today + timedelta(days=HK_CARD_LEAD_DAYS)
        base = root or _hk_root()
        meetings = {folder.name: (day, folder) for day, folder in hk_meeting_dirs(base)
                    if today <= day <= end and re.fullmatch(r"\d{4}-\d\d-\d\d_(ShaTin|HappyValley)", folder.name)}
        fixture = hk_fixture(now, runs)
        if fixture["state"] == "fixture" and today <= fixture["date"] <= end:
            if fixture["venue"] not in HK_VENUES:
                raise ValueError("unknown venue")
            folder = base / f'{fixture["date"]}_{fixture["venue"]}'
            meetings.setdefault(folder.name, (fixture["date"], folder))
        if not meetings:
            status = "dormant" if fixture["state"] != "unknown" else "warn"
            return [{**tag, "status": status, "error": "未有可核對場次",
                     "runtime": {"code": "no_fixture" if status == "dormant" else "read_error"}}]
        scripts = str(REPO / ".agents/skills/hkjc_racing/hkjc_daily_auto")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        from hkjc_exotic_shadow import checked_quote_vetoes, refresh_prices
        labels = {"withdrawal": "退出", "changed_field": "馬匹有變", "changed_card": "排位表有變",
                  "retimed": "改咗開跑時間", "unreadable_logic": "欠分析檔", "unreadable_card": "欠排位表"}
        records = []
        for name, (day, folder) in sorted(meetings.items()):
            source = {**tag, "source": f"{tag['source']} {name}"}
            path = folder / "HKJC_Exotic_Shadow.json"
            if not path.exists() and day > today:
                records.append({**source, "status": "dormant", "error": "等賽前預測",
                                "runtime": {"code": "waiting"}})
                continue
            try:
                if path.is_symlink() or folder.is_symlink():
                    raise ValueError("linked source")
                doc = json.loads(path.read_bytes())
                if doc["meeting"] != name or doc["schema_version"] != 1:
                    raise ValueError("meeting mismatch")
                refresh_prices(doc, [], datetime.fromtimestamp(now, timezone.utc), day.isoformat(), quote_races=set())
                forecasts = doc["prediction"]["races"]
                if not forecasts or any(not re.fullmatch(r"[1-9]\d?", n) for n in forecasts):
                    raise ValueError("invalid race list")
                vetoes = checked_quote_vetoes(folder, forecasts)
                affected = sorted(int(n) for n in vetoes)
                reasons = [f"第 {n} 場" + labels.get(vetoes[str(n)], "未核實") for n in affected]
                message = "、".join(reasons) + "，暫停引用舊組合" if reasons else f"{len(forecasts)} 場已核對"
                records.append({**source, "status": "warn" if reasons else "ok", "error": message,
                                "runtime": {"code": "hk_field", "samples": len(forecasts), "races": affected}})
            except (OSError, TypeError, KeyError, ValueError, AttributeError, OverflowError):
                records.append({**source, "status": "error", "error": "未能核對賽前組合封印",
                                "runtime": {"code": "hk_field_error"}})
        return records
    except Exception as exc:
        return [{**tag, "status": "error", "error": f"未能核對港馬名單（{type(exc).__name__}）",
                 "runtime": {"code": "hk_field_error"}}]


def au_result_check(now: float, *, root: Path | None = None, runs: Path | None = None) -> dict:
    """Audit yesterday's finish sheets and paper combinations. Never settle or rewrite a file."""
    from collections import Counter, defaultdict
    zone = ZoneInfo("Australia/Sydney")
    yesterday = datetime.fromtimestamp(now, zone).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(seconds=1)
    day = yesterday.date().isoformat()
    source = {"domain": "au", "source": "賽果逐場核對同組合結算"}
    try:
        base = REPO / ".agents/skills/au_racing"
        for module in (base / "au_daily_auto", base / "au_wong_choi_auto/scripts"):
            if str(module) not in sys.path:
                sys.path.insert(0, str(module))
        import au_exotic_settlement as settle
        from au_sectional_audit import venue_key, is_excluded
        from au_postrun_health import confirmed_abandoned
        expected = au_expected(yesterday.timestamp(), runs)
        root = root or _au_root()
        venues = {venue_key(v) for d, v in expected["meetings"] if d == day}
        by_venue = defaultdict(list)
        for folder in (root, root / "Archive"):
            for p in folder.glob(f"{day} * Race 1-*"):
                match = re.fullmatch(r"\d{4}-\d\d-\d\d (.+) Race 1-([1-9]\d*)", p.name)
                if match and p.is_dir():
                    by_venue[venue_key(match[1])].append((p, int(match[2])))
        stats = Counter(missing_meetings=len(venues - set(by_venue)))
        for paths in by_venue.values():
            if len(paths) != 1 or paths[0][0].is_symlink():
                stats["ambiguous"] += 1
                continue
            meeting, count = paths[0]
            if is_excluded("au", meeting.name):
                stats["excluded"] += 1
                continue
            if count > 99:
                stats["ambiguous"] += 1
                continue
            cancelled = confirmed_abandoned(meeting, datetime.fromtimestamp(now, zone))
            stats["cancelled"] += len(cancelled)
            stats["samples"] += count - len(cancelled)
            sheet = meeting / "Race_Results_Reflector.md"
            source_path = meeting / "AU_Exotic_Shadow.json"
            saved = meeting / "AU_Exotic_Shadow_Settlement.json"
            if (not sheet.is_file() or any(p.is_symlink() or (p.is_file() and p.stat().st_size > 16 * 1024 * 1024)
                                            for p in (sheet, source_path, saved))):
                stats["unreadable"] += 1
                continue
            try:
                text = sheet.read_text(encoding="utf-8")
                sections = re.split(r"^## Race (\d+)\s*$", text, flags=re.M)
                races = sections[1::2]
                finishes = settle.results(sheet)
                stats["irregular"] += len(re.findall(r"^(?:-\d+(?:st|nd|rd|th):|0th:|未列名次（來源代碼 )", text, re.M))
                if (len(set(races)) != len(races)
                        or set(races) != {str(i) for i in range(1, count + 1) if i not in cancelled}):
                    stats["wrong_sections"] += 1
                for race, body in zip(races, sections[2::2]):
                    positions = list(finishes.get(race, {}).values())
                    if (len(positions) == len(settle.RE_FINISH.findall(body))
                            and all(positions.count(i) == 1 for i in (1, 2, 3))):
                        stats["podiums"] += 1
                        if sorted(positions) != list(range(1, len(positions) + 1)):
                            stats["finish_gaps"] += 1
                if not source_path.is_file():
                    stats["no_shadow"] += 1
                    continue
                replay = settle.preview_meeting(meeting)
                if not saved.is_file() or json.loads(saved.read_text(encoding="utf-8")) != replay:
                    stats["stale"] += 1
                pending = [r for r in replay["rows"] if r["result"] == "pending"]
                stats["pending_races"] += len({r["race"] for r in pending})
                stats["pending"] += len(pending)
                stats["pending_priced"] += sum(bool(r["priced"]) for r in pending)
            except (OSError, TypeError, KeyError, AttributeError, ValueError, OverflowError):
                stats["unreadable"] += 1
        problems = sum(stats[k] for k in ("ambiguous", "unreadable", "wrong_sections", "missing_meetings"))
        warning = any(stats[k] for k in ("irregular", "pending", "no_shadow", "finish_gaps", "stale"))
        if problems or stats["podiums"] != stats["samples"]:
            state = "error"
        elif warning or not expected["known"]:
            state = "warn"
        else:
            state = "ok" if stats["samples"] else "dormant"
        detail = [f"{day} 頭三名齊 {stats['podiums']}/{stats['samples']} 場"]
        for key, title in (("cancelled", "已核實取消場數"), ("missing_meetings", "缺馬場"), ("ambiguous", "場次重複或路徑異常"),
                           ("wrong_sections", "場號有缺漏或重複"), ("unreadable", "未能核對"),
                           ("irregular", "未列名次"), ("finish_gaps", "名次有缺口"),
                           ("no_shadow", "未有組合記錄"), ("stale", "未有結算或同重算不符")):
            if stats[key]:
                detail.append(f"{title} {stats[key]}")
        if stats["pending"]:
            detail.append(f"{stats['pending_races']} 場共 {stats['pending']} 組待查（有價 {stats['pending_priced']}）")
        if not expected["known"]:
            detail.append("未能確認完整馬場名單")
        return {**source, "status": state, "error": "，".join(detail),
                "runtime": {"code": "au_results", "date": day, "known": bool(expected["known"]), **stats}}
    except Exception as exc:
        return {**source, "status": "error", "error": f"{day} 賽果核對未完成（{type(exc).__name__}）",
                "runtime": {"code": "read_error"}}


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
        if identity:
            summary.append(f"{identity} 匹身份對唔上")
        if changed:
            summary.append(f"{changed} 匹冇分段數據但分數有變")
        if report.get("unverified_cancellation"):
            summary.append("取消場次未能核實，保留原場數")
        if missing or sealed + legacy != total or identity or changed or splits.get("placeholder_impact"):
            state = "error"
        elif (legacy or not expected["known"] or pages or stats.get("no_prerace_page")
              or splits.get("unavailable") or splits.get("cell_invalid") or exposure or source_problems
              or report.get("unverified_cancellation")):
            state = "warn"
        else:
            state = "ok" if total else "dormant"
        return {**source, "status": state, "error": "，".join(summary),
                "runtime": {"code": "sectional", "samples": total, "sealed": sealed, "pages": pages, "legacy": legacy,
                            "horses": horses, "covered": ok, "no_history": history,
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
        from tennis_source_health import audit_previous_daily
        out["tennis_history"] = audit_previous_daily(control_root(), elapsed)
    except Exception:
        out["tennis_history"] = {"code": "check_unavailable"}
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
    live = now is None and day is None
    if isinstance(now, datetime):
        if now.tzinfo is None:
            raise ValueError("timezone required")
        now = now.timestamp()
    now = time.time() if now is None else float(now)
    day = day or datetime.fromtimestamp(now, ZoneInfo("Australia/Sydney")).date().isoformat()
    src = check_sources(build_sources(now), None if live else now)
    try:
        src.extend(tennis_output_checks(day, now=now))
    except Exception as exc:  # noqa: BLE001
        src.append({"domain": "tennis", "source": "網球有效行及結算率檢查", "status": "error",
                    "error": f"{type(exc).__name__}: {exc}", "model_input": False, "read_failure": True,
                    "max_age_h": None, "age_h": None, "fresh": False, "active": None,
                    "active_reason": "", "note": ""})
    try:
        from runtime_health import check_slots
        runtime = check_slots(control_root(), now)
    except Exception as exc:  # The audit itself must never disappear as an apparent success.
        runtime = [{"domain": "system", "source": "排程巡查", "status": "error",
                    "error": type(exc).__name__, "runtime": {"code": "read_error"}}]
    runtime.append(au_sectional_check(now))
    au_result = au_result_check(now)
    runtime.append(au_result)
    try:
        from au_postrun_health import check as check_au_outputs
        runtime.extend(check_au_outputs(_au_root(), control_root(), now, au_result))
    except Exception as exc:
        runtime.append({"domain": "au", "source": "賽後成品巡查", "status": "error",
                        "error": type(exc).__name__, "runtime": {"code": "read_error"}})
    runtime.append(tennis_round_check(now))
    runtime.extend(hk_exotic_field_checks(now))
    runtime.extend(hk_live_price_checks(now))
    fa = field_alerts(day)
    cg = coverage_gaps(day)
    job_levels: dict = {}
    rep = {"version": VERSION, "date": day, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "sources": src, "field_alerts": fa, "coverage_gaps": cg, "stale_jobs": schedule_freshness(job_levels),
           "job_levels": job_levels, "runtime_checks": runtime, "hk_date": hk_today(now).isoformat(),
           "source_observations": daily_observations(day, now)}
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
    nfa = sum(len(v) for v in fa.values() if isinstance(v, list))
    runtime_alerts = sum(r["status"] in {"error", "warn"} for r in runtime)
    rep["summary"] = {"runtime_alerts": runtime_alerts, "dead_sources": len(dead), "error_sources": len(errors), "check_errors": check_errors,
                      "dormant_domains": sorted({s["domain"] for s in src if s["status"] == "dormant"}),
                      "field_alerts": nfa, "stale_jobs": len(rep["stale_jobs"]),
                      "ok": not runtime_alerts and not dead and not errors and not check_errors and nfa == 0 and not rep["stale_jobs"]}
    return rep


# ---------------------------------------------------------------- 輸出

def render(rep: dict) -> str:
    L = [f"📊 每日數據健康（{rep['date']}）"]
    s = rep["summary"]
    L.append(f"死來源 {s['dead_sources']}｜讀唔到／未能確認 {s.get('error_sources', 0)}｜欄位警報 {s['field_alerts']}｜過期排程 {s['stale_jobs']}"
             + (f"｜休季／冇賽事：{'、'.join(s['dormant_domains'])}" if s["dormant_domains"] else ""))
    for r in rep.get("runtime_checks", []):
        if r["status"] in ("error", "warn"):
            icon = "❌" if r["status"] == "error" else "⚠️"
            L.append(f"  {icon} [{r['domain']}] {r['source']}　{r['error']}")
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
    for d, al in rep["field_alerts"].items():
        if isinstance(al, list):
            for a in al:
                L.append(f"  ❌ [{d}] 欄位 {a['field']}：{a.get('kind')} {a.get('detail', '')}")
    for j in rep["stale_jobs"]:
        icon = "⚠️" if j.get('level') == "warn" else "❌"
        L.append(f"  {icon} 排程 {j.get('label')}　{j.get('message')}")
    for d, g in rep["coverage_gaps"].items():
        if isinstance(g, dict) and g.get("gaps"):
            L.append(f"  📝 [{d}] 填唔滿嘅輸入欄 {len(g['gaps'])} 個（{g['date']}，<{g.get('threshold', 0):.0%}），最低：" +
                     "、".join(f"{'.'.join(x['field'].split('.')[-2:])} {x['fill_rate']:.0%}" for x in g["gaps"][:3]))
    return "\n".join(L)


def _inspection_levels(rep: dict) -> dict[str, str]:
    """Only a completed observation clears its own inspection failure."""
    levels = {}
    for field, label in (("field_alerts", "欄位紀錄"), ("coverage_gaps", "覆蓋率")):
        data = rep.get(field)
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("error"), str):
            levels[f"check:{label}讀取"] = "bad"
            continue  # No per-sport observation on a failed import.
        if data:
            levels[f"check:{label}讀取"] = "ok"
        for domain in ("nba", "tennis"):
            item = data.get(domain)
            key = f"check:{domain.upper()} {label}"
            if field == "field_alerts" and isinstance(item, list):
                if any(a.get("kind") == "error" for a in item):
                    levels[key] = "bad"
                elif not any(a.get("kind") == "empty" for a in item):
                    levels[key] = "ok"
            elif field == "coverage_gaps" and isinstance(item, dict):
                if "error" in item:
                    levels[key] = "bad"
                elif item.get("date") and isinstance(item.get("gaps"), list):
                    levels[key] = "ok"
    errors = rep.get("summary", {}).get("check_errors")
    if errors and "bad" not in levels.values():
        levels["check:健康檢查"] = "bad"
    elif errors == []:
        levels["check:健康檢查"] = "ok"
    return levels


def _alarm_state(rep: dict) -> dict[str, str]:
    """key → bad|ok|gone（Telegram 去重用）。欄位警報唔喺度：field_health_sports 自己推，呢度只報告。
    ok = 確實觀察到健康（來源新鮮、排程 job level ok）；dead→dormant／error 唔係恢復，所以唔記。
    gone = job 刻意暫停／未安裝：靜靜清走舊警報，唔當恢復。"""
    m = _inspection_levels(rep)
    for r in rep["sources"]:
        k = f"src:{r['domain']}:{r['source']}"
        if r["status"] in ("dead", "error", "warn"):
            m[k] = "bad"
        elif r["status"] == "ok":
            m[k] = "ok"
    for r in rep.get("runtime_checks", []):
        k = f"runtime:{r['domain']}:{r['source']}"
        if r["status"] in ("warn", "error"):
            m[k] = "bad"
        elif r["status"] == "ok":
            m[k] = "ok"
    for label, level in (rep.get("job_levels") or {}).items():
        k = f"job:{label}"
        if level == "ok":
            m[k] = "ok"
        elif level == "removed":
            m[k] = "gone"
    for j in rep["stale_jobs"]:
        m[f"job:{j.get('label')}"] = "bad"
    return m


def _delivered(res) -> bool:
    return (isinstance(res, dict) and bool(res.get("ok")) and res.get("status") == "sent"
            and int(res.get("sent_parts") or 0) > 0)


def _night_signals(rep: dict) -> dict:
    """Track categories, not counts. One persistent data gap must not hide a new one."""
    current = {}
    for row in rep.get("runtime_checks", []):
        rt = row.get("runtime") or {}
        if (row.get("domain") != "tennis" or rt.get("code") not in {"night_source", "night_missing"}
                or row.get("status") not in ("warn", "error")):
            continue
        key = f"runtime:tennis:{row['source']}"
        fields = ("source_issues", "held", "conflicts", "serve_age_days", "missing_families",
                  "skipped_error", "missing_predictions")
        current[key] = sorted(k for k in fields if rt.get(k))
    return current


def _retire_old_hk_cards(rep: dict, opened: dict, cur: dict) -> None:
    """Once Hong Kong rolls over, an old card has left the audit window, not recovered."""
    try:
        today = Date.fromisoformat(rep["hk_date"])
    except (KeyError, TypeError, ValueError):
        return
    prefix = f"runtime:hkjc:{HK_FIELD_SOURCE}"
    for key in opened:
        if key in cur:
            continue
        if key == prefix and any(k.startswith(prefix + " ") for k in cur):
            cur[key] = "gone"
            continue
        match = re.fullmatch(re.escape(prefix) + r" (\d{4}-\d\d-\d\d)_(ShaTin|HappyValley)", key)
        if match and match[1] < today.isoformat():
            cur[key] = "gone"


def _write_state(state_p: Path, state: dict) -> None:
    tmp = state_p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, state_p)


def _atomic_report(path: Path, payload: str) -> None:
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.data-health-')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _telegram_detail(raw: object) -> str:
    """Full diagnostics stay on disk. Keep counts, dates and normal operational notices."""
    text = str(raw or "")
    if not text:
        return text
    # A provider or subprocess can include its input, a local file or a URL in an exception.
    # Discard that whole detail, rather than attempting to edit individual secrets.
    if re.search(r"[\r\n\x00]|://|(?:^|[\s('\"=])/[^/\s]|~/|\\|"
                 r"(?:Error|Exception|Warning|Interrupt|Timeout)\s*[:：]|"
                 r"\b(?:authorization|bearer|password|passwd|cookie|token|secret|api[_-]?key)\b"
                 r"|[a-z0-9_-]{30,}|\d{8,}:[A-Za-z0-9_-]{12,}", text, re.I):
        return "未能完成核對，詳情見本機每日報告"
    return text


def _telegram_changes(changed: dict) -> dict:
    """Never send an exception body; callers may still inspect the unmodified local report."""
    def row(r):
        title = "未能完成核對，詳情見本機每日報告"
        error = title if r.get("read_failure") else _telegram_detail(r.get("error"))
        return dict(r, error=error, note=_telegram_detail(r.get("note")),
                    domain=_telegram_detail(r.get("domain")), source=_telegram_detail(r.get("source")))

    jobs = [dict(j, label=_telegram_detail(j.get("label")),
                 message=("未能讀取排程，詳情見本機每日報告" if j.get("read_failure")
                          else _telegram_detail(j.get("message")))) for j in changed["stale_jobs"]]
    summary = dict(changed["summary"], dormant_domains=[
        _telegram_detail(d) for d in changed["summary"].get("dormant_domains", [])])
    return dict(changed, summary=summary, sources=[row(r) for r in changed["sources"]],
                runtime_checks=[row(r) for r in changed.get("runtime_checks", [])], stale_jobs=jobs)


def write_and_notify(rep: dict, telegram: bool, *, refresh: bool = False) -> dict:
    out_dir = control_root() / "data_health"
    out_dir.mkdir(parents=True, exist_ok=True)
    rep = dict(rep, scheduled_check=bool(refresh and telegram))
    payload = json.dumps(rep, ensure_ascii=False, indent=1)
    _atomic_report(out_dir / f"{rep['date']}.json", payload)
    _atomic_report(out_dir / "latest.json", payload)
    sent = 0
    if telegram:
        state_p = out_dir / "alert_state.json"
        with open(out_dir / ".lock", "w") as lk:
            fcntl.flock(lk, fcntl.LOCK_EX)
            try:
                state = json.loads(state_p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                state = {}
            cur = _alarm_state(rep)
            opened = state.get("open", {})
            _retire_old_hk_cards(rep, opened, cur)
            new = [k for k, v in cur.items() if v == "bad" and k not in opened]
            # A slow run can become a timeout before it ever turns green.
            severe = {f"runtime:{r['domain']}:{r['source']}" for r in rep.get("runtime_checks", [])
                      if r.get("status") == "error"}
            escalated = [k for k in severe if k in opened and k not in state.get("severe", [])]
            # Only escalate a previously delivered job warning. A skipped observation
            # does not mean recovery, nor is a legacy alert evidence of a warning.
            previous_warn = set(state.get("job_warnings", []))
            observed_jobs = {f"job:{j['label']}": j.get("level") for j in rep["stale_jobs"] if j.get("label")}
            next_warn = previous_warn.copy()
            for key, level in observed_jobs.items():
                if level == "warn":
                    next_warn.add(key)
                elif level == "bad":
                    next_warn.discard(key)
                    if key in opened and key in previous_warn:
                        escalated.append(key)
            new.extend(sorted(escalated))
            previous_signals = state.get("night_signals", {})
            observed = _night_signals(rep)
            for key, signals in observed.items():
                if key in opened and key not in new and set(signals) - set(previous_signals.get(key, [])):
                    new.append(key)
            next_signals = {**previous_signals, **observed}
            healed = [k for k in opened if cur.get(k) == "ok"]       # 只有確實觀察到健康先算恢復（dead→dormant／error 唔算）
            gone = [k for k in opened if cur.get(k) == "gone"]       # 刻意暫停嘅 job：靜靜清走
            # Re-arm escalation on a measured downgrade, never on an unknown/skipped run.
            warning = {f"runtime:{r['domain']}:{r['source']}" for r in rep.get("runtime_checks", [])
                       if r.get("status") == "warn"}
            prior_severe = set(state.get("severe", []))
            downgraded = prior_severe.intersection(warning)
            if (gone or downgraded or previous_signals != next_signals
                    or previous_warn != next_warn) and not (new or healed):
                state["job_warnings"] = sorted((next_warn & set(opened)) - set(gone))
                state["night_signals"] = {k: v for k, v in next_signals.items() if k not in gone}
                state["severe"] = sorted(prior_severe - downgraded - set(gone))
                state["open"] = {k: v for k, v in opened.items() if k not in gone}
                _write_state(state_p, state)
            if new or healed:
                import racing_telegram as T
                # Full detail stays in the daily report. Telegram only needs the changes.
                changed = dict(rep, sources=[r for r in rep["sources"] if f"src:{r['domain']}:{r['source']}" in new],
                               runtime_checks=[r for r in rep.get("runtime_checks", [])
                                               if f"runtime:{r['domain']}:{r['source']}" in new],
                               stale_jobs=[j for j in rep["stale_jobs"] if f"job:{j.get('label')}" in new],
                               field_alerts={}, coverage_gaps={})
                # Raw inspector exceptions belong in the local report only.
                changed["summary"] = dict(rep["summary"], check_errors=[
                    k.partition(":")[2] + "未能完成，詳情見本機每日報告" for k in new if k.startswith("check:")])
                msg = render(_telegram_changes(changed))
                if healed:
                    names = [k.split(":", 1 if k.startswith("job:") else 2)[-1] for k in healed]
                    msg += "\n✅ 已恢復：" + "、".join(map(_telegram_detail, names))
                res = T.send_message(msg, audience="primary")
                if _delivered(res):                                   # disabled／dry_run／失敗 → 唔更新 state，下次再試
                    sent = 1
                    keep = {k: v for k, v in opened.items() if cur.get(k) not in ("ok", "gone")}
                    keep.update({k: rep["date"] for k in new})
                    state["open"] = keep
                    state["job_warnings"] = sorted(next_warn & set(keep))
                    state["night_signals"] = {k: v for k, v in next_signals.items() if k in keep}
                    state["severe"] = sorted(severe | ((prior_severe - downgraded) & set(keep)))
                    _write_state(state_p, state)
    if refresh and telegram and rep["date"] == datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat():
        try:
            import research_update_worker
            research_update_worker.launch(control_root(), mode="health")
        except Exception as exc:  # noqa: BLE001 - health output must still complete
            print(f"daily health update launch failed: {type(exc).__name__}", file=sys.stderr)
    return {"written": str(out_dir / f"{rep['date']}.json"), "telegram_sent": sent}


def main(argv=None) -> int:
    """退出碼：0 = 全部正常；1 = 搵到問題（設計如此）；2 = 檢查本身崩潰（唔准當成「搵到問題」）。"""
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.date and Date.fromisoformat(a.date).isoformat() != a.date:
            raise ValueError("invalid date")
        rep = build(a.date)
        if a.write and a.date and a.date != datetime.now(ZoneInfo("Australia/Sydney")).date().isoformat():
            # A replay mixes historic fields with present-day checks. Never
            # replace a real daily report or touch the current notification state.
            out = control_root() / "data_health" / "replays"
            out.mkdir(parents=True, exist_ok=True)
            path = out / f"{a.date}.json"
            rep["replay"] = True
            _atomic_report(path, json.dumps(rep, ensure_ascii=False, indent=1))
            rep["output"] = {"written": str(path), "telegram_sent": 0}
        elif a.write:
            rep["output"] = write_and_notify(rep, a.telegram, refresh=bool(a.telegram and not a.date))
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print(f"data_health_daily 崩潰：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else render(rep))
    return 0 if rep["summary"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
