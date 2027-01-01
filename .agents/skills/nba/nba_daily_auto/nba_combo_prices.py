#!/usr/bin/env python3
"""NBA 合併盤（PRA／PR／PA／RA）純記錄：獨立細腳本，唔入主 ledger、唔影響任何正式流程。

只讀用 claw_sportsbet_odds 嘅攞事件／分頁 helper；只收未開波兼非滾球場次；
append 去 <NBA 帳本根>/combo/<日>.jsonl。攞唔到、冇匹配分頁、預算用盡都寫一行
reason 兼印警告；退出碼永遠係 0。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "nba_data_extractor" / "scripts"))

BUDGET_S = 75   # 抓取時限；父程序 90 秒先殺，留 15 秒畀已收資料落盤
REQUEST_S = 5  # claw._group_json 自己嘅 timeout；剩餘預算唔夠一個請求就停
STAT = r"(?:Pts|Points|Reb|Rebounds|Ast|Assists)"
MARKET = re.compile(rf"(.+?)\s*-\s*(Alt\s+)?({STAT}(?:\s*\+\s*{STAT}){{1,2}})", re.I)
# 「To Record 25+ Pts + Reb」：里程碑單邊盤，球員名喺選項度
MILESTONE = re.compile(rf"To Record (\d+)\+ ({STAT}(?:\s*\+\s*{STAT}){{1,2}})", re.I)
# 2027-01-02 真實分頁名：「Player Points, Rebounds and Assists Markets」等四個
GROUP = re.compile(rf"Player {STAT}(?:(?:, | and | ?\+ ?){STAT}){{1,2}}(?: Markets)?", re.I)
TOKENS = {"pts": "pts", "points": "pts", "reb": "reb", "rebounds": "reb", "ast": "ast", "assists": "ast"}
KEYS = {("pts", "reb", "ast"): "pra", ("pts", "reb"): "pr", ("pts", "ast"): "pa", ("reb", "ast"): "ra"}
HALF = re.compile(r"\+?(\d+\.5)0*")


class BudgetExhausted(BaseException):
    """總時限到；BaseException 先唔會俾逐場嘅 except Exception 食咗。"""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stat_key(text):
    stats = [TOKENS[t.lower()] for t in re.split(r"\s*\+\s*", text)]
    if len(set(stats)) != len(stats):
        return None
    return KEYS.get(tuple(s for s in ("pts", "reb", "ast") if s in stats))


def parse_market(name):
    """-> (kind, 球員或 None, 'pra'|'pr'|'pa'|'ra', 里程碑線或 None)；半場／節數等一律 None。"""
    name = name.strip() if isinstance(name, str) else ""
    match = MILESTONE.fullmatch(name)
    if match:
        key = _stat_key(match.group(2))
        return ("milestone", None, key, int(match.group(1)) - 0.5) if key else None
    match = MARKET.fullmatch(name)
    if not match or "+" in match.group(1) or re.search(r"\b(?:half|quarter|qtr|1st|2nd|3rd|4th)\b", name, re.I):
        return None
    key = _stat_key(match.group(3))
    return ("alt" if match.group(2) else "main", match.group(1).strip(), key, None) if key else None


def _bad(extractor, entity, **ids):
    """隱藏／停盤／滾球，或者寫明屬於另一場、另一個盤 → 唔收。"""
    return (extractor._unavailable(entity) or entity.get("bettingStatus", "PRICED") != "PRICED"
            or any(value is not None and str(entity.get(key, value)) != str(value) for key, value in ids.items()))


def parse_price(selection):
    price = selection.get("price") if isinstance(selection.get("price"), dict) else {}
    win = price.get("winPrice", selection.get("winPrice"))
    if price.get("winPriceNum") is not None and price.get("winPriceDen") is not None:
        win = {"num": price["winPriceNum"], "den": price["winPriceDen"]}
    if isinstance(win, dict):
        num, den = win.get("num"), win.get("den")
        ok = all(type(x) in (int, float) and math.isfinite(x) and x > 0 for x in (num, den))
        win = round(1 + num / den, 2) if ok else None
    return float(win) if type(win) in (int, float) and math.isfinite(win) and win > 1 else None


def parse_selection(selection, player):
    """-> (side, line, odds) 或 None（壞資料只跳過呢個選項）。"""
    if not isinstance(selection, dict):
        return None
    match = re.fullmatch(r"(?:(.+?)\s+)?(Over|Under)(?:\s+\+?(\d+\.5)0*)?", str(selection.get("name") or "").strip())
    if not match or (match.group(1) and match.group(1).strip().lower() != player.lower()):
        return None
    price = selection.get("price") if isinstance(selection.get("price"), dict) else {}
    line = match.group(3)
    for obj in (selection, price):
        value = obj.get("unformattedHandicap", obj.get("handicap"))
        value = (value.get("display") or value.get("value")) if isinstance(value, dict) else value
        hit = HALF.fullmatch(str(value).strip()) if line is None and value is not None else None
        line = hit.group(1) if hit else line
    win = parse_price(selection)
    return (match.group(2).lower(), float(line), win) if line is not None and win is not None else None


def collect(day, extractor, rows=None, *, budget_s=BUDGET_S, clock=time.monotonic):
    """將價錢行同 reason 行逐行加入 rows（中途逾時都保留已收嘅），並回傳 rows。唔寫檔。"""
    deadline = clock() + budget_s
    rows = [] if rows is None else rows

    def reason(game, why, **extra):
        print(f"⚠️ NBA 合併盤 {game or day}: {why}", file=sys.stderr)
        rows.append({"row_type": "combo_reason", "date": day, "game": game, "reason": why,
                     "recorded_at": _now().isoformat(), **extra})

    matches = extractor.fetch_daily_matches()
    if not matches:
        reason(None, "no_events")
    for match in matches:
        game = match.get("tag") or match.get("game_name")
        event_id = match.get("event_id")
        tip = extractor._parse_event_datetime(match.get("event_start_time"))
        if match.get("event_local_date") != day or tip is None:
            reason(game, "no_tip_or_wrong_day")
            continue
        base = f"{extractor.competition_api.rsplit('/', 1)[0]}/Events/{event_id}"
        try:
            if _now() >= tip:
                reason(game, "started")
                continue
            if deadline - clock() < REQUEST_S:
                reason(game, "budget_exhausted")
                continue
            card = extractor._group_json(f"{base}/SportCard?displayWinnersPriceMkt=true"
                                         "&includeLiveMarketGroupings=false&includeCollection=true")
            event = card.get("event") if isinstance(card.get("event"), dict) else card
            if str(event.get("id", event_id)) != str(event_id):
                reason(game, "wrong_event")
                continue
            if (_bad(extractor, card) or extractor._unavailable(event)
                    or event.get("bettingStatus", card.get("bettingStatus")) != "PRICED"
                    or event.get("statusCode", card.get("statusCode")) != "A" or _now() >= tip):
                reason(game, "live_or_unpriced")
                continue
            groups = sorted({str(g.get("id") or g.get("marketGroupingId"))
                             for g in card.get("marketGrouping", event.get("marketGrouping")) or []
                             if isinstance(g, dict) and isinstance(g.get("name"), str)
                             and GROUP.fullmatch(g["name"].strip()) and not extractor._unavailable(g)})
            groups = [g for g in groups if g.isdigit()]
            if not groups:
                reason(game, "no_combo_tab")
                continue
        except Exception as exc:  # noqa: BLE001 - record-only
            reason(game, "sportcard_failed", error=f"{type(exc).__name__}: {exc}")
            continue
        for group_id in groups:
            if deadline - clock() < REQUEST_S:
                reason(game, "budget_exhausted", group=group_id)
                break
            try:
                body = extractor._group_json(f"{base}/MarketGroupings/{group_id}/Markets")
                read_at = _now()
                if read_at >= tip:
                    reason(game, "started", group=group_id)
                    break
                outer = [b for b in (body, body.get("event")) if isinstance(b, dict)] if isinstance(body, dict) else []
                if any(_bad(extractor, b, eventId=event_id) for b in outer):
                    reason(game, "live_or_unpriced", group=group_id)
                    continue
                markets = body.get("markets") if isinstance(body, dict) else body
                found = 0
                for market in markets if isinstance(markets, list) else []:
                    ident = parse_market(market.get("name")) if isinstance(market, dict) else None
                    if not ident or _bad(extractor, market, eventId=event_id):
                        continue
                    for selection in market.get("selections") or []:
                        if not isinstance(selection, dict) or _bad(extractor, selection, eventId=event_id, marketId=market.get("id")):
                            continue
                        kind, player, key, milestone = ident
                        if kind == "milestone":
                            player, win = str(selection.get("name") or "").strip(), parse_price(selection)
                            parsed = ("over", milestone, win) if player and win else None
                        else:
                            parsed = parse_selection(selection, player)
                        if parsed:
                            found += 1
                            rows.append({"row_type": "combo_price", "date": day, "game": game, "event_id": event_id,
                                         "player": player, "market": key, "kind": kind, "line": parsed[1], "side": parsed[0],
                                         "odds": parsed[2], "read_at": read_at.isoformat(),
                                         "tip_off": tip.isoformat(), "source": f"group:{group_id}"})
                if not found:
                    reason(game, "no_combo_price", group=group_id)
            except Exception as exc:  # noqa: BLE001 - record-only
                reason(game, "tab_failed", group=group_id, error=f"{type(exc).__name__}: {exc}")
    return rows


def append(root: Path, day: str, rows) -> Path:
    path = Path(root) / "combo" / f"{day}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as raw:   # 上次中斷留低半行：先補換行，唔好連新紀錄一齊整壞
        if raw.tell() and raw.seek(-1, os.SEEK_END) is not None and raw.read(1) != b"\n":
            raw.write(b"\n")
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, help="悉尼日 YYYY-MM-DD")
    day = parser.parse_args(argv).date
    try:
        datetime.strptime(day, "%Y-%m-%d")
        import nba_market_ledger
        root = nba_market_ledger.ledger_root()
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️ NBA 合併盤：搵唔到帳本根或日期錯（{type(exc).__name__}: {exc}），冇記錄", file=sys.stderr)
        return 0
    rows = []

    def expired(*_):
        raise BudgetExhausted(f"{BUDGET_S} 秒總時限")

    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, BUDGET_S)
    try:
        import claw_sportsbet_odds as claw
        collect(day, claw.SportsbetNBAExtractor(target_date=day), rows)
    except (Exception, SystemExit, BudgetExhausted) as exc:  # noqa: BLE001 - claw 缺套件會 sys.exit(1)
        why = "budget_exhausted" if isinstance(exc, BudgetExhausted) else "fetch_failed"
        print(f"⚠️ NBA 合併盤未攞齊（{why}）: {type(exc).__name__}: {exc}", file=sys.stderr)
        rows.append({"row_type": "combo_reason", "date": day, "game": None, "reason": why,
                     "error": f"{type(exc).__name__}: {exc}", "recorded_at": _now().isoformat()})
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    try:
        path = append(root, day, rows)
        print(f"NBA 合併盤純記錄：{sum(r['row_type'] == 'combo_price' for r in rows)} 行價、"
              f"{sum(r['row_type'] == 'combo_reason' for r in rows)} 行 reason → {path}")
    except Exception as exc:  # noqa: BLE001
        print(f"⚠️ NBA 合併盤寫檔失敗: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
