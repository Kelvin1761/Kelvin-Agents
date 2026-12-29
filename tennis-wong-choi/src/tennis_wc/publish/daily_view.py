"""每日頁共用資料：「今日預測」同「值得考慮嘅注」（K253 第 4 點，Kelvin 2026-12-28 批）。

Dashboard exporter、每日文字報告（report.py）、Telegram 主卡（telegram.py）都只由 ``build`` 讀，唔各自計。

- 預測：只列主要賽事（``props.match_tier`` 判斷；巡迴賽、WTA125、挑戰賽）。模型勝率、莊家去水勝率、差距
  全部係引擎寫低嘅 ``predictions`` 最新一行，原樣搬出，唔重算。UTR／ITF 唔列，只計場數。
- 零注原因：由每一關實際剷走幾多場計（``funnel``），唔估。讀唔到資料就寫讀唔到，唔當冇賽事。
  每關用嘅判斷全部借 ``select.featured`` 自己嘅函數同常數，唔另立門檻；呢度只係數，唔改揀注。

唯讀：唔建表、唔寫入。
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from datetime import datetime, timezone

PAPER_NOTICE = "紙上、未證實賺錢"

# 零注原因：次序 = 關卡次序；第一個跌到 0 嘅關就係原因。
REASONS = {
    "unreadable": "讀唔到資料",
    "no_fixtures": "未有賽程資料",
    "no_main_events": "冇主要賽事",
    "no_market": "未有盤口",
    "data_incomplete": "資料未齊",
    "no_edge": "模型冇優勢",
    "odds_cap": "賠率過高",
    "disagreement": "同市場差距過大",
    "other_gates": "其他規則剷走",
    "not_selected_yet": "未到揀精選時間",
}


def _finite(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _has_table(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


RUN_MARKER = ("tennis_wc_pipeline", "run_daily_source_errors")  # tennis_wc.run._record_run 寫


def analysis_completed(conn, match_date: str) -> bool:
    """「呢日已完成分析」唯一定義：dashboard 發佈日期、零注照發、補班核對全部靠呢個。

    ``price_day`` 每次行完都寫 run 標記（失敗都寫），所以只認最新一個標記嘅 readiness.severity == "ok"。
    舊標記冇 readiness、未有標記、讀唔到 = 證明唔到完成，一律 False（唔放寬）。
    """
    try:
        if not _has_table(conn, "raw_api_responses"):
            return False
        row = conn.execute(
            "SELECT response_json FROM raw_api_responses WHERE provider_name = ? AND entity_type = ?"
            " AND entity_external_id = ? ORDER BY id DESC LIMIT 1", (*RUN_MARKER, match_date)).fetchone()
        payload = json.loads(row[0] or "{}") if row else {}
    except (sqlite3.Error, TypeError, ValueError):
        return False
    readiness = payload.get("readiness") if isinstance(payload, dict) else None
    return isinstance(readiness, dict) and readiness.get("severity") == "ok"


def _is_doubles(tournament_name, a_name, b_name) -> bool:
    # 同 dashboard 覆蓋率一樣嘅雙打定義：賽事名有 Doubles，或者「球員」名係 A/B 組合。
    return ("doubles" in str(tournament_name or "").lower()
            or "/" in str(a_name or "") or "/" in str(b_name or ""))


def tier_label(tier: str, level: str | None) -> str:
    """顯示用：TOUR 入面再分 WTA125（只睇引擎解析出嚟嘅 level，唔重新分類）。"""
    if tier == "CHALLENGER":
        return "挑戰賽"
    if tier == "TOUR":
        return "WTA125" if "125" in str(level or "") else "巡迴賽"
    return tier


def _event_name(name):
    """來源只俾內部編號（例如 380-2026）嘅賽事，唔當名顯示。"""
    text = str(name or "").strip()
    return None if not text or re.fullmatch(r"\d+-\d{4}", text) else text


def _prediction(row) -> dict:
    """引擎寫低嘅數原樣搬出；有盤口用 selection 嗰邊，冇盤口用 pricing_json 入面球員 A 嘅模型勝率。"""
    if row is None:
        return {"prediction_id": None, "selection_name": None, "model_probability": None,
                "market_probability": None, "edge": None, "has_market": False}
    model = _finite(row["model_probability"])
    market = _finite(row["no_vig_market_probability"])
    if model is not None and market is not None:
        return {"prediction_id": int(row["id"]), "selection_name": row["selection_name"],
                "model_probability": model, "market_probability": market,
                "edge": _finite(row["edge"]), "has_market": True}
    player_a = None
    try:
        player_a = _finite(json.loads(row["pricing_json"] or "{}")["pricing"]["model"]["player_a_probability"])
    except (ValueError, TypeError, KeyError):
        player_a = None
    return {"prediction_id": int(row["id"]), "selection_name": row["player_a"] if player_a is not None else None,
            "model_probability": player_a, "market_probability": None, "edge": None, "has_market": False}


def _reason(funnel: dict, gates: dict, selected: bool = True) -> str | None:
    if funnel["picked"]:
        return None
    if funnel["singles"] == 0:
        return "no_fixtures"
    if funnel["main"] == 0:
        return "no_main_events"
    if funnel["priced"] == 0:
        return "no_market"
    if funnel["complete"] == 0:
        return "data_incomplete"
    if funnel["value"] == 0:
        return "no_edge"
    if gates["odds_cap"] and funnel["under_odds_cap"] == 0:
        return "odds_cap"
    if gates["disagreement"] and funnel["within_disagreement"] == 0:
        return "disagreement"
    return "other_gates" if selected else "not_selected_yet"


def reason_text(view: dict) -> str | None:
    """一句講晒零注原因，數字全部由 funnel 嚟。"""
    code = view.get("no_pick_reason")
    if code is None:
        return None
    f = view.get("funnel") or {}
    date = view.get("match_date") or ""
    if code == "unreadable":
        # 例外內容只留喺 view["error"]；呢句會去到內容 Telegram。
        return f"讀唔到 {date} 嘅資料，唔代表冇賽事。"
    if code == "not_selected_yet":
        return (f"暫時有 {f['within_disagreement']} 場過到資料、優勢、賠率同差距關，"
                f"但仲未到揀精選時間（每晚 21:00 同 23:00）。")
    if code == "no_fixtures":
        return f"未有 {date} 嘅賽程資料（未抓到或者未出），唔代表冇賽事。"
    low = view.get("low_tier_matches", 0)
    if code == "no_main_events":
        return f"冇主要賽事（巡迴賽／WTA125／挑戰賽）；當日 {f.get('singles', 0)} 場單打全部係低級別或級別未明（低級別 {low} 場）。"
    if code == "no_market":
        return f"主要賽事 {f['main']} 場，全部未有 Sportsbet 可揀盤口。"
    if code == "data_incomplete":
        return f"主要賽事 {f['main']} 場、有盤口 {f['priced']} 場，全部資料未齊（雙方發球紀錄或資料質素未夠）。"
    if code == "no_edge":
        return f"主要賽事 {f['main']} 場、資料齊 {f['complete']} 場，模型冇優勢（冇一個盤口過模型優勢門檻）。"
    if code == "odds_cap":
        return f"模型有優勢 {f['value']} 場，但全部賠率 ≥{view['gates']['odds_cap']:g} 倍，按規則唔揀。"
    if code == "disagreement":
        return (f"模型有優勢 {f['value']} 場（賠率合格 {f['under_odds_cap']} 場），但同市場差距全部 "
                f">{view['gates']['disagreement'] * 100:g} 個百分點，按規則唔揀。")
    return (f"模型有優勢而且過晒賠率／差距關嘅有 {f['within_disagreement']} 場，但都被其他規則剷走"
            f"（例如已開賽、已撤盤、定價版本唔啱、同一場已喺另一日揀過）。")


def low_tier_text(view: dict) -> str | None:
    parts = []
    if view.get("low_tier_matches"):
        parts.append(f"另有 {view['low_tier_matches']} 場低級別賽事（UTR／ITF），模型冇資料，唔列。")
    if view.get("unknown_tier_matches"):
        parts.append(f"另有 {view['unknown_tier_matches']} 場賽事級別未明，唔列。")
    return "".join(parts) or None


def _empty(match_date: str, status: str, error: str | None = None) -> dict:
    view = {"match_date": match_date, "status": status, "error": error, "notice": PAPER_NOTICE,
            "predictions": [], "low_tier_matches": 0, "unknown_tier_matches": 0,
            "funnel": {}, "gates": {}, "picks": 0, "analysis_completed": False,
            "no_pick_reason": "unreadable" if status != "ok" else None}
    view["no_pick_text"] = reason_text(view)
    view["low_tier_text"] = None
    return view


def build(conn, match_date: str, now: datetime | None = None) -> dict:
    """``match_date`` 嘅預測同零注原因；任何讀取錯誤都變 status=unreadable，唔拋錯、唔當冇賽事。"""
    try:
        return _build(conn, match_date, now or datetime.now(timezone.utc))
    except (sqlite3.Error, ImportError, KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
        return _empty(match_date, "unreadable", f"{type(exc).__name__}: {exc}")


def _build(conn, match_date: str, now: datetime) -> dict:
    from tennis_wc.pricing.families import family_for_market
    from tennis_wc.pricing.props import BETTABLE_TIERS, match_tier
    from tennis_wc.select import featured

    previous_factory = conn.row_factory
    conn.row_factory = sqlite3.Row
    try:
        missing = [t for t in ("matches", "players", "predictions", "prop_tracker") if not _has_table(conn, t)]
        if missing:
            return _empty(match_date, "unreadable", "缺少資料表 " + "、".join(missing))
        matches = conn.execute("""
            SELECT m.id, m.fixture_status, m.start_time_utc, m.player_a_id, m.player_b_id, m.tour,
                   pa.name AS player_a, pb.name AS player_b, t.name AS tournament_name
            FROM matches m
            LEFT JOIN players pa ON pa.id = m.player_a_id
            LEFT JOIN players pb ON pb.id = m.player_b_id
            LEFT JOIN tournaments t ON t.id = m.tournament_id
            WHERE m.match_date = ? AND m.fixture_status IN ('ACTIVE', 'NOT_LISTED') AND m.source_provider != 'mock'
            ORDER BY m.start_time_utc, m.id""", (match_date,)).fetchall()
        latest = {r["match_id"]: r for r in conn.execute("""
            SELECT p.*, pa.name AS player_a FROM predictions p
            JOIN matches m ON m.id = p.match_id
            LEFT JOIN players pa ON pa.id = m.player_a_id
            WHERE m.match_date = ?
              AND p.id = (SELECT MAX(x.id) FROM predictions x WHERE x.match_id = p.match_id)""",
            (match_date,)).fetchall()}
        props: dict[int, list] = {}
        for r in conn.execute("""
            SELECT p.match_id, p.market_key, p.is_value, p.decimal_odds, p.edge, p.ev,
                   p.model_prob_raw, p.blended_prob, p.pricing_evidence_json
            FROM prop_tracker p WHERE p.match_date = ?""", (match_date,)).fetchall():
            props.setdefault(int(r["match_id"]), []).append(r)
        picked = ({int(r[0]) for r in conn.execute(
            "SELECT match_id FROM featured_picks WHERE match_date = ?", (match_date,)).fetchall()}
            if _has_table(conn, "featured_picks") else set())

        gates = {"odds_cap": featured.ODDS_CAP if match_date >= featured.ODDS_CAP_SINCE else None,
                 "disagreement": featured.MAX_DISAGREEMENT if featured.max20_active() else None}
        funnel = {k: 0 for k in ("singles", "main", "priced", "complete", "value",
                                 "under_odds_cap", "within_disagreement", "picked")}
        low = unknown = 0
        predictions = []
        for m in matches:
            # Sportsbet 開波後會落架，所以已過開賽時間嘅 NOT_LISTED 係正常場次；未開波就落架＝撤咗，唔列。
            start = featured._utc(m["start_time_utc"])
            if m["fixture_status"] == "NOT_LISTED" and (start is None or start > now):
                continue
            if _is_doubles(m["tournament_name"], m["player_a"], m["player_b"]):
                continue
            funnel["singles"] += 1
            tier, level = match_tier(conn, int(m["id"]))
            if tier not in BETTABLE_TIERS:
                if tier in ("ITF", "UTR"):
                    low += 1
                else:
                    unknown += 1
                continue
            funnel["main"] += 1
            rows = props.get(int(m["id"]), [])
            ids = (m["player_a_id"], m["player_b_id"])
            complete = [r for r in rows
                        if featured.data_complete(r["pricing_evidence_json"], ids)
                        and (_finite(featured._live_quality(r["pricing_evidence_json"])) or 0.0) >= featured.MIN_DATA_QUALITY]
            value = [r for r in complete
                     if r["is_value"] == 1 and family_for_market(r["market_key"] or "") in featured.FAMILIES
                     and featured.meets_formal_profile(
                         r["market_key"], r["model_prob_raw"], r["blended_prob"], r["decimal_odds"],
                         featured._live_quality(r["pricing_evidence_json"]), r["edge"], r["ev"])]
            capped = [r for r in value if gates["odds_cap"] is None or (_finite(r["decimal_odds"]) or 0) < gates["odds_cap"]]
            near = [r for r in capped if gates["disagreement"] is None or (_finite(r["edge"]) or 0) <= gates["disagreement"]]
            is_picked = int(m["id"]) in picked
            for key, hit in (("priced", rows), ("complete", complete), ("value", value),
                             ("under_odds_cap", capped), ("within_disagreement", near)):
                funnel[key] += int(bool(hit))
            predictions.append({
                "match_id": int(m["id"]), "player_a": m["player_a"], "player_b": m["player_b"],
                "tournament": _event_name(m["tournament_name"]), "tour": m["tour"], "tier": tier, "level": level,
                "tier_label": tier_label(tier, level), "start_time_utc": m["start_time_utc"],
                "picked": is_picked, "data_complete": bool(complete) if rows else None, **_prediction(latest.get(m["id"])),
            })
        # 揀咗嘅注可能係早一輪凍結、而家已經唔再過關；以 featured_picks 實數為準。
        funnel["picked"] = len(picked)
        view = {"match_date": match_date, "status": "ok", "error": None, "notice": PAPER_NOTICE,
                "predictions": predictions, "low_tier_matches": low, "unknown_tier_matches": unknown,
                "funnel": funnel, "gates": gates, "picks": len(picked),
                "analysis_completed": analysis_completed(conn, match_date)}
        # 有冇真係跑過揀注：18:00 預備班只定價，唔揀；嗰陣零注唔可以話「被規則剷走」。
        view["selected"] = bool(picked) or (_has_table(conn, "featured_run_log") and conn.execute(
            "SELECT 1 FROM featured_run_log WHERE match_date = ? LIMIT 1", (match_date,)).fetchone() is not None)
        view["no_pick_reason"] = _reason(funnel, gates, view["selected"])
        view["no_pick_text"] = reason_text(view)
        view["low_tier_text"] = low_tier_text(view)
        return view
    finally:
        conn.row_factory = previous_factory


# ---------------------------------------------------------------- 文字（報告、Telegram 共用）

def _pct(value) -> str:
    return "—" if value is None else f"{value * 100:.1f}%"


def prediction_lines(view: dict) -> list[str]:
    """「今日預測」一段文字；報告同 Telegram 用同一個。"""
    from tennis_wc.select.featured import _sydney_time

    if view.get("status") != "ok":
        return [f"今日預測（{PAPER_NOTICE}）", f"  {view.get('no_pick_text') or '讀唔到資料'}"]
    rows = view.get("predictions") or []
    lines = [f"今日預測（{PAPER_NOTICE}）：主要賽事 {len(rows)} 場"]
    for p in rows:
        head = (f"  {_sydney_time(p['start_time_utc']) if p.get('start_time_utc') else '--:--'}  "
                f"{p.get('player_a') or '?'} vs {p.get('player_b') or '?'}｜{p.get('tournament') or '賽事未明'}（{p['tier_label']}）")
        if p.get("model_probability") is None:
            tail = "未有預測"
        elif not p.get("has_market"):
            tail = f"模型 {p.get('selection_name') or '?'} {_pct(p['model_probability'])}｜未有盤口"
        else:
            edge = p.get("edge")
            tail = (f"模型 {p.get('selection_name') or '?'} {_pct(p['model_probability'])}｜"
                    f"莊家（去水）{_pct(p['market_probability'])}｜差距 "
                    + ("—" if edge is None else f"{edge * 100:+.1f} 百分點"))
        if p.get("model_probability") is not None and p.get("has_market") and p.get("data_complete") is False:
            tail += "｜資料未齊，只供參考"
        lines.append(f"{head}｜{tail}")
    if not rows:
        lines.append(f"  （{'未有賽程資料' if view.get('no_pick_reason') == 'no_fixtures' else '冇主要賽事場次'}）")
    if view.get("low_tier_text"):
        lines.append(f"  {view['low_tier_text']}")
    return lines


def telegram_prediction_lines(view: dict) -> list[str]:
    """Telegram 只出一兩行：逐場表喺 dashboard 同每日報告（大滿貫一日幾十場，逐場列會洗版）。"""
    if view.get("status") != "ok":
        return ["今日預測：讀唔到資料，稍後再睇 dashboard。"]
    rows = view.get("predictions") or []
    if view.get("no_pick_reason") == "no_fixtures":
        return [f"今日預測：未有賽程資料（{PAPER_NOTICE}）"]
    # None = 未開玩法盤（或者五盤三勝，引擎唔做玩法盤），唔係資料未齊。
    states = [p.get("data_complete") for p in rows]
    parts = [f"{label} {n} 場" for label, n in (("資料齊", states.count(True)), ("資料未齊", states.count(False)),
                                                  ("未有玩法盤", states.count(None))) if n]
    lines = [f"今日預測：主要賽事 {len(rows)} 場{'，' if parts else ''}{'、'.join(parts)}（逐場勝率睇 dashboard；{PAPER_NOTICE}）"]
    if view.get("low_tier_text"):
        lines.append(view["low_tier_text"])
    return lines
