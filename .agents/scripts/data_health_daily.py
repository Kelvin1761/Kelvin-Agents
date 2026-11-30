#!/usr/bin/env python3
"""每日數據健康總檢（Kelvin 2026-11-30：「確保唔再有死數據」）。四個 Wong Choi 一個地方睇晒。

點解要多一個：2026-11-06 網球重建靜靜剷咗 WTA 官方發球數據抓取，之後 25 日 WTA 冇發球數據，冇任何警號 ——
`field_health_sports` 只睇「欄位由有變冇」同歷史表最新賽日，而 `wta_match_stats` 唔喺佢範圍；「從來冇填過」嘅欄亦唔會當死。

呢個腳本**唔重寫任何門檻**（AGENTS.md「一樣嘢只准有一個標準」），只做三件事：
  1. 來源層新鮮度（新）：`build_sources()` 登記表 —— 每個來源最後一次成功抓取／寫出。「今日應否有數據」由**獨立訊號**決定，
     唔信來源自己嘅脈搏：tennis／nba／au = 排程 run manifest（最近 36 鐘有 succeeded／partial = 活躍；只有 dormant = 休季；
     冇 run 或者全部失敗 = 未能確認 → error，算問題）；hkjc = 賽程（`live_priors.hk_today()` 香港日期、下一／上一賽日資料夾）。
     活躍而來源過期 = ❌ dead；休季 = 💤；讀唔到（SQLite 撞鎖、路徑讀唔到）= ❌ error，永遠唔會變休季。
     AU／HKJC 逐個產物按預期場次查（唔係「全部場次最新 mtime」）；TennisMyLife 查匯入結果（模型用嘅表），唔淨係 HTTP 200。
     SQLite 一律 mode=ro＋3 秒 timeout＋rowid 範圍有界查詢。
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
import glob
import json
import os
import re
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path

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
SQL_ID_WINDOW = 100_000            # 大表只睇最新 N 個 rowid（有界；唔用冇索引嘅全表 MAX）
HK_CARD_LEAD_DAYS = 2              # 賽前幾日內要有排位表
HK_GAP_SUSPECT = (6, 14)           # 上一賽日之後呢個日數範圍仲未有下一個排位 = 可疑；超過 = 休季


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


def newest_mtime(patterns: list[str]) -> float | None:
    best = None
    for pat in patterns:
        for p in glob.glob(pat):
            try:
                m = os.path.getmtime(p)
            except OSError:
                continue
            best = m if best is None or m > best else best
    return best


def _ro(db: Path | None) -> sqlite3.Connection:
    """唯讀、短 timeout：撞鎖就拋錯（→ status error），唔會當休季。"""
    return sqlite3.connect(f"file:{db or _tennis_db()}?mode=ro", uri=True, timeout=3)


def _id_floor(con: sqlite3.Connection, table: str) -> int:
    mx = con.execute(f"SELECT MAX(id) FROM {table}").fetchone()[0]          # noqa: S608 —— 常數表名；MAX(id) = rowid，O(1)
    return max(0, (mx or 0) - SQL_ID_WINDOW)


def tennis_provider_last(provider: str, endpoint_like: str | None = None, db: Path | None = None) -> float | None:
    """raw_api_responses 冇索引：只掃最新 SQL_ID_WINDOW 個 rowid（`id > ?` 係 rowid range，唔會全表掃）。"""
    con = _ro(db)
    try:
        floor = _id_floor(con, "raw_api_responses")
        q = ("SELECT fetched_at FROM raw_api_responses NOT INDEXED WHERE id > ? AND provider_name=? "
             "AND (status_code IS NULL OR status_code < 400)")
        args: list = [floor, provider]
        if endpoint_like:
            q += " AND endpoint LIKE ?"
            args.append(endpoint_like)
        row = con.execute(q + " ORDER BY id DESC LIMIT 1", args).fetchone()
    finally:
        con.close()
    return _iso_ts(row[0]) if row else None


def tennis_import_last(source_provider: str, db: Path | None = None) -> float | None:
    """匯入結果（模型用嘅 player_match_history）最後一行 created_at —— HTTP 200 唔等於匯入成功。有界 rowid 範圍。"""
    con = _ro(db)
    try:
        floor = _id_floor(con, "player_match_history")
        row = con.execute("SELECT created_at FROM player_match_history NOT INDEXED WHERE id > ? AND source_provider=? "
                          "ORDER BY id DESC LIMIT 1", (floor, source_provider)).fetchone()
    finally:
        con.close()
    return _iso_ts(row[0]) if row else None


def tennis_latest_row(table: str, column: str, db: Path | None = None) -> float | None:
    """最新一行（rowid 倒序 LIMIT 1，O(1)）嘅時間欄。"""
    con = _ro(db)
    try:
        row = con.execute(f"SELECT {column} FROM {table} ORDER BY id DESC LIMIT 1").fetchone()   # noqa: S608 —— 常數名
    finally:
        con.close()
    return _iso_ts(row[0]) if row else None


# ---------------------------------------------------------------- domain 今日應否活躍（獨立訊號，唔靠來源自己嘅脈搏）

def manifest_activity(domain: str, now: float, runs: Path | None = None) -> tuple[bool | None, str]:
    """排程 run manifest：最近 36 鐘有 succeeded／partial = 活躍；只有 dormant = 休季；冇 run／全部失敗 = 未能確認（None）。"""
    runs = runs or (control_root() / "runs")
    base = runs / domain
    seen: list[str] = []
    for off in (-1, 0, 1):
        d = (datetime.fromtimestamp(now) + timedelta(days=off)).date().isoformat()
        for p in glob.glob(str(base / d / "*" / "*" / "attempt-*.json")):
            try:
                m = json.loads(Path(p).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            ts = _iso_ts(m.get("completed_at") or m.get("started_at")) or os.path.getmtime(p)
            if not (now - RUN_WINDOW_H * H <= ts <= now + H):
                continue
            seen.append(str(m.get("state") or "").lower())
    if not seen:
        return None, f"最近 {RUN_WINDOW_H} 鐘冇 {domain} run manifest"
    if any(s in ACTIVE_STATES for s in seen):
        return True, "有 run succeeded／partial"
    if all(s == "dormant" for s in seen):
        return False, "排程報休眠（dormant）"
    return None, f"{domain} 最近 run 全部失敗／未完成（{'、'.join(sorted(set(seen)))}），未能確認今日應否有數據"


_DATE_PREFIX = re.compile(r"^(\d{4}-\d{2}-\d{2})")


def au_meetings(root: Path, day: Date) -> list[Path]:
    """AU 預期場次：日期 = 悉尼 `day` 嘅場次資料夾（主目錄或已歸檔）。"""
    out = []
    for base in (root, root / "Archive"):
        try:
            for p in base.iterdir():
                m = _DATE_PREFIX.match(p.name)
                if p.is_dir() and m and m.group(1) == day.isoformat():
                    out.append(p)
        except OSError:
            continue
    return sorted(out)


def hk_meeting_dirs(root: Path) -> list[tuple[Date, Path]]:
    out = []
    for p in root.iterdir():                      # 讀唔到 = 拋錯 → error
        m = re.match(r"^(\d{4}-\d{2}-\d{2})_(ShaTin|HappyValley)", p.name)
        if p.is_dir() and m:
            out.append((Date.fromisoformat(m.group(1)), p))
    return sorted(out)


def hk_context(root: Path, now: float | None = None) -> dict:
    """prev／next 賽日 + 排位表應否已出。`expect_card` = 下一個賽日排位表應該已經有。"""
    today = hk_today(now)
    ms = hk_meeting_dirs(root)
    nxt = next(((d, p) for d, p in ms if d >= today), None)
    prev = next(((d, p) for d, p in reversed(ms) if d < today), None)
    gap = (today - prev[0]).days if prev else None
    ctx = {"today": today, "next": nxt, "prev": prev, "gap": gap}
    if nxt is not None:
        ctx["expect_card"] = (nxt[0] - today).days <= HK_CARD_LEAD_DAYS
    else:
        ctx["expect_card"] = bool(gap is not None and HK_GAP_SUSPECT[0] <= gap <= HK_GAP_SUSPECT[1])
    return ctx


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
    active: object = None         # callable() -> (bool|None, reason)：覆蓋 domain 活躍判斷（例如按賽程）


def _g(*pats):
    return lambda: newest_mtime(list(pats))


def _min_over(paths_fn, pats: list[str]):
    """每個預期場次都要有（取最舊嗰個）；冇場次 = None。"""
    def f():
        ps = paths_fn()
        if not ps:
            return None
        ts = [newest_mtime([str(p / pat) for pat in pats]) for p in ps]
        return None if any(t is None for t in ts) else min(ts)
    return f


def _newest_over(paths_fn, pats: list[str]):
    def f():
        ps = paths_fn()
        return newest_mtime([str(p / pat) for p in ps for pat in pats]) if ps else None
    return f


def build_sources(now: float | None = None) -> list[Source]:
    au, hk = _au_root(), _hk_root()
    nba = DATA / "Wong Choi NBA Analysis"
    T = tennis_provider_last
    au_today = lambda: au_meetings(au, datetime.fromtimestamp(now or time.time()).date())    # noqa: E731
    hk_ctx = lambda: hk_context(hk, now)                                                     # noqa: E731

    def hk_card_reader(pat: str):
        def f():
            c = hk_ctx()
            return newest_mtime([str(c["next"][1] / pat)]) if c["next"] else None
        return f

    def hk_card_active(needs_day_before_only: bool = False):
        def f():
            c = hk_ctx()
            if not c["expect_card"]:
                return False, "下一個賽日未到出排位時間"
            if needs_day_before_only and c["next"] and (c["next"][0] - c["today"]).days > 1:
                return False, "晨操未到出（賽前 1 日內先有）"
            return True, f"下一賽日 {c['next'][0] if c['next'] else '未有'}／上一賽日 {c['prev'][0] if c['prev'] else '—'}"
        return f

    def hk_sections_since():
        c = hk_ctx()
        prev = c["prev"]
        if prev is None or c["gap"] is None or c["gap"] > HK_GAP_SUSPECT[1] or c["gap"] < 2:
            return None          # 冇賽日要更新（或剛賽完仲有緩衝）
        return _hk_midnight_ts(prev[0] + timedelta(days=1))   # 上一賽日之後（HKT）一定要重建過

    def hk_sections_active():
        c = hk_ctx()
        if c["prev"] is None or c["gap"] is None or not (2 <= c["gap"] <= HK_GAP_SUSPECT[1]):
            return False, "上一賽日之後未到重建時間，或休季"
        return True, f"上一賽日 {c['prev'][0]}"

    return [
        # ── 網球（raw_api_responses：每個 provider 最後一次成功抓取；WTA 官方數據 2026-11-06 起刻意唔用 —— EXP-20261026-04 REJECT／EXP-20261127-70，唔登記）
        Source("tennis", "Sportsbet 賽前盤口", 30, lambda: T("sportsbet", "/event-odds%")),
        Source("tennis", "TennisMyLife 抓取（HTTP）", 30, lambda: T("tennismylife_history")),
        Source("tennis", "TennisMyLife 匯入（player_match_history）", 72, lambda: tennis_import_last("tennismylife_history"),
               note="HTTP 抓到唔等於匯入成功；睇模型用嘅表有冇新行"),
        Source("tennis", "TennisExplorer 賽果", 30, lambda: T("tennisexplorer")),
        Source("tennis", "排名（composite）", 8 * 24, lambda: T("composite", "/rankings%")),
        Source("tennis", "Betfair 網球價（紙上 forward）", 1, lambda: tennis_latest_row("betfair_price_snapshots", "fetched_at"),
               model_input=False),
        # ── NBA（檔案 mtime；季內每日都有）
        Source("nba", "Sportsbet NBA 盤口", 30, _g(str(nba / "*/Sportsbet_Odds_*.json"))),
        Source("nba", "ESPN 比賽數據包", 30, _g(str(nba / "*/nba_game_data_*.json"))),
        Source("nba", "ESPN 快照", 30, _g(str(DATA / "NBA_ESPN_Snapshots" / "*"))),
        Source("nba", "引擎 sidecar（market_legs）", 30, _g(str(nba / "*/*.market_legs.json")), model_input=False),
        # ── AU：按「今日（悉尼）預期場次」逐個產物查，唔係全部場次最新 mtime
        Source("au", "Racecard（每個今日場次都要有）", 36, _min_over(au_today, ["*Racecard.md"])),
        Source("au", "Formguide（每個今日場次都要有）", 36, _min_over(au_today, ["*Formguide.md"])),
        Source("au", "Sportsbet 賠率快照", 30, _newest_over(au_today, ["odds_history.json", "Odds.json"])),
        Source("au", "Betfair 賠率", 30, _newest_over(au_today, ["betfair_odds_history.json"])),
        Source("au", "賽果語料（CSV）", 48, _g(str(au / "AU_Historical_Raw_Race_Results.csv"))),
        Source("au", "Sportsbet 全場時間事件", 72, _g(str(au / "AU_SB_FullTime_Events.json.gz"))),
        Source("au", "WinningTime 速度基準", 8 * 24, _g(str(au / "AU_Speed_Reference.json"))),
        # ── HKJC：按「下一個／上一個賽日」睇（一星期兩個賽日，固定鐘數必誤報或漏報）
        Source("hkjc", "HKJC 排位表（下一賽日）", None, hk_card_reader("*排位表.md"),
               since=lambda: 0, active=hk_card_active()),
        Source("hkjc", "HKJC 賽績（下一賽日）", None, hk_card_reader("*賽績.md"),
               since=lambda: 0, active=hk_card_active()),
        Source("hkjc", "HKJC 晨操（下一賽日；賽前 1 日內）", None, hk_card_reader("*晨操.json"),
               since=lambda: 0, active=hk_card_active(True)),
        Source("hkjc", "HKJC 逐駒分段（pit_sections.json；賽後重建）", None, _g(str(hk / "HKJC_Sections" / "pit_sections.json")),
               since=hk_sections_since, active=hk_sections_active),
    ]


# ---------------------------------------------------------------- 判斷

def domain_activity(now: float) -> dict:
    out = {}
    for d in ("tennis", "nba", "au"):
        try:
            out[d] = manifest_activity(d, now)
        except Exception as exc:  # noqa: BLE001
            out[d] = (None, f"{type(exc).__name__}: {exc}")
    out["hkjc"] = (True, "按賽程逐項判斷")
    return out


def check_sources(sources: list[Source], now: float | None = None, activity: dict | None = None) -> list[dict]:
    now = now or time.time()
    activity = activity if activity is not None else domain_activity(now)
    rows = []
    for s in sources:
        err = None
        ts = None
        try:
            ts = s.reader()
        except Exception as exc:  # noqa: BLE001 —— 一個來源讀唔到唔阻其他；但係唔會當休季（SQLite 撞鎖、路徑讀唔到都係問題）
            err = f"{type(exc).__name__}: {exc}"
        age = None if ts is None else (now - ts) / H
        try:
            since = s.since() if s.since else None
        except Exception as exc:  # noqa: BLE001
            since, err = None, err or f"{type(exc).__name__}: {exc}"
        if s.since:
            fresh = ts is not None and (since is None or ts >= since)
        else:
            fresh = age is not None and age <= (s.max_age_h or 0)
        try:
            act, why = s.active() if s.active else activity.get(s.domain, (None, "未知 domain"))
        except Exception as exc:  # noqa: BLE001
            act, why, err = None, "", err or f"{type(exc).__name__}: {exc}"
        if err:
            status = "error"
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
                     "error": err, "status": status, "note": s.note})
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


def schedule_freshness() -> list[dict]:
    """沿用 job_freshness.classify（同 健康.sh 同一個判斷）：過期、或者輸出新鮮但最新 run 寫住 failed 都報。"""
    try:
        import job_freshness as J
    except Exception as exc:  # noqa: BLE001
        return [{"label": "（job_freshness 讀唔到）", "level": "bad", "message": str(exc)}]
    out = []
    plist_dir = HOME / "Library" / "LaunchAgents"
    for label in J.REGISTRY:
        if not (plist_dir / f"com.antigravity.{label}.plist").exists():
            continue                                   # 刻意暫停／未安裝（例如 research-review 11-25 暫停）
        try:
            level, msg = J.classify(label, None)
        except Exception as exc:  # noqa: BLE001
            level, msg = "bad", f"{type(exc).__name__}: {exc}"
        if level == "bad":
            out.append({"label": label, "level": level, "message": msg})
    return out


def build(day: str | None = None, now: float | None = None) -> dict:
    day = day or Date.today().isoformat()
    now = now or time.time()
    src = check_sources(build_sources(now), now)
    fa = field_alerts(day)
    cg = coverage_gaps(day)
    rep = {"version": VERSION, "date": day, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "sources": src, "field_alerts": fa, "coverage_gaps": cg, "stale_jobs": schedule_freshness()}
    errors = [s for s in src if s["status"] == "error"]
    dead = [s for s in src if s["status"] == "dead"]
    check_errors = ([fa["error"]] if isinstance(fa.get("error"), str) else []) + \
                   ([f"coverage: {cg['error']}"] if isinstance(cg.get("error"), str) else [])
    nfa = sum(len(v) for v in fa.values() if isinstance(v, list))
    rep["summary"] = {"dead_sources": len(dead), "error_sources": len(errors), "check_errors": check_errors,
                      "dormant_domains": sorted({s["domain"] for s in src if s["status"] == "dormant"}),
                      "field_alerts": nfa, "stale_jobs": len(rep["stale_jobs"]),
                      "ok": not dead and not errors and not check_errors and nfa == 0 and not rep["stale_jobs"]}
    return rep


# ---------------------------------------------------------------- 輸出

def render(rep: dict) -> str:
    L = [f"📊 每日數據健康（{rep['date']}）"]
    s = rep["summary"]
    L.append(f"死來源 {s['dead_sources']}｜讀唔到／未能確認 {s.get('error_sources', 0)}｜欄位警報 {s['field_alerts']}｜過期排程 {s['stale_jobs']}"
             + (f"｜休季／冇賽事：{'、'.join(s['dormant_domains'])}" if s["dormant_domains"] else ""))
    for e in s.get("check_errors", []):
        L.append(f"  ❌ 檢查本身出錯：{e}")
    for r in rep["sources"]:
        icon = {"ok": "✅", "dead": "❌", "dormant": "💤", "error": "❌"}[r["status"]]
        age = "從未" if r["age_h"] is None else f"{r['age_h']:.0f} 鐘前"
        lim = "按賽程" if r["max_age_h"] is None else f"上限 {r['max_age_h']:g} 鐘"
        extra = f" 〔{r['error']}〕" if r["error"] else ""
        L.append(f"  {icon} [{r['domain']}] {r['source']}：{age}（{lim}）"
                 + ("" if r["model_input"] else "〔唔入模型〕") + extra
                 + (f" — {r['note']}" if r["note"] and r["status"] != "ok" else ""))
    for d, al in rep["field_alerts"].items():
        if isinstance(al, list):
            for a in al:
                L.append(f"  ❌ [{d}] 欄位 {a['field']}：{a.get('kind')} {a.get('detail', '')}")
    for j in rep["stale_jobs"]:
        L.append(f"  ❌ 排程 {j.get('label')}：{j.get('message')}")
    for d, g in rep["coverage_gaps"].items():
        if isinstance(g, dict) and g.get("gaps"):
            L.append(f"  📝 [{d}] 填唔滿嘅輸入欄 {len(g['gaps'])} 個（{g['date']}，<{g.get('threshold', 0):.0%}），最低：" +
                     "、".join(f"{'.'.join(x['field'].split('.')[-2:])} {x['fill_rate']:.0%}" for x in g["gaps"][:3]))
    return "\n".join(L)


def _alarm_state(rep: dict) -> dict[str, str]:
    """key → bad|ok（Telegram 去重用）。欄位警報唔喺度：field_health_sports 自己推，呢度只報告。dormant 唔係 ok，亦唔係 bad。"""
    m: dict[str, str] = {}
    for r in rep["sources"]:
        k = f"src:{r['domain']}:{r['source']}"
        if r["status"] in ("dead", "error"):
            m[k] = "bad"
        elif r["status"] == "ok":
            m[k] = "ok"
    for j in rep["stale_jobs"]:
        m[f"job:{j.get('label')}"] = "bad"
    return m


def _delivered(res) -> bool:
    return (isinstance(res, dict) and bool(res.get("ok")) and res.get("status") == "sent"
            and int(res.get("sent_parts") or 0) > 0)


def write_and_notify(rep: dict, telegram: bool) -> dict:
    out_dir = control_root() / "data_health"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{rep['date']}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    (out_dir / "latest.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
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
            new = [k for k, v in cur.items() if v == "bad" and k not in opened]
            healed = [k for k in opened if cur.get(k) == "ok"]       # 只有來源真係重新新鮮先算恢復（dead→dormant／error 唔算）
            if new or healed:
                import racing_telegram as T
                msg = render(rep)
                if healed:
                    msg += "\n✅ 已恢復：" + "、".join(k.split(":", 2)[-1] for k in healed)
                res = T.send_message(msg, audience="primary")
                if _delivered(res):                                   # disabled／dry_run／失敗 → 唔更新 state，下次再試
                    sent = 1
                    keep = {k: v for k, v in opened.items() if cur.get(k) != "ok"}
                    keep.update({k: rep["date"] for k in new})
                    state["open"] = keep
                    tmp = state_p.with_suffix(".tmp")
                    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                    os.replace(tmp, state_p)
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
        rep = build(a.date)
        if a.write:
            rep["output"] = write_and_notify(rep, a.telegram)
    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        print(f"data_health_daily 崩潰：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else render(rep))
    return 0 if rep["summary"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
