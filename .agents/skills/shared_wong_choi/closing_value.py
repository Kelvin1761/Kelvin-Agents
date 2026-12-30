#!/usr/bin/env python3
"""落注價對收市價（I429／K244，全部紙上診斷）：用已封存嘅落注價（`bet_price_seal`）同已有報價比。

**唯讀**：只讀封存檔、NBA market ledger、網球 DB（sqlite `mode=ro`）、AU `odds_history.json`；
唔抓價、唔改揀注、唔改結算、唔判決。`--publish` 先會喺 forward 總板寫一行「紙上診斷」（唔設判決點）。

收市價 = 出單之後、開跑／開賽之前，同一選項同一條線嘅最後一個報價。分開列：
  * ok          有收市價；`clv_pct` = 落注價 ÷ 收市價 − 1；有雙邊價再計 `clv_fair` = 落注價 × 收市去水機率 − 1
  * too_wide    收市價雙邊水位（1/價 + 1/對邊 − 1）大過 MAX_OVERROUND，價唔可信
  * after_start 出單後只有開跑／開賽之後嘅報價（走地價唔當收市）
  * unmatched   出單後冇同選項同線報價（冇再抓價、改咗線、停咗盤），`reason` 寫原因
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

_SKILLS = str(Path(__file__).resolve().parents[1])
if _SKILLS not in sys.path:
    sys.path.append(_SKILLS)
from shared_wong_choi import bet_price_seal  # noqa: E402

MAX_OVERROUND = 0.15     # 預先寫低：雙邊水位超過 15% 當過闊（Sportsbet 球員盤平時約 8–12%）
STATUSES = ("ok", "too_wide", "after_start", "unmatched")


def _t(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.utcoffset() is not None else None


def _num(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 1 else None


def bet_cutoff(seal: dict):
    """實際出單時間（I429）：封存 `sealed_at` 同 NBA `ref.published_at` 揀最後一個可核實（有時區）嘅。
    唔可以用 `quoted_at`：報價之後、出單之前嘅價唔係收市價。兩個都冇 → None（未核實）。"""
    ref = seal.get("ref") if isinstance(seal.get("ref"), dict) else {}
    times = [t for t in (_t(seal.get("sealed_at")), _t(ref.get("published_at"))) if t is not None]
    return max(times) if times else None


def compare(seal: dict, quotes: list[dict], *, max_overround: float = MAX_OVERROUND) -> dict:
    """seal = `bet_price_seal` 一行；quotes = [{quoted_at, line, price, other}]（同一選項，任何線）。
    收市價只計實際出單時間（`bet_cutoff`）之後嘅報價。"""
    bet_time, start = bet_cutoff(seal), _t(seal.get("start"))
    if start is None:
        return {"status": "unmatched", "reason": "封存冇開賽時間"}
    if bet_time is None:
        return {"status": "unmatched", "reason": "封存冇出單時間（未核實）",
                "cutoff_unverified": True, "cutoff_note": "出單時間未核實"}
    later = [q for q in quotes if _t(q.get("quoted_at")) is not None and _t(q["quoted_at"]) > bet_time
             and _num(q.get("price")) is not None]
    if not later:
        return {"status": "unmatched", "reason": "出單後冇再有報價"}
    line = seal.get("line")
    same = [q for q in later if line is None or (q.get("line") is not None and float(q["line"]) == float(line))]
    if not same:
        return {"status": "unmatched", "reason": "出單後只有其他線（改咗線）"}
    pre = [q for q in same if _t(q["quoted_at"]) < start]
    if not pre:
        return {"status": "after_start", "reason": "出單後同線報價全部喺開賽之後"}
    close = max(pre, key=lambda q: _t(q["quoted_at"]))
    price, close_price, other = float(seal["price"]), float(close["price"]), _num(close.get("other"))
    out = {"close_price": close_price, "close_at": close["quoted_at"],
           "minutes_before_start": round((start - _t(close["quoted_at"])).total_seconds() / 60, 1),
           "clv_pct": price / close_price - 1, "two_sided": other is not None}
    if other is not None:
        overround = 1 / close_price + 1 / other - 1
        out["overround"] = overround
        if overround > max_overround:
            return {"status": "too_wide", **out, "reason": f"收市水位 {overround:.1%} 大過 {max_overround:.0%}"}
        fair = (1 / close_price) / (1 / close_price + 1 / other)
        out["clv_fair"] = price * fair - 1
    return {"status": "ok", **out}


def summarize(results: list[dict]) -> dict:
    ok = [r for r in results if r.get("status") == "ok"]
    fair = [r["clv_fair"] for r in ok if "clv_fair" in r]
    lead = [r["minutes_before_start"] for r in ok if not r.get("cutoff_unverified")]
    return {**{s: sum(r.get("status") == s for r in results) for s in STATUSES}, "n": len(results),
            "mean_clv_pct": sum(r["clv_pct"] for r in ok) / len(ok) if ok else None,
            "beat_close": sum(r["clv_pct"] > 0 for r in ok),
            "mean_clv_fair": sum(fair) / len(fair) if fair else None, "two_sided": len(fair),
            "within_10_min": sum(m <= 10 for m in lead),
            "mean_minutes_before_start": sum(lead) / len(lead) if lead else None}


# ---------------------------------------------------------------- 已有報價讀取（全部唯讀）

def nba_quotes(ledger_dir: Path, day: str, seal: dict) -> list[dict]:
    """NBA market ledger 嘅 Sportsbet 雙邊大細盤（`price_source == ou_two_way`）。"""
    from nba.nba_daily_auto.nba_market_ledger import _pre_tip

    ref, side = seal.get("ref") or {}, seal.get("side")
    out = []
    path = Path(ledger_dir) / f"{day}.jsonl"
    if not path.exists():
        return out
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            try:
                row = json.loads(line)
                if (row.get("row_type") != "price_obs" or row.get("price_source") != "ou_two_way"
                        or (row.get("game_tag"), row.get("player"), row.get("market"))
                        != (ref.get("game_tag"), ref.get("player"), ref.get("market"))):
                    continue
                if not _pre_tip(row):
                    continue
                over, under = row["price"], row["complement_price"]
                price, other = (over, under) if side == "over" else (under, over)
                out.append({"quoted_at": row["captured_at"], "line": row.get("ou_line"), "price": price, "other": other})
            except (ValueError, KeyError, TypeError):
                continue
    return out


def _is_handicap(ref: dict) -> bool:
    """讓盤（player_game_handicap／player_first_set_game_handicap／player_set_handicap）：兩邊 line 相反數。"""
    return "handicap" in str(ref.get("market_key") or "")


def _opposite_line(line, handicap: bool):
    if line is None:
        return None
    return -float(line) if handicap else float(line)


def _same_line(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) < 1e-9


def tennis_quotes(db_path: Path, seal: dict) -> list[dict]:
    """網球 DB（mode=ro）：正常同賽前兩張 Sportsbet 報價表。
    對邊 = 同一抓取批次（`raw_response_id`；冇就 provider＋bookmaker＋fetched_at）同盤嘅另一個（唯一）選項：
    讓盤用相反 line（-3.5 對 +3.5），大細／獨贏用同 line。"""
    ref = seal.get("ref") or {}
    handicap = _is_handicap(ref)
    conn = sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True)
    try:
        rows = []
        for table in ("market_odds_snapshots", "preclose_market_odds_snapshots"):
            for name, side, line, odds, fetched, raw_id, provider, bookmaker in conn.execute(
                    f"SELECT selection_name, selection_side, line, odds, fetched_at, raw_response_id, source_provider, bookmaker "
                    f"FROM {table} WHERE match_id = ? AND market_name = ?",
                    (ref.get("match_id"), ref.get("feed_market_name"))).fetchall():
                batch = (table, "raw", raw_id) if raw_id is not None else (table, provider, bookmaker, fetched)
                rows.append((name, side, line, odds, fetched, batch))
    finally:
        conn.close()
    out = []
    for name, side, line, odds, fetched, batch in rows:
        if name != ref.get("feed_selection_name"):
            continue
        want = _opposite_line(line, handicap)
        # 盤數讓盤同一張表會有「A -1.5」同「A +1.5」：對邊一定要係另一位球員
        others = [o for n, sd, ln, o, _f, b in rows if b == batch and n != name and _same_line(ln, want)
                  and not (handicap and sd == side)]
        out.append({"quoted_at": fetched, "line": line, "price": odds,
                    "other": others[0] if len(others) == 1 else None})
    return out


def _au_folder(ref: dict) -> Path:
    """封存時嘅 live 場次目錄；晚更 `archive_meeting` 搬咗去 `<AU_RACING>/Archive/<場次>` 就回落去嗰度。"""
    live = Path(ref["folder"])
    candidates = [live, live.parent / "Archive" / live.name]
    if ref.get("meeting") and ref["meeting"] != live.name:
        candidates.append(live.parent / "Archive" / str(ref["meeting"]))
    for folder in candidates:
        if (folder / "odds_history.json").exists():
            return folder
    return live                      # 全部唔見：照讀 live 路徑，由 caller 報 FileNotFoundError


def _au_field_filter():
    au_dir = str(Path(__file__).resolve().parents[1] / "au_racing" / "au_daily_auto")
    if au_dir not in sys.path:
        sys.path.append(au_dir)      # 放最尾：唔好遮住其他同名模組
    from odds_quality import field_numbers, outside_field  # noqa: PLC0415
    return field_numbers, outside_field


def au_quotes(seal: dict) -> list[dict]:
    """AU 場次 `odds_history.json`（Sportsbet，key 冇時區 = 悉尼）；位賠，冇對邊。
    同 `au_betting.odds_at` 一樣剔走 `odds_quality.outside_field` 錯場快照（2026-11-21 事故）。"""
    from zoneinfo import ZoneInfo
    ref = seal.get("ref") or {}
    folder = _au_folder(ref)
    hist = json.loads((folder / "odds_history.json").read_text(encoding="utf-8"))
    field_numbers, outside_field = _au_field_filter()
    field = field_numbers(folder, ref["race"])
    out = []
    for key, prices in (hist.get(str(ref["race"])) or {}).items():
        if outside_field(prices, field):
            continue
        try:
            when = datetime.fromisoformat(key.split("|")[0])
            when = when if when.tzinfo else when.replace(tzinfo=ZoneInfo("Australia/Sydney"))
            out.append({"quoted_at": when.isoformat(), "line": None,
                        "price": (prices.get(str(ref["number"])) or [None, None])[1], "other": None})
        except (ValueError, TypeError, AttributeError, IndexError):
            continue
    return out


def _nba_availability_folders(day: str) -> list[Path]:
    """Use the same roots as NBA tracking, including runtime and archive."""
    repo = Path(__file__).resolve().parents[3]
    if str(repo) not in sys.path:
        sys.path.append(str(repo))
    backend = str(repo / "Horse_Racing_Dashboard" / "backend")
    if backend not in sys.path:
        sys.path.append(backend)
    from services.nba_tracking import _tracking_roots
    return [folder for root in _tracking_roots(repo)
            for folder in Path(root).glob(f"{day} NBA Analysis*") if folder.is_dir()]


def _nba_availability_notes(day: str, seal: dict) -> list[dict]:
    nba_dir = str(Path(__file__).resolve().parents[1] / "nba" / "nba_daily_auto")
    if nba_dir not in sys.path:
        sys.path.append(nba_dir)
    import nba_featured_availability as availability
    ref = seal.get("ref") or {}
    pick = {"player": ref.get("player"), "market": ref.get("market"),
            "ou_line": seal.get("line"), "side": seal.get("side")}
    notes = []
    for folder in _nba_availability_folders(day):
        entry = availability.read(folder, strict=True).get(ref.get("game_tag"))
        if not availability.matches(entry, pick):
            continue
        checks = list(entry.get("checks") or [])
        if entry.get("withdrawn_at"):
            checks.append({"status": "withdrawn", "at": entry["withdrawn_at"]})
        notes.extend({"kind": c.get("status"), "at": c.get("at"), "reason": "正式盤口紀錄"}
                     for c in checks if c.get("status") in {"withdrawn", "line_moved"})
    return notes


def _tennis_start_conflict(db_path: Path, seal: dict) -> bool:
    """Compare the latest linked event response with the match start (read-only)."""
    tennis_src = str(Path(__file__).resolve().parents[3] / "tennis-wong-choi" / "src")
    if tennis_src not in sys.path:
        sys.path.append(tennis_src)
    from tennis_wc.sources.ingest_odds import _pair_matches, _row_start_time_utc
    from tennis_wc.sources.event_identity import direct_event_response_issue, sportsbet_url_event_id
    match_id = (seal.get("ref") or {}).get("match_id")
    with sqlite3.connect(f"file:{Path(db_path)}?mode=ro", uri=True) as conn:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='raw_api_responses'").fetchone():
            return False
        rows = conn.execute("""SELECT r.response_json, q.fetched_at FROM raw_api_responses r JOIN
            (SELECT raw_response_id, fetched_at FROM market_odds_snapshots WHERE match_id=?
             UNION ALL SELECT raw_response_id, fetched_at FROM preclose_market_odds_snapshots WHERE match_id=?) q
             ON r.id=q.raw_response_id WHERE r.endpoint IN ('/event-odds', '/event-odds-preclose') ORDER BY q.fetched_at DESC""", (match_id, match_id)).fetchall()
        columns = {r[1] for r in conn.execute('PRAGMA table_info(raw_api_responses)')}
        match_columns = {r[1] for r in conn.execute('PRAGMA table_info(matches)')}
        if {'provider_name', 'request_params_json', 'fetched_at'} <= columns and {'player_a_id', 'player_b_id'} <= match_columns:
            match = conn.execute('''SELECT a.name, b.name FROM matches m
                JOIN players a ON a.id=m.player_a_id JOIN players b ON b.id=m.player_b_id
                WHERE m.id=?''', (match_id,)).fetchone()
            if match:
                names = {'player_a_name': match[0], 'player_b_name': match[1]}
                event_ids = set()
                for body, _ in rows:
                    try:
                        payload = json.loads(body)
                        if isinstance(payload, dict) and payload.get('event_id') and _pair_matches(names, payload):
                            event_ids.add(str(payload['event_id']))
                    except (TypeError, ValueError):
                        continue
                if event_ids:
                    candidates = conn.execute('''SELECT response_json, fetched_at, provider_name, request_params_json
                        FROM raw_api_responses WHERE provider_name='sportsbet'
                        AND endpoint IN ('/event-odds', '/event-odds-preclose')
                        AND json_valid(response_json) AND CAST(json_extract(response_json, '$.event_id') AS TEXT) IN (%s)'''
                        % ','.join('?' for _ in event_ids), tuple(event_ids)).fetchall()
                    for body, fetched, provider, request in candidates:
                        try:
                            payload, params = json.loads(body), json.loads(request)
                            if (_pair_matches(names, payload) and isinstance(params, dict)
                                    and sportsbet_url_event_id(provider, params.get('event_id'))
                                    and not direct_event_response_issue(provider, params.get('event_id'), payload)):
                                rows.append((body, fetched))
                        except (TypeError, ValueError):
                            continue
                    rows.sort(key=lambda row: row[1] or '', reverse=True)
    for body, _ in rows:
        try:
            payload = json.loads(body)
            event_start = _t(_row_start_time_utc(payload)) if isinstance(payload, dict) else None
        except (TypeError, ValueError):
            continue
        if event_start:
            return abs((event_start - _t(seal["start"])).total_seconds()) > 120
    return False


def evaluate(domain: str, day: str, *, nba_ledger: Path | None = None, tennis_db: Path | None = None,
             root: Path | None = None) -> dict:
    seals, notes = bet_price_seal.load(domain, day, root=root)
    noted = {}
    for n in notes:
        noted.setdefault(n["bet_id"], []).append(n)
    results = {}
    for bet_id, seal in seals.items():
        official_notes = []
        try:
            if domain == "nba":
                quotes = nba_quotes(nba_ledger, day, seal)
                official_notes = _nba_availability_notes(day, seal)
            elif domain == "tennis":
                conn = sqlite3.connect(f"file:{Path(tennis_db)}?mode=ro", uri=True)
                try:
                    match = conn.execute("SELECT start_time_utc FROM matches WHERE id = ?",
                                         ((seal.get("ref") or {}).get("match_id"),)).fetchone()
                finally:
                    conn.close()
                if not match or _t(match[0]) is None:
                    raise ValueError("賽事最新開賽時間缺失")
                seal = {**seal, "start": match[0]}
                quotes = tennis_quotes(tennis_db, seal)
            elif domain == "au":
                quotes = au_quotes(seal)
            else:
                raise ValueError(f"{domain} 未有報價讀取")
            result = compare(seal, quotes)
            if domain == "nba" and result["status"] in {"ok", "too_wide"}:
                import nba_featured_clv
                ref = seal.get("ref") or {}
                pick = {"game_tag": ref.get("game_tag"), "player": ref.get("player"),
                        "market": ref.get("market"), "ou_line": seal.get("line"),
                        "side": seal.get("side"), "start_time_utc": seal.get("start"),
                        "published_at": bet_cutoff(seal).isoformat(), "p_fair": 0.5}
                day_quotes = nba_featured_clv.day_quotes(Path(nba_ledger) / f"{day}.jsonl")
                # Old ledgers without tip_off cannot establish a batch; retain existing behaviour.
                if day_quotes and nba_featured_clv.clv_for(pick, day_quotes, seal["start"])["status"] != "same_line":
                    result = {"status": "unmatched", "reason": "最新有效抓價批次冇原線"}
            if domain == "tennis" and _tennis_start_conflict(tennis_db, seal):
                result["cutoff_unverified"] = True
                result["cutoff_note"] = "截點未核實"
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            result = {"status": "unmatched", "reason": f"報價讀唔到（{type(exc).__name__}: {exc}）"}
        relevant = [n for n in noted.get(bet_id, []) + (official_notes if domain == "nba" and "official_notes" in locals() else []) if n.get("kind") in {"withdrawn", "line_moved"}
                    and _t(n.get("at")) is not None and _t(seal.get("start")) is not None
                    and _t(n["at"]) < _t(seal["start"])
                    and _t(n["at"]) > (_t(result.get("close_at")) or _t(seal.get("quoted_at")))]
        if domain == "nba" and relevant:
            last = max(relevant, key=lambda n: _t(n["at"]))
            result = {"status": "unmatched", "reason": f"{last['kind']}：{last['reason']}"}
        elif result["status"] == "unmatched" and noted.get(bet_id):
            last = noted[bet_id][-1]
            result["reason"] += f"；{last['kind']}：{last['reason']}"
        results[bet_id] = result
    return {"domain": domain, "day": day, "results": results, "summary": summarize(list(results.values()))}


def board_row(domain: str, summary: dict) -> dict:
    """總板一行：只係紙上診斷，冇判決點、唔會觸發夠數通知。"""
    from shared_wong_choi import forward_board
    pct = "—" if summary["mean_clv_pct"] is None else f"{summary['mean_clv_pct']:+.1%}"
    note = (f"有收市價 {summary['ok']}｜過闊 {summary['too_wide']}｜開賽後 {summary['after_start']}｜"
            f"配對唔到 {summary['unmatched']}｜平均對收市 {pct}｜開賽前 10 分鐘內 {summary['within_10_min']}")
    return forward_board.row(f"clv_diag:{domain}", "落注價對收市價（紙上診斷・唔判決）", "I429/K244",
                             count=summary["ok"], minimum=None, unit="注有收市價", status="collecting", note=note)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--domain", required=True, choices=("au", "nba", "tennis"))
    parser.add_argument("--day", required=True)
    parser.add_argument("--nba-ledger", type=Path, help="NBA market ledger 目錄（<ledger_root>/ledger）")
    parser.add_argument("--tennis-db", type=Path, help="網球 DB（只讀開）")
    parser.add_argument("--publish", action="store_true", help="喺 forward 總板寫紙上診斷一行")
    args = parser.parse_args(argv)
    report = evaluate(args.domain, args.day, nba_ledger=args.nba_ledger, tennis_db=args.tennis_db)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    if args.publish:
        from shared_wong_choi import forward_board
        forward_board.replace_rows(args.domain, "clv_diag:", [board_row(args.domain, report["summary"])])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
