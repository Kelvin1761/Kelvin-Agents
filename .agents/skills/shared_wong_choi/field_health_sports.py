#!/usr/bin/env python3
"""NBA／網球欄位健康（Kelvin 2026-11-26：「NBA 同網球完全冇欄位級別監察」）。

同賽馬 `shared_racing/scripts/field_health.py` 同一個目的（捉「欄位仲喺度、數值靜靜變空／變常數」），但資料形狀唔同，
所以係獨立嘅一份（AGENTS.md：AU／HKJC 唔合併；呢度亦唔塞入賽馬工具）。

每日（NBA = target_date，網球 = match_date）將**所有**輸入欄位攤平，逐欄記：n、填充率、唔同值數目、平均、SD。
  NBA：當日 ledger 嘅 `model_obs`（賽前、已發佈快照；每條腿最後一份）＋ `settlement`（分鐘、實際數字）＋ `availability_obs`。
  三分專用欄同時記全體及三分球適用分母，原欄繼續監察總量，週報用適用分母。
  網球：當日已定價 prop（`prop_tracker`）嘅模型／市場機率、賠率、`pricing_evidence_json`（資料質素、選手 serve／return、fixture、quote）。
寫入 `<WongChoiControl>/field_health/<domain>.jsonl`（同一日重跑會覆蓋嗰日）。

警報（只係捉變化，唔睇絕對值；預先寫死）：同之前 14 日（最少 5 日有數）比較
  * dead：之前填充率中位數 ≥ 0.8，今日 < 0.5
  * constant：（數值欄）之前唔同值中位數 ≥ 5，今日有值 ≥ 30 行但得 1 個值（空白行唔計，I173）；日期／時間類欄唔計（一日得一場波就自然得一個值）
  * shrunk：之前 n 中位數 ≥ 50，今日 n < 中位數嘅 30%（成批冇咗）
  * stale：（網球歷史來源）落後 ≥7 日而且比之前 14 日中位數多 ≥3 日 = 來源停咗更新
一直都空／一直都常數嘅欄位唔報（佢哋係「預期空」，例如已中止 shadow 留低嘅欄）。同一個 (domain, 欄位, 類型) 7 日內只推一次 primary。

    python3 field_health_sports.py --domain nba|tennis --date YYYY-MM-DD [--telegram]
    python3 field_health_sports.py --domain nba --backfill 30        # 補歷史做基準（唔發 Telegram）
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sqlite3
import statistics
import sys
import tempfile
from collections import defaultdict
from datetime import date as Date, datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
NBA_AUTO = REPO / ".agents" / "skills" / "nba" / "nba_daily_auto"
RACING = REPO / ".agents" / "skills" / "shared_racing" / "scripts"

VERSION = "field-health-sports-v1"
BASELINE_DAYS, MIN_BASE_DAYS = 14, 5
ALERT_COOLDOWN_DAYS = 7
STALE_MIN_DAYS, STALE_EXTRA_DAYS = 7, 3      # 來源落後 ≥7 日而且比平時多 ≥3 日 = 停咗更新
SKIP_SUFFIX = ("_at", "_id", "sha256", "snapshot_id", "recorded_at", "captured_at", "tip_off", "start_time_utc",
               "target_date", "match_date", "as_of_date", "data_season", "requested_season")


def control_root() -> Path:
    return Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (Path.home() / "WongChoiData" / "WongChoiControl"))


def ledger_file(domain: str) -> Path:
    return control_root() / "field_health" / f"{domain}.jsonl"


def flatten(d: dict, prefix: str = "", depth: int = 0, ids: dict | None = None) -> dict:
    """攤平；純數字 key（球員 id 等，包括單位數如 7、5）喺**每個 dict 自己嗰層**按數值排序變 <id1>、<id2>，
    所以同一欄名唔受分支／key 出現次序影響（調換兩個 evidence 分支、或者 dict 插入次序唔同，欄名都一樣，基線唔會拆）。
    `ids` 參數只為舊呼叫相容，已唔使用。
    （2026-11-30：舊 regex `\\d{2,}` 漏咗單位數 id；之後「整份 evidence 首次出現次序」令欄名跟分支次序，Sol 搵到。）"""
    out = {}
    numeric = sorted((k for k in (d or {}) if re.fullmatch(r"\d+", str(k))), key=lambda k: (int(str(k)), str(k)))
    slot = {str(k): f"<id{n}>" for n, k in enumerate(numeric, 1)}
    for k, v in (d or {}).items():
        k = slot.get(str(k), k)
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            if depth < 5:
                out.update(flatten(v, key + ".", depth + 1))
        elif not isinstance(v, list):
            out[key] = v
    return out


# 佔位字串當缺值：網球 fixture.round 以前寫 "UNKNOWN"，被當有值 → 填充率假 100%（12-17 改空字串先「跌」到 47%）。
MISSING_TOKENS = frozenset({"UNKNOWN", "N/A", "NA", "NONE", "NULL"})


def profile(rows: list[dict]) -> list[dict]:
    """→ 每欄一行：n（有呢個 key 嘅行）、fill、distinct、mean、sd（數字先有）。"""
    seen, filled, vals, nums = defaultdict(int), defaultdict(int), defaultdict(set), defaultdict(list)
    for r in rows:
        for k, v in r.items():
            if k.endswith(SKIP_SUFFIX):
                continue
            seen[k] += 1
            if v is None or v == "" or (isinstance(v, str) and v.strip().upper() in MISSING_TOKENS):
                continue
            filled[k] += 1
            vals[k].add(str(v)[:40])
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
                nums[k].append(float(v))
    out = []
    for k in sorted(seen):
        x = nums.get(k) or []
        out.append({"field": k, "n": seen[k], "fill_rate": round(filled[k] / seen[k], 4), "distinct": len(vals[k]),
                    "mean": round(statistics.fmean(x), 6) if x else None,
                    "sd": round(statistics.pstdev(x), 6) if len(x) > 1 else None})
    return out


# ---------------------------------------------------------------- 讀數

# EXP-20261220-02. Retain the original all-market observations and alerts.
# The three new health measurements use the same FG3M scope as nba_engine.legs.
THREE_FIELDS = ("p_3pm_bb", "p_3pm_bb_reason", "p_3pm_bb_formula")
THREE_SCOPE = "fg3m."


def _nba_model_health(row, ledger) -> dict:
    projected = flatten(row)
    if ledger.market_label(row.get("market")) == ledger.MARKET_LABEL["fg3m"]:
        for field in THREE_FIELDS:
            value = row.get(field)
            if field == "p_3pm_bb" and (type(value) not in (int, float) or not 0 <= value <= 1):
                value = None
            elif field != "p_3pm_bb" and (not isinstance(value, str) or not value.strip()):
                value = None
            # Even an absent key must count against eligible legs.
            projected[THREE_SCOPE + field] = value
    return projected


def nba_rows(day: str) -> list[dict]:
    sys.path.insert(0, str(NBA_AUTO))
    import nba_market_ledger as L
    by_leg: dict[tuple, dict] = {}
    settlements, availability = [], []
    for r in L._iter_rows(Path(L.ledger_root()), day, strict=True):
        if r.get("row_type") == "model_obs" and L._pre_tip(r) and r.get("snapshot_role") != "warmup":
            k = L._leg_key(r)
            if k not in by_leg or str(r.get("snapshot_created_at") or "") >= str(by_leg[k].get("snapshot_created_at") or ""):
                by_leg[k] = r
        elif r.get("row_type") == "settlement":
            settlements.append(flatten({"settle": {k: r.get(k) for k in ("actual", "minutes", "outcome", "y")}}))
        elif r.get("row_type") == "availability_obs":
            availability.append(flatten({"availability": {k: r[k] for k in ("espn_level", "espn_status", "official_level", "team") if k in r}}))
    return [_nba_model_health(r, L) for r in by_leg.values()] + settlements + availability


def tennis_db() -> Path:
    ptr = Path.home() / ".wongchoi_tennis_db"
    try:
        p = Path(ptr.read_text(encoding="utf-8").strip())
        if p.exists():
            return p
    except OSError:
        pass
    return REPO / "tennis-wong-choi" / "tennis_wc.db"


def tennis_rows(day: str, db: Path | None = None) -> list[dict]:
    con = sqlite3.connect(f"file:{db or tennis_db()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    out = []
    try:
        for r in con.execute("""SELECT model_prob, model_prob_raw, market_prob_fair, decimal_odds, temper_strength, line,
                                       is_point_in_time, pricing_evidence_json FROM prop_tracker WHERE match_date = ?""", (day,)):
            try:
                ev = json.loads(r["pricing_evidence_json"] or "{}") or {}
            except ValueError:
                ev = {}
            base = {k: r[k] for k in ("model_prob", "model_prob_raw", "market_prob_fair", "decimal_odds",
                                      "temper_strength", "line", "is_point_in_time")}
            out.append({**flatten(base), **flatten(ev, "evidence.")})
    finally:
        con.close()
    return out


def source_lags(domain: str, day: str, db: Path | None = None) -> list[dict]:
    """來源新鮮度（Tennis session 2026-11-26：TML 由 10-28 起每次 run 都 PlayerIdentityConflict 中止，一個月冇新歷史，
    log 只寫 WARNING）：每個歷史來源最新 match_date 落後 day 幾多日 → `source_lag.<provider>`（mean = 日數）。"""
    if domain != "tennis":
        return []
    con = sqlite3.connect(f"file:{db or tennis_db()}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT source_provider, MAX(match_date) FROM player_match_history "
                           "WHERE match_date <= ? GROUP BY source_provider", (day,)).fetchall()
    finally:
        con.close()
    d0 = Date.fromisoformat(day)
    out = []
    for prov, last in rows:
        if not prov or not last or prov == "mock":
            continue
        lag = (d0 - Date.fromisoformat(str(last)[:10])).days
        out.append({"field": f"source_lag.{prov}", "n": 1, "fill_rate": 1.0, "distinct": 1, "mean": float(lag), "sd": None,
                    "last_date": str(last)[:10]})
    return out


# ---------------------------------------------------------------- 帳同警報

def load(domain: str) -> list[dict]:
    p = ledger_file(domain)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def _lock(domain: str):
    import fcntl
    path = control_root() / "field_health" / f".{domain}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(path, "w")
    fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


def write_day(domain: str, day: str, prof: list[dict]) -> None:
    rows = [r for r in load(domain) if r.get("date") != day]
    rows += [dict(r, date=day, domain=domain) for r in prof]
    rows.sort(key=lambda r: (r["date"], r["field"]))
    p = ledger_file(domain)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")   # 獨立暫存檔，並行唔會撞
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    os.replace(tmp, p)


def _known(domain: str) -> list[dict]:
    """確認刻意停用／已知凍結嘅欄（`resources/known_retired_fields.json`，同 gap_report 同一份）：唔報警。"""
    try:
        return [f for f in json.loads((HERE / "resources" / "known_retired_fields.json").read_text(encoding="utf-8"))["fields"]
                if f.get("domain") == domain]
    except (OSError, ValueError, KeyError):
        return []


def _is_known(field: str, known: list[dict]) -> bool:
    for k in known:
        pat = str(k.get("field") or "")
        if field == pat or (pat.endswith("*") and field.startswith(pat[:-1])):
            return True
    return False


def alerts(domain: str, day: str, history: list[dict] | None = None) -> list[dict]:
    rows = history if history is not None else load(domain)
    lo = (Date.fromisoformat(day) - timedelta(days=BASELINE_DAYS)).isoformat()
    today = {r["field"]: r for r in rows if r["date"] == day}
    base = defaultdict(list)
    for r in rows:
        if lo <= r["date"] < day:
            base[r["field"]].append(r)
    out = []
    game_counts = {r["date"]: r["mean"] for r in rows if r.get("field") == "scheduled_games" and r.get("mean") is not None}
    if domain == "nba" and day in game_counts and game_counts[day] == 0:
        return []
    game_tag_shrunk = False
    if domain == "nba" and game_counts.get(day, 0) > 0:
        ledger_games = today.get("game_tag", {}).get("distinct", 0)
        if ledger_games < game_counts[day]:
            out.append({"field": "game_tag", "kind": "shrunk", "detail": f"ledger {ledger_games} 場，賽程 {game_counts[day]:g} 場"})
            game_tag_shrunk = True
    active_days = {
        r["date"] for r in rows
        if lo <= r["date"] < day
        and r.get("field") != "scheduled_games"
        and game_counts.get(r["date"]) != 0
    }
    if not (set(today) - {"scheduled_games"}) and len(active_days) >= 10:
        out.append({"field": "（全部欄位）", "kind": "empty", "detail": "今日完全冇數據，但之前 14 日有 ≥10 日有"})
        if domain != "nba" or not game_counts.get(day, 0):
            return out
    for field, hist in base.items():
        if field == "scheduled_games":
            continue
        if field.startswith("source_lag."):
            t = today.get(field)
            lags = [h["mean"] for h in hist if h.get("mean") is not None]
            if t and t.get("mean") is not None and len(lags) >= MIN_BASE_DAYS:
                med = statistics.median(lags)
                if t["mean"] >= STALE_MIN_DAYS and t["mean"] >= med + STALE_EXTRA_DAYS:
                    out.append({"field": field, "kind": "stale",
                                "detail": f"最新資料 {t.get('last_date')}，落後 {t['mean']:.0f} 日（平時 {med:.0f} 日）"})
            continue
        if len({h["date"] for h in hist}) < MIN_BASE_DAYS:
            continue
        if domain == "nba" and day not in game_counts:
            hist = [h for h in hist if game_counts.get(h["date"]) != 0]
            if len(hist) < MIN_BASE_DAYS:
                continue
        fill = statistics.median(h["fill_rate"] for h in hist)
        dist = statistics.median(h["distinct"] for h in hist)
        n = statistics.median(h["n"] for h in hist)
        t = today.get(field)
        shrink_n = n
        current_n = t["n"] if t else 0
        shrink_allowed = True
        if domain == "nba":
            games = game_counts.get(day, 0)
            per_game = [h["n"] / game_counts[h["date"]] for h in hist if game_counts.get(h["date"], 0) > 0]
            shrink_allowed = games > 2 and len(per_game) >= MIN_BASE_DAYS
            if day not in game_counts:
                shrink_allowed = True
            elif shrink_allowed:
                shrink_n = statistics.median(per_game)
                current_n /= games
        if t is None:
            if not (field == "game_tag" and game_tag_shrunk) and (
                (domain == "nba" and game_counts.get(day, 0) > 0)
                or ((domain != "nba" or day not in game_counts) and n >= 50)
            ):
                out.append({"field": field, "kind": "shrunk", "detail": f"今日冇呢欄（之前每日 n 中位數 {n:g}）"})
            continue
        if fill >= 0.8 and t["fill_rate"] < 0.5:
            out.append({"field": field, "kind": "dead", "detail": f"填充率 {fill:.2f} → {t['fill_rate']:.2f}"})
        elif dist >= 5 and round(t["n"] * (t.get("fill_rate") or 0)) >= 30 and t["distinct"] == 1 and t.get("mean") is not None:   # 只計數值欄
            out.append({"field": field, "kind": "constant", "detail": f"唔同值 {dist:g} → 1（有值 {round(t['n'] * t['fill_rate'])} 行）"})
        elif n >= 50 and shrink_allowed and current_n < (0.5 if domain == "nba" and day not in game_counts else 0.3) * shrink_n and not (field == "game_tag" and game_tag_shrunk):
            out.append({"field": field, "kind": "shrunk", "detail": f"n {n:g} → {t['n']}"})
    known = _known(domain)
    out = [a for a in out if not _is_known(a["field"], known)]
    return sorted(out, key=lambda a: (a["kind"], a["field"]))


def _state_path(domain: str) -> Path:
    return control_root() / "field_health" / f"alert_state_{domain}.json"     # 每個 domain 一個（Sol：唔好共用）


def _load_state(domain: str) -> dict:
    try:
        return json.loads(_state_path(domain).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _alert_key(row: dict) -> str:
    key = f"{row['field']}|{row['kind']}"
    # Separate an unreadable ledger from a missing model or timetable.
    return f"{key}|{row.get('reason', 'unknown')}" if row['kind'] == 'unreadable' else key


def _telegram():
    if str(RACING) not in sys.path:
        sys.path.insert(0, str(RACING))
    import racing_telegram
    return racing_telegram


def _notice_prefix(domain: str) -> str:
    return f"field-health:{domain}:"


def _batch_digest(day: str, alerts: list[dict]) -> str:
    import hashlib
    identity = json.dumps([day, sorted(_alert_key(a) for a in alerts)], ensure_ascii=False)
    return hashlib.sha256(identity.encode("utf-8")).hexdigest()


def _legacy_alert_marker(domain: str, alert: dict) -> Path:
    """上一版逐個警報嘅 .alert-pending 檔（只讀，唔再寫）。"""
    import hashlib
    digest = hashlib.sha256(_alert_key(alert).encode("utf-8")).hexdigest()
    return _state_path(domain).with_suffix(f".{digest}.alert-pending")


def _legacy_batch_marked(domain: str, day: str, due: list[dict]) -> bool:
    """舊版批次標記（同一日同一批嘅 .telegram-pending／.batch-pending）存在＝當已發。
    舊批次檔只有雜湊：只認得出「同一日同一批」，認唔出嘅唔會再封鎖成個 domain（覆核甲 6）。"""
    state = _state_path(domain)
    digest = _batch_digest(day, due)
    return any(state.with_suffix(f".{digest}.{suffix}").exists() for suffix in ("telegram-pending", "batch-pending"))


def _unresolved_alerts(records: list[dict], found: list[dict]) -> list[dict]:
    """排走仲喺 pending（結果不明）批次入面嘅警報：唔自動重發，等人核實；其他照發。
    records 要同補冷卻用同一份快照（notices(state=None)），唔好分兩次掃描。"""
    blocked = set()
    for notice in records:
        if notice.get("state") == "pending":
            blocked.update((notice.get("meta") or {}).get("alerts") or [])
    return [alert for alert in found if _alert_key(alert) not in blocked]


def due_alerts(domain: str, day: str, found: list[dict]) -> list[dict]:
    """讀取失敗每個原因每日一次，欄位趨勢同一類維持 7 日。成功先 mark_sent。"""
    state = _load_state(domain)
    due = []
    for a in found:
        last = state.get(_alert_key(a))
        if a['kind'] == 'unreadable':
            if not last or day > last:
                due.append(a)
            continue
        if last and (Date.fromisoformat(day) - Date.fromisoformat(last)).days < ALERT_COOLDOWN_DAYS:
            continue
        due.append(a)
    return due


def mark_sent(domain: str, day: str, sent: list[dict]) -> None:
    state = _load_state(domain)
    for alert in sent:
        key = _alert_key(alert)
        if not state.get(key) or state[key] < day:
            state[key] = day
    p = _state_path(domain)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


VOLUME_GROUP_MIN = 10          # 咁多欄由同一個數跌到同一個數 = 場數少咗，唔係逐欄壞


def telegram_text(domain: str, day: str, due: list[dict]) -> str:
    zh = {"unreadable": "今次讀取唔完整", "dead": "死咗", "constant": "變常數", "shrunk": "成批少咗", "empty": "成日冇數據", "stale": "來源停咗更新"}
    name = "NBA" if domain == "nba" else "網球"
    # 一日場數少，每個欄都會一齊縮水：同一組「之前 → 今日」數字夾埋一行，唔好當幾十個欄壞咗。
    # 照樣報（抓少咗場次都係呢個樣），但講清楚要對場數，唔係逐欄查。
    by_detail: dict[str, list[dict]] = {}
    for a in due:
        if a["kind"] == "shrunk" and a["detail"].startswith("n "):
            by_detail.setdefault(a["detail"], []).append(a)
    volume = {d: v for d, v in by_detail.items() if len(v) >= VOLUME_GROUP_MIN}
    grouped = {id(a) for v in volume.values() for a in v}
    due = [a for a in due if id(a) not in grouped]
    note = [f"・紀錄數量少咗（{d}），{len(v)} 個欄位一齊縮。多數係當日賽事少；如果應該有多啲場，先查抓取。" for d, v in volume.items()]
    if not due:
        return "\n".join([f"🩺 {name} {day}：紀錄數量明顯少咗，未見個別欄位獨自壞（同之前 {BASELINE_DAYS} 日比）", *note])
    lines = [f"🩺 {name} 欄位健康 {day}：{len(due)} 個欄位突然唔妥（同之前 {BASELINE_DAYS} 日比）", *note]
    lines += [f"・{a['field']}：{zh[a['kind']]}（{a['detail']}）" for a in due[:10]]
    if len(due) > 10:
        lines.append(f"・另外 {len(due) - 10} 個（全文：<WongChoiControl>/field_health/{domain}.jsonl）")
    lines.append("可能係抓取／解析靜靜壞咗；要 Opus 查。")
    return "\n".join(lines)


def weekly_table(domain: str, weeks: int = 8, today: str | Date | None = None) -> list[dict]:
    """每週健康巡查（health_sweep）用：逐欄逐 ISO 週嘅平均填充率／唔同值／n（同賽馬 *_Field_Health.jsonl 一樣嘅欄位名）。
    先用 as_of 過濾未完週，再揀最近 `weeks` 週。"""
    as_of = Date.fromisoformat(today) if isinstance(today, str) else (today or Date.today())
    current_monday = as_of - timedelta(days=as_of.weekday())
    agg: dict[tuple, list[dict]] = defaultdict(list)
    for r in load(domain):
        y, w, _ = Date.fromisoformat(r["date"]).isocalendar()
        if (current_monday - Date.fromisocalendar(y, w, 1)).days // 7 < 1:
            continue
        agg[(f"{y}-W{w:02d}", r["field"])].append(r)
    # Never average all-market rates and applicable rates together. Historical
    # rows stay untouched, and alerts() still sees both independent time series.
    # Only expect dedicated measurements after the first one was actually
    # recorded. Missing later days are visible, even across week boundaries.
    scopes = {}
    if domain == "nba":
        scoped = {THREE_SCOPE + name for name in THREE_FIELDS}
        measured = [r["date"] for (_, f), xs in agg.items() if f in scoped for r in xs]
        if measured:
            start = min(measured)
            for wk in sorted({k[0] for k in agg}):
                for field in THREE_FIELDS:
                    days = {x["date"] for f in ("market", field)
                            for x in agg.get((wk, f), ()) if x["date"] >= start}
                    key = (wk, field)
                    raw = agg.get(key, [])
                    xs = agg.pop((wk, THREE_SCOPE + field), [])
                    if not xs and not days:
                        continue
                    missing = sorted(days - {x["date"] for x in xs})
                    scopes[key] = {"scope": "fg3m", "scope_days": len(xs), "raw_days": len(raw),
                                   "raw_n": sum(x["n"] for x in raw),
                                   "scope_n": sum(x["n"] for x in xs),
                                   "scope_missing_dates": missing}
                    agg[key] = xs
    keep = sorted({k[0] for k in agg})[-weeks:]
    out = []
    for (wk, field), xs in sorted(agg.items()):
        if wk in keep:
            if not xs:
                out.append({"week": wk, "source": "daily", "field": field, **scopes[(wk, field)],
                            "n": 0, "fill_rate": None, "distinct": 0})
                continue
            latest = max(xs, key=lambda x: x["date"])
            out.append({"week": wk, "source": "daily", "field": field, **scopes.get((wk, field), {}),
                        "n": round(statistics.fmean(x["n"] for x in xs)),
                        "fill_rate": round(statistics.fmean(x["fill_rate"] for x in xs), 4),
                        "distinct": round(statistics.fmean(x["distinct"] for x in xs), 1),
                        **({"mean": round(latest["mean"], 2)} if field.startswith("source_lag.") and latest.get("mean") is not None else {})})
    return out


def run_day(domain: str, day: str, telegram: bool = False) -> dict:
    read_error = None
    try:
        rows = nba_rows(day) if domain == "nba" else tennis_rows(day)
    except Exception as exc:  # A failed read must not replace the saved day.
        if domain != "nba":
            raise
        read_error = type(exc).__name__
        rows = []
    prof = profile(rows)
    if domain == "nba":
        confirmed_rest = False
        try:
            sys.path.insert(0, str(NBA_AUTO.parent))
            from nba_schedule import load_espn_schedule
            games, reachable = load_espn_schedule(day)
            if reachable is True and isinstance(games, (set, list, tuple)):
                confirmed_rest = len(games) == 0
                prof.append({"field": "scheduled_games", "n": 1, "fill_rate": 1.0,
                             "distinct": 1, "mean": len(games), "sd": None})
            else:
                games = None
        except Exception:  # 賽程讀唔到唔當零場
            games = None
        if (not read_error and not confirmed_rest
                and not any(isinstance(r.get("market"), str) and r["market"].strip() for r in rows)):
            read_error = "missing_pre_tip_models" if games else "unconfirmed_schedule_no_models"
    if prof:
        try:
            prof += source_lags(domain, day)
        except Exception:  # noqa: BLE001 —— 新鮮度讀唔到唔阻欄位記錄
            pass
    lock = _lock(domain)
    try:
        if read_error:
            # Compare the current scan instead of reporting a previous good
            # rerun as today's result. Retain the last complete day on disk.
            current = [r for r in load(domain) if r["date"] != day] + [dict(r, date=day) for r in prof]
            detail = {"missing_pre_tip_models": "有賽程但冇賽前模型預測",
                      "unconfirmed_schedule_no_models": "賽程未能確認，亦未見賽前模型預測"}.get(
                          read_error, f"讀取失敗（{read_error}）")
            found = [{"field": "NBA 預測帳本", "kind": "unreadable", "reason": read_error,
                      "detail": detail + "，今次冇覆寫健康紀錄"}] + alerts(domain, day, current)
        else:
            if prof and (domain != "nba" or rows):
                write_day(domain, day, prof)
            found = alerts(domain, day)          # 冇數據都要判（「成日冇數據」）
        # 一次讀晒呢個 domain 嘅通知（sent＋pending 同一份快照）：逐個檔只讀一次，
        # 人手喺掃描途中核實，嗰個檔一係仲係 pending（封鎖）一係已經 sent（補冷卻），唔會兩邊都漏。
        records = _telegram().notices(prefix=_notice_prefix(domain), state=None) if telegram else []
        if telegram:
            # 人手確認送達後，以原通知日期補回冷卻帳。
            for record in records:
                if record.get("state") != "sent":
                    continue
                meta = record.get("meta") or {}
                notice_day = meta.get("day", "")
                if notice_day and notice_day <= day:
                    matched = [a for a in found if _alert_key(a) in (meta.get("alerts") or [])]
                    if matched:
                        mark_sent(domain, notice_day, matched)
        due = _unresolved_alerts(records, due_alerts(domain, day, found)) if telegram else []
        sent = 0
        notice = None
        if telegram and due:
            # 上一版逐個 .alert-pending 標記＝當已發：記入冷卻，唔再發
            migrated = _load_state(domain)
            legacy = [a for a in due if _alert_key(a) not in migrated and _legacy_alert_marker(domain, a).exists()]
            if legacy:
                mark_sent(domain, day, legacy)
                due = [a for a in due if a not in legacy]
        if telegram and due:
            # 一批一個 key；meta 記低批次成員，pending 時只封鎖呢幾個警報（唔封成個 domain）
            key = f"{_notice_prefix(domain)}{day}:{_batch_digest(day, due)}"
            legacy_batch = _legacy_batch_marked(domain, day, due)
            notice = _telegram().notify_once(
                key, telegram_text(domain, day, due), audience="primary", legacy_sent=legacy_batch,
                meta={"domain": domain, "day": day, "alerts": sorted(_alert_key(a) for a in due)})
            if notice == "sent" and not legacy_batch:
                sent = len(due)
            if notice == "sent":
                # pending 由狀態帳擋住，核實未送出後可以即時補發
                mark_sent(domain, day, due)
    finally:
        lock.close()
    return {"version": VERSION, "domain": domain, "date": day, "rows": len(rows), "fields": len(prof),
            "alerts": found, "sent": sent, **({"notice": notice} if notice else {}),
            **({"read_error": read_error} if read_error else {})}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--domain", choices=["nba", "tennis"], required=True)
    ap.add_argument("--date")
    ap.add_argument("--backfill", type=int, help="補過去 N 日（唔發 Telegram）")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)
    if a.backfill:
        end = Date.fromisoformat(a.date) if a.date else Date.today()
        failed = False
        for i in range(a.backfill, -1, -1):
            d = (end - timedelta(days=i)).isoformat()
            r = run_day(a.domain, d)
            failed = failed or bool(r.get("read_error"))
            print(f"{d}: rows={r['rows']} fields={r['fields']} alerts={len(r['alerts'])} {r.get('read_error', '')}")
        return int(failed)
    if not a.date:
        ap.error("要 --date 或者 --backfill")
    r = run_day(a.domain, a.date, a.telegram)
    print(json.dumps({k: v for k, v in r.items() if k != "alerts"}, ensure_ascii=False))
    for x in r["alerts"]:
        print(f"  ⚠️ {x['field']}: {x['kind']} {x['detail']}")
    return int(bool(r.get("read_error")))


if __name__ == "__main__":
    sys.exit(main())
