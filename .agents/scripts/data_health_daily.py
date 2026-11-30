#!/usr/bin/env python3
"""每日數據健康總檢（Kelvin 2026-11-30：「確保唔再有死數據」）。四個 Wong Choi 一個地方睇晒。

點解要多一個：2026-11-06 網球重建靜靜剷咗 WTA 官方發球數據抓取，之後 25 日 WTA 冇發球數據，冇任何警號 ——
`field_health_sports` 只睇「欄位由有變冇」同歷史表最新賽日，而 `wta_match_stats` 唔喺佢範圍；「從來冇填過」嘅欄亦唔會當死。

呢個腳本**唔重寫任何門檻**（AGENTS.md「一樣嘢只准有一個標準」），只做三件事：
  1. 來源層新鮮度（新）：`SOURCES` 登記表 —— 每個來源最後一次成功抓取／寫出幾耐之前。每個 domain 有一個「脈搏」來源：
     脈搏新鮮（即係個 domain 今日有做嘢）而某來源過期 → ❌ 死來源；脈搏都過期 → ⚠️ 休季／冇賽事，唔嗌。
  2. 整合現有檢查：NBA／網球欄位警報（`field_health_sports.alerts`）、排程輸出新鮮度（`job_freshness.check`）。
  3. 模型輸入覆蓋率（只列缺口，唔報警）：NBA／網球最近一日 fill < COVERAGE_GAP 嘅欄位（已退役欄除外），餵改善空間。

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
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import date as Date, datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
for _p in (str(HERE), str(REPO), str(REPO / ".agents/skills/shared_wong_choi"), str(REPO / ".agents/skills/shared_racing/scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

VERSION = 1
HOME = Path.home()
DATA = HOME / "WongChoiData"
COVERAGE_GAP = 0.70


def control_root() -> Path:
    return Path(os.environ.get("WONGCHOI_CONTROL_STATE_ROOT") or (DATA / "WongChoiControl"))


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


def tennis_provider_last(provider: str, endpoint_like: str | None = None, db: Path | None = None) -> float | None:
    con = sqlite3.connect(f"file:{db or _tennis_db()}?mode=ro", uri=True, timeout=30)
    try:
        if endpoint_like:
            row = con.execute("SELECT MAX(fetched_at) FROM raw_api_responses WHERE provider_name=? AND endpoint LIKE ? "
                              "AND (status_code IS NULL OR status_code < 400)", (provider, endpoint_like)).fetchone()
        else:
            row = con.execute("SELECT MAX(fetched_at) FROM raw_api_responses WHERE provider_name=? "
                              "AND (status_code IS NULL OR status_code < 400)", (provider,)).fetchone()
    finally:
        con.close()
    return _iso_ts(row[0]) if row else None


def tennis_table_last(table: str, column: str, db: Path | None = None) -> float | None:
    con = sqlite3.connect(f"file:{db or _tennis_db()}?mode=ro", uri=True, timeout=30)
    try:
        row = con.execute(f"SELECT MAX({column}) FROM {table}").fetchone()   # noqa: S608 —— 名稱來自登記表常數
    finally:
        con.close()
    return _iso_ts(row[0]) if row else None


@dataclass(frozen=True)
class Source:
    domain: str
    name: str
    max_age_h: float
    reader: object            # callable() -> epoch | None
    pulse: bool = False       # domain 今日有冇做嘢
    model_input: bool = True  # 有冇入模型（冇入 = 只係顯示／記錄）
    note: str = ""


def _g(*pats):
    return lambda: newest_mtime(list(pats))


def build_sources() -> list[Source]:
    au, hk = _au_root(), _hk_root()
    nba = DATA / "Wong Choi NBA Analysis"
    T = tennis_provider_last
    return [
        # ── 網球（raw_api_responses：每個 provider 最後一次成功抓取）
        Source("tennis", "Sportsbet 賽前盤口", 30, lambda: T("sportsbet", "/event-odds%"), pulse=True),
        Source("tennis", "TennisMyLife 歷史（ATP／Challenger）", 30, lambda: T("tennismylife_history")),
        Source("tennis", "TennisExplorer 賽果", 30, lambda: T("tennisexplorer")),
        Source("tennis", "WTA 官方發球數據", 30, lambda: T("wta_official_stats"),
               note="11-06 重建誤剷，11-05 起冇抓"),
        Source("tennis", "排名（composite）", 8 * 24, lambda: T("composite", "/rankings%")),
        Source("tennis", "Betfair 網球價（紙上 forward）", 1, lambda: tennis_table_last("betfair_price_snapshots", "fetched_at"),
               model_input=False),
        # ── NBA（檔案 mtime；季內每日都有）
        Source("nba", "Sportsbet NBA 盤口", 30, _g(str(nba / "*/Sportsbet_Odds_*.json")), pulse=True),
        Source("nba", "ESPN 比賽數據包", 30, _g(str(nba / "*/nba_game_data_*.json"))),
        Source("nba", "ESPN 快照", 30, _g(str(DATA / "NBA_ESPN_Snapshots" / "*"))),
        Source("nba", "引擎 sidecar（market_legs）", 30, _g(str(nba / "*/*.market_legs.json")), model_input=False),
        # ── AU（每日有賽事）
        Source("au", "Sportsbet 排位＋往績（Racecard／Formguide）", 30,
               _g(str(au / "*/*Racecard.md"), str(au / "*/*Formguide.md")), pulse=True),
        Source("au", "Sportsbet 賠率快照", 30, _g(str(au / "*/odds_history.json"), str(au / "*/Odds.json"))),
        Source("au", "Betfair 賠率", 30, _g(str(au / "*/betfair_odds_history.json"))),
        Source("au", "賽果語料（CSV）", 48, _g(str(au / "AU_Historical_Raw_Race_Results.csv"))),
        Source("au", "Sportsbet 全場時間事件", 72, _g(str(au / "AU_SB_FullTime_Events.json.gz"))),
        Source("au", "WinningTime 速度基準", 8 * 24, _g(str(au / "AU_Speed_Reference.json"))),
        # ── HKJC（一星期兩個賽日；最長隔 ~4 日）
        Source("hkjc", "HKJC 排位表", 5 * 24, _g(str(hk / "*/*排位表.md")), pulse=True),
        Source("hkjc", "HKJC 晨操", 5 * 24, _g(str(hk / "*/*晨操.json"))),
        Source("hkjc", "HKJC 往績（賽績）", 5 * 24, _g(str(hk / "*/*賽績.md"))),
        Source("hkjc", "HKJC 分段時間（HKJC_Sections）", 8 * 24, _g(str(hk / "HKJC_Sections" / "*"))),
    ]


# ---------------------------------------------------------------- 判斷

def check_sources(sources: list[Source], now: float | None = None) -> list[dict]:
    now = now or time.time()
    rows = []
    for s in sources:
        try:
            ts = s.reader()
            err = None
        except Exception as exc:  # noqa: BLE001 —— 一個來源讀唔到唔阻其他
            ts, err = None, f"{type(exc).__name__}: {exc}"
        age = None if ts is None else (now - ts) / 3600
        rows.append({"domain": s.domain, "source": s.name, "pulse": s.pulse, "model_input": s.model_input,
                     "max_age_h": s.max_age_h, "age_h": None if age is None else round(age, 1),
                     "fresh": age is not None and age <= s.max_age_h, "error": err, "note": s.note})
    # 脈搏：domain 今日有冇做嘢
    active = {}
    for r in rows:
        if r["pulse"]:
            active[r["domain"]] = r["fresh"]
    for r in rows:
        if r["fresh"]:
            r["status"] = "ok"
        elif r["pulse"]:
            r["status"] = "dormant"            # 冇賽事／休季
        elif active.get(r["domain"]):
            r["status"] = "dead"               # domain 做緊嘢但呢個來源停咗
        else:
            r["status"] = "dormant"
    return rows


def field_alerts(day: str) -> dict:
    """欄位記錄夜晚先寫當日，所以判「昨日」（今日未寫 ≠ 今日冇數據）。"""
    from datetime import timedelta
    day = (Date.fromisoformat(day) - timedelta(days=1)).isoformat()
    out = {}
    try:
        import field_health_sports as F
    except Exception as exc:  # noqa: BLE001
        return {"error": f"field_health_sports import: {exc}"}
    for d in ("nba", "tennis"):
        try:
            out[d] = F.alerts(d, day)
        except Exception as exc:  # noqa: BLE001
            out[d] = [{"field": "（讀唔到）", "kind": "error", "detail": str(exc)}]
    return out


def coverage_gaps(day: str) -> dict:
    """最近一日 fill < COVERAGE_GAP 嘅欄（已退役除外）—— 缺口清單，唔報警。"""
    out = {}
    try:
        import field_health_sports as F
    except Exception:  # noqa: BLE001
        return out
    for d in ("nba", "tennis"):
        try:
            rows = F.load(d)
        except Exception:  # noqa: BLE001
            continue
        if not rows:
            continue
        last = max(r["date"] for r in rows if r["date"] <= day) if any(r["date"] <= day for r in rows) else None
        known = F._known(d)
        gaps = [{"field": r["field"], "fill_rate": r["fill_rate"], "n": r["n"]} for r in rows
                if r["date"] == last and not r["field"].startswith("source_lag.")
                and r.get("fill_rate") is not None and r["fill_rate"] < COVERAGE_GAP and r.get("n", 0) >= 20
                and not F._is_known(r["field"], known)]
        out[d] = {"date": last, "gaps": sorted(gaps, key=lambda g: g["fill_rate"])[:30]}
    return out


def schedule_freshness() -> list[dict]:
    try:
        import job_freshness as J
    except Exception as exc:  # noqa: BLE001
        return [{"label": "（job_freshness 讀唔到）", "fresh": False, "error": str(exc)}]
    out = []
    plist_dir = HOME / "Library" / "LaunchAgents"
    for label in J.REGISTRY:
        if not (plist_dir / f"com.antigravity.{label}.plist").exists():
            continue                                   # 刻意暫停／未安裝（例如 research-review 11-25 暫停）
        try:
            r = J.check(label)
        except Exception as exc:  # noqa: BLE001
            r = {"label": label, "fresh": False, "error": str(exc)}
        if not r.get("fresh") and not r.get("pending_first_run"):
            out.append(r)
    return out


def build(day: str | None = None, now: float | None = None) -> dict:
    day = day or Date.today().isoformat()
    src = check_sources(build_sources(), now)
    rep = {"version": VERSION, "date": day, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "sources": src, "field_alerts": field_alerts(day), "coverage_gaps": coverage_gaps(day),
           "stale_jobs": schedule_freshness()}
    dead = [s for s in src if s["status"] == "dead"]
    fa = sum(len(v) for v in rep["field_alerts"].values() if isinstance(v, list))
    rep["summary"] = {"dead_sources": len(dead), "dormant_domains": sorted({s["domain"] for s in src
                                                                           if s["pulse"] and s["status"] == "dormant"}),
                      "field_alerts": fa, "stale_jobs": len(rep["stale_jobs"]),
                      "ok": not dead and fa == 0 and not rep["stale_jobs"]}
    return rep


# ---------------------------------------------------------------- 輸出

def render(rep: dict) -> str:
    L = [f"📊 每日數據健康（{rep['date']}）"]
    s = rep["summary"]
    L.append(f"死來源 {s['dead_sources']}｜欄位警報 {s['field_alerts']}｜過期排程 {s['stale_jobs']}"
             + (f"｜休季／冇賽事：{'、'.join(s['dormant_domains'])}" if s["dormant_domains"] else ""))
    for r in rep["sources"]:
        icon = {"ok": "✅", "dead": "❌", "dormant": "💤"}[r["status"]]
        age = "從未" if r["age_h"] is None else f"{r['age_h']:.0f} 鐘前"
        L.append(f"  {icon} [{r['domain']}] {r['source']}：{age}（上限 {r['max_age_h']:g} 鐘）"
                 + ("" if r["model_input"] else "〔唔入模型〕") + (f" — {r['note']}" if r["note"] and r["status"] != "ok" else ""))
    for d, al in rep["field_alerts"].items():
        if isinstance(al, list):
            for a in al:
                L.append(f"  ❌ [{d}] 欄位 {a['field']}：{a.get('kind')} {a.get('detail', '')}")
    for j in rep["stale_jobs"]:
        L.append(f"  ❌ 排程 {j.get('label')}：輸出 {j.get('age_hours')} 鐘前（上限 {j.get('max_age_hours')}）")
    for d, g in rep["coverage_gaps"].items():
        if g.get("gaps"):
            L.append(f"  📝 [{d}] 填唔滿嘅輸入欄 {len(g['gaps'])} 個（{g['date']}），最低：" +
                     "、".join(f"{'.'.join(x['field'].split('.')[-2:])} {x['fill_rate']:.0%}" for x in g["gaps"][:3]))
    return "\n".join(L)


def _alarm_keys(rep: dict) -> list[str]:
    keys = [f"src:{r['domain']}:{r['source']}" for r in rep["sources"] if r["status"] == "dead"]
    for d, al in rep["field_alerts"].items():
        if isinstance(al, list):
            keys += [f"field:{d}:{a['field']}:{a.get('kind')}" for a in al]
    keys += [f"job:{j.get('label')}" for j in rep["stale_jobs"]]
    return keys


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
            keys = _alarm_keys(rep)
            new = [k for k in keys if k not in state.get("open", {})]
            healed = [k for k in state.get("open", {}) if k not in keys]
            if new or healed:
                import racing_telegram as T
                msg = render(rep)
                if healed:
                    msg += "\n✅ 已恢復：" + "、".join(k.split(":", 2)[-1] for k in healed)
                res = T.send_message(msg, audience="primary")
                if isinstance(res, dict) and res.get("ok"):
                    sent = 1
                    opened = {k: v for k, v in state.get("open", {}).items() if k in keys}
                    opened.update({k: rep["date"] for k in new})
                    state["open"] = opened
                    tmp = state_p.with_suffix(".tmp")
                    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                    os.replace(tmp, state_p)
    return {"written": str(out_dir / f"{rep['date']}.json"), "telegram_sent": sent}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--date")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--telegram", action="store_true")
    a = ap.parse_args(argv)
    rep = build(a.date)
    if a.write:
        rep["output"] = write_and_notify(rep, a.telegram)
    print(json.dumps(rep, ensure_ascii=False, indent=1) if a.json else render(rep))
    return 0 if rep["summary"]["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
