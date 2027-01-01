#!/usr/bin/env python3
"""Daily + cumulative ROI of the published NBA SGM combos, by combo type.

Reads only the append-only market ledger (``sgm_obs`` / ``sgm_price_obs`` /
``settlement``); it never changes a projection, pick or combo.

Combo type = the report slot (``combo_id``): 1 穩膽, 2 價值膽, 3 高倍率, X Value Bomb.
(``combo_risk_tier`` BANKER/VALUE is an EV band, not the slot, so it is not used.)

Staking: flat 1 unit per combo.  A combo wins when every leg hits, loses on any
miss, is ``pending`` while any leg is unsettled, and is ``void`` (stake back,
excluded from ROI) when any leg is void/DNP — the bookmaker would reprice, so
the profit is unknowable.

Two prices are reported side by side and never mixed:
  * ``sgm`` — Sportsbet's own SGM quote taken pre-tip (what you could actually bet);
  * ``product`` — product of leg prices, which ignores correlation and, on
    observed quotes, overstates the payout.
Snapshots taken at/after tip-off (``post_tip`` / ``late_write``) are flagged
``clean=False`` and reported separately.  ROI on small n is not evidence of edge.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable, Mapping

NBA_SKILL = Path(__file__).resolve().parents[1]
if str(NBA_SKILL) not in sys.path:
    sys.path.insert(0, str(NBA_SKILL))

import nba_market_ledger as ledger
from nba_game_void import combo_outcome
from nba_engine.slips.payout import profit as slip_profit

COMBO_LABELS = {"1": "穩膽", "2": "價值膽", "3": "高倍率", "X": "Value Bomb"}
LABEL_ORDER = ("1", "2", "3", "X")


def _leg_key(game_tag: Any, leg: Mapping[str, Any]) -> tuple:
    line = leg.get("line")
    return (game_tag, leg.get("player"), leg.get("market"),
            float(line) if line is not None else None, leg.get("side") or "over")


def _clean(row: Mapping[str, Any]) -> bool:
    return not (row.get("post_tip") or row.get("late_write") or row.get("tip_unknown"))


def _price(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 1.0 else None


def _combo_rows(rows: list[dict], view: str = "latest") -> list[dict]:
    """One sgm_obs row per (game, combo): the latest clean published snapshot, else latest.

    view="bet" keeps only the 21:00 production publication the user actually bets.
    """
    exclusions = ledger.no_prediction_exclusions(rows)
    best: dict[tuple, dict] = {}
    for row in rows:
        if row.get("row_type") != "sgm_obs" or row.get("snapshot_role") == "warmup":
            continue
        if view == "bet" and row.get("snapshot_role") != ledger.BET_ROLE:
            continue
        if ledger._excluded(row, exclusions):
            continue
        key = (row.get("game_tag"), str(row.get("combo_id")))
        rank = (_clean(row), str(row.get("snapshot_created_at") or ""),
                ledger.ROLE_PRIORITY.get(str(row.get("snapshot_role")), 0))
        if key not in best or rank > best[key][0]:
            best[key] = (rank, row)
    return [item[1] for item in best.values()]


def _sgm_price(rows: list[dict], combo: Mapping[str, Any]) -> float | None:
    """Latest clean Sportsbet SGM quote for this very snapshot/combo, else None."""
    # New reports select against this frozen quote. A later observation must
    # never rewrite the price used for the published recommendation.
    quote = combo.get("sgm_quote") or {}
    if combo.get("sportsbet_sgm_status") == "ok" and quote.get("status") == "ok":
        from nba_sgm_quote import legs_identity
        if (quote.get("legs_sha256") == legs_identity(combo.get("legs") or [])
                and _price(quote.get("decimal_odds")) == _price(combo.get("sportsbet_sgm_price"))):
            return _price(quote.get("decimal_odds"))
    quotes = [
        r for r in rows
        if r.get("row_type") == "sgm_price_obs" and r.get("status") == "ok"
        and r.get("snapshot_id") == combo.get("snapshot_id")
        and r.get("game_tag") == combo.get("game_tag")
        and str(r.get("combo_id")) == str(combo.get("combo_id"))
        and _clean(r) and _price(r.get("sportsbet_sgm_price"))
    ]
    if not quotes:
        return None
    return _price(max(quotes, key=lambda r: str(r.get("captured_at") or "")).get("sportsbet_sgm_price"))


def settle_combos(rows: list[dict], view: str = "latest") -> list[dict]:
    outcomes: dict[tuple, str] = {}
    for row in rows:
        if row.get("row_type") == "settlement":
            outcomes.setdefault(_leg_key(row.get("game_tag"), row), str(row.get("outcome")))
    out = []
    for combo in _combo_rows(rows, view):
        results = [outcomes.get(_leg_key(combo.get("game_tag"), leg), "unresolved")
                   for leg in combo.get("legs") or []]
        if not results:
            continue
        state = combo_outcome(results)
        out.append({
            "target_date": combo.get("target_date"), "game_tag": combo.get("game_tag"),
            "combo_id": str(combo.get("combo_id")),
            "label": COMBO_LABELS.get(str(combo.get("combo_id")), str(combo.get("combo_id"))),
            "legs": len(results), "legs_hit": sum(r == "hit" for r in results),
            "state": state, "clean": _clean(combo),
            "product_price": _price(combo.get("product_of_leg_prices")),
            "sgm_price": _sgm_price(rows, combo),
            "model_joint_prob": combo.get("sim_joint_prob") or combo.get("adjusted_joint_prob"),
        })
    return out


def _bucket(items: Iterable[dict]) -> dict:
    items = list(items)
    decided = [i for i in items if i["state"] in ("win", "loss")]
    wins = sum(i["state"] == "win" for i in decided)
    result = {
        "combos": len(items), "settled": len(decided), "wins": wins,
        "pending": sum(i["state"] == "pending" for i in items),
        "void": sum(i["state"] == "void" for i in items),
        "hit_rate": round(wins / len(decided), 4) if decided else None,
        "avg_legs_hit_fraction": (round(sum(i["legs_hit"] / i["legs"] for i in decided) / len(decided), 4)
                                  if decided else None),
    }
    for basis, field in (("sgm", "sgm_price"), ("product", "product_price")):
        priced = [i for i in decided if i[field]]
        profit = sum(float(slip_profit(i["state"], i[field])) for i in priced)
        result[basis] = {
            "n": len(priced), "wins": sum(i["state"] == "win" for i in priced),
            "profit_units": round(profit, 3),
            "roi": round(profit / len(priced), 4) if priced else None,
        }
    return result


def summarise(combos: list[dict]) -> dict:
    by_type = {cid: _bucket(c for c in combos if c["combo_id"] == cid) for cid in LABEL_ORDER
               if any(c["combo_id"] == cid for c in combos)}
    return {
        "total": _bucket(combos),
        "total_clean": _bucket(c for c in combos if c["clean"]),
        "by_type": by_type,
        "by_type_clean": {cid: _bucket(c for c in combos if c["combo_id"] == cid and c["clean"])
                          for cid in by_type},
    }


def daily(target_date: str, root: Path | None = None) -> dict:
    root = root or ledger.ledger_root()
    rows = ledger.read_rows(root, target_date)
    combos = settle_combos(rows)
    bet = settle_combos(rows, "bet")
    return {"target_date": target_date, **summarise(combos), "rows": combos,
            "bet_version": {**summarise(bet), "rows": bet}}


def cumulative(root: Path | None = None, until: str | None = None) -> dict:
    root = root or ledger.ledger_root()
    combos: list[dict] = []
    bet: list[dict] = []
    dates = ledger._iter_dates(None, until, root)
    for date in dates:
        rows = ledger.read_rows(root, date)
        combos.extend(settle_combos(rows))
        bet.extend(settle_combos(rows, "bet"))
    return {"dates": dates, **summarise(combos), "rows": combos,
            "bet_version": {**summarise(bet), "rows": bet}}


def write_reports(target_date: str, root: Path | None = None) -> dict:
    root = root or ledger.ledger_root()
    day, total = daily(target_date, root), cumulative(root, until=target_date)
    out = root / "reports"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"combo_roi_{target_date}.json").write_text(
        json.dumps(day, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "combo_roi_cumulative.json").write_text(
        json.dumps(total, ensure_ascii=False, indent=2), encoding="utf-8")
    shadow = banker_shadow(target_date, root)
    shadow["bet_version"] = banker_shadow(target_date, root, version="bet")
    (out / "banker_shadow_latest.json").write_text(json.dumps(shadow, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"daily": day, "cumulative": total, "banker_shadow": shadow}


def bet_tracking_lines(tracking: Mapping[str, Any], target_date: str) -> list[str]:
    """Telegram ROI = the dashboard's own tracking records (2026-10-27).

    One record per game: the first verified publication (the 21:00 version the user
    bets), formal 穩膽 or the steady banker candidate, $1 flat. Research shadows and
    retired combo types stay in the report files only, so the message can never
    disagree with the dashboard.
    """
    records = list(tracking.get("records") or [])

    def summary(rows):
        settled = [r for r in rows if r.get("state") in ("won", "lost")]
        wins = sum(r["state"] == "won" for r in settled)
        profit = sum(float(r.get("profit") or 0) for r in settled)
        return (len(settled), wins, profit, sum(r.get("state") == "pending" for r in rows),
                sum(r.get("state") == "unpriced" for r in rows))

    lines = ["📊 落注追蹤（同 dashboard 一樣：每場第一個發佈、即 21:00 版本嘅穩膽；每注 $1）"]
    for title, rows in (("今日", [r for r in records if r.get("day") == target_date]),
                        (f"累計（由 {tracking.get('inception_date')} 起）", records)):
        n, wins, profit, pending, unpriced = summary(rows)
        extra = (f"｜待結算 {pending}" if pending else "") + (f"｜void／冇賽前真價 {unpriced}" if unpriced else "")
        if not n:
            lines.append(f"{title}：未有已結算注{extra}")
            continue
        lines.append(f"{title}：{wins}/{n} 中｜盈虧 {profit:+.2f}u｜ROI {profit / n * 100:+.0f}%{extra}")
    lines.append("樣本細，唔等於有 edge；研究影子同已停用組合嘅 ROI 只保留喺 reports 檔案。")
    return lines


def require_board_coverage(tracking: Mapping[str, Any], day: str, *, cutoff: str | None = None) -> None:
    """Do not turn a missing publication or settlement into a day of zero bets.

    發佈讀取同補位失敗會漏注，預設任何歷史日都要擋；限定截止日重建可指定 cutoff。收盤作廢檔
    （`publication_read_warning:<日>:availability`）唔喺度判：要另外叫
    `require_featured_availability`（postgame 同 `post_review_sports.recover_nba_day` 都叫）。"""
    def in_scope(w: Any) -> bool:
        parts = str(w).split(":", 2)
        if cutoff is None or len(parts) < 3:
            return True
        try:
            warning_day = date.fromisoformat(parts[1])
            return warning_day.isoformat() != parts[1] or warning_day <= date.fromisoformat(cutoff)
        except ValueError:
            return True

    if (tracking.get("target_date") is not None or tracking.get("status") != "valid"
            or not isinstance(tracking.get("records"), list)
            or not isinstance(tracking.get("featured_records"), list)
            or day not in (tracking.get("covered_dates") or [])
            or any(str(w).split(":", 1)[0] in {"settlement_unavailable", "publication_unavailable"}
                   or (str(w).split(":", 1)[0] == "featured_backfill_unavailable" and in_scope(w))
                   or (str(w).startswith("publication_read_warning:")
                       and not str(w).endswith(":availability") and in_scope(w))
                   for w in (tracking.get("warnings") or []))):
        raise ValueError("NBA tracking coverage incomplete, preserve ROI board")


def require_featured_availability(tracking: Mapping[str, Any], day: str | None = None) -> None:
    """收盤作廢檔讀唔到，或者對過盤但檔唔見咗：已作廢嘅精選會靜靜變返計數，唔准照寫，保留上次結果。

    `day` 有值 = 只睇嗰日（單日覆盤，唔畀無關舊日拖冧）；`None` = 全部歷史（寫累計板用）。"""
    def hit(warning: str) -> bool:
        if not (warning.startswith("publication_read_warning:") and warning.endswith(":availability")):
            return False
        return day is None or warning == f"publication_read_warning:{day}:availability"
    if any(hit(str(w)) for w in tracking.get("warnings") or []):
        raise OSError("featured availability state unavailable")


def tracking_days(tracking: Mapping[str, Any]) -> dict[str, dict]:
    """Dashboard tracking records → per-day rows for the unified ROI board
    (``wongchoi_roi``): settled bets (won/lost), hits, $1 stake each, profit.
    Pending / unpriced / void records are not bets yet, exactly as in
    ``bet_tracking_lines``."""
    days: dict[str, dict] = {}
    for r in tracking.get("records") or []:
        if r.get("state") not in ("won", "lost") or not r.get("day"):
            continue
        row = days.setdefault(str(r["day"]), {"bets": 0, "hits": 0, "stake": 0.0, "pnl": 0.0})
        row["bets"] += 1
        row["hits"] += r["state"] == "won"
        row["stake"] += 1.0
        row["pnl"] += float(r.get("profit") or 0)
    return days


def _roi(b: Mapping[str, Any], basis: str) -> str:
    x = b.get(basis) or {}
    if x.get("roi") is None:
        return "N/A"
    return f"{x['roi'] * 100:+.0f}%（{x['profit_units']:+.2f}u／{x['n']}注）"


def _line(name: str, b: Mapping[str, Any]) -> str:
    if not b.get("settled"):
        pend = f"｜待結算 {b['pending']}" if b.get("pending") else ""
        return f"{name}：未有已結算組合{pend}"
    return (f"{name}：{b['wins']}/{b['settled']} 中｜ROI（Sportsbet SGM 價）{_roi(b, 'sgm')}"
            f"｜ROI（單腿價相乘）{_roi(b, 'product')}")


def message_lines(reports: Mapping[str, Any]) -> list[str]:
    lines = ["📊 組合 ROI（每注 1u；樣本細，唔等於有 edge）"]
    if all("bet_version" in reports[s] for s in ("daily", "cumulative")):
        lines.append("🎯 21:00 落注版本：")
        for scope, title in (("daily", "今日"), ("cumulative", "累計")):
            lines.append("  " + _line(f"{title}合共", reports[scope]["bet_version"]["total"]))
        lines.append("🔄 最新版本（包括朝早刷新）：")
    for scope, title in (("daily", "今日"), ("cumulative", "累計")):
        data = reports[scope]
        lines.append(_line(f"{title}合共", data["total"]))
        for cid in LABEL_ORDER:
            if cid in data["by_type"]:
                lines.append("  " + _line(COMBO_LABELS[cid], data["by_type"][cid]))
    unclean = reports["cumulative"]["total"]["combos"] - reports["cumulative"]["total_clean"]["combos"]
    if unclean:
        lines.append(f"⚠️ 累計入面 {unclean} 個組合嚟自開賽後快照（唔係賽前價），ROI 只供參考。")
    lines.append("SGM 價未必每注都有；冇賽前 SGM 價嘅組合唔計入「Sportsbet SGM 價」一欄。")
    shadow = reports.get("banker_shadow")
    if shadow:
        lines.append(f"🧪 穩膽 EV 影子比較：{shadow['opportunity_days']} 日；未驗證盈利，唔計正式 ROI。")
        for arm, summary in shadow['arms'].items():
            lines.append(f"  {arm}：真價已結算 {summary['sgm']['n']} 注，ROI {_roi(summary, 'sgm')}。")
    return lines


def banker_shadow(until: str, root: Path | None = None, *, model_id: str | None = None,
                  version: str = "latest") -> dict:
    """Forward research only; reuse settlement/real-price ROI without adding BETs."""
    import random
    if model_id is None:
        from nba_reliability import current_model_id
        model_id = current_model_id()
    root = root or ledger.ledger_root()
    arms = ('B0', 'B1', 'B2')
    items, opportunities, incomplete = [], [], 0
    for day in ledger._iter_dates(None, until, root):
        rows = ledger.read_rows(root, day)
        exclusions = ledger.no_prediction_exclusions(rows)
        rows = [r for r in rows if not ledger._excluded(r, exclusions) and r.get('season_phase') != 'PRESEASON']
        models = defaultdict(list)
        for row in rows:
            if row.get('row_type') == 'model_obs':
                models[row.get('game_tag')].append(row)
        chosen = {}
        for tag, observations in models.items():
            if version == "bet":
                # Shadow's historical bet view uses the latest production retry.
                snap = ledger._choose_snapshot([r for r in observations if r.get("snapshot_role") == ledger.BET_ROLE])
            else:
                snap = ledger._choose_view_snapshot(observations, version)
            current = [r for r in observations if snap and r.get('snapshot_id') == snap]
            if current and model_id and all(ledger.probability_model_id(r) == model_id for r in current):
                chosen[tag] = snap
        experiments = defaultdict(dict)
        for row in rows:
            if (row.get('row_type') == 'banker_shadow_obs' and row.get('version') == 'banker-ev-shadow-v1'
                    and row.get('snapshot_id') == chosen.get(row.get('game_tag'))
                    and row.get('probability_model_id') == model_id and ledger._pre_tip(row)):
                experiments[row['game_tag']][row['arm']] = row
        view = [r for r in rows if r.get('row_type') == 'settlement']
        for tag, found in experiments.items():
            if set(found) != set(arms):
                incomplete += 1
                continue
            opportunities.append((day, tag))
            for arm, row in found.items():
                if row.get('eligible'):
                    view.append(dict(row, row_type='sgm_obs', combo_id=arm))
        items.extend(settle_combos(view))
    clean = [r for r in items if r['clean']]
    by_arm = {arm: _bucket(r for r in clean if r['combo_id'] == arm) for arm in arms}
    daily_returns = {arm: defaultdict(lambda: [0.0, 0]) for arm in arms}
    for item in clean:
        if item['state'] in ('win', 'loss') and item['sgm_price']:
            values = daily_returns[item['combo_id']][item['target_date']]
            values[0] += float(slip_profit(item['state'], item['sgm_price']))
            values[1] += 1
    days = sorted({day for day, _ in opportunities})
    def interval(left, right=None):
        if (sum(daily_returns[left][d][1] > 0 for d in days) < 2
                or (right and sum(daily_returns[right][d][1] > 0 for d in days) < 2)):
            return None
        rng, values = random.Random(24), []
        for _ in range(2000):
            sampled = rng.choices(days, k=len(days))
            def roi(arm):
                profit = sum(daily_returns[arm][d][0] for d in sampled)
                stakes = sum(daily_returns[arm][d][1] for d in sampled)
                return profit/stakes if stakes else None
            a = roi(left)
            b = roi(right) if right else 0
            if a is not None and b is not None:
                values.append(a-b)
        if not values:
            return None
        values.sort()
        return [round(values[int(.025*(len(values)-1))], 4), round(values[int(.975*(len(values)-1))], 4)]
    for arm, bucket in by_arm.items():
        bucket['sgm_roi_ci95'] = interval(arm)
        running, peak, drawdown = 0.0, 0.0, 0.0
        for day in days:
            running += daily_returns[arm][day][0]
            peak = max(peak, running)
            drawdown = max(drawdown, peak-running)
        bucket['end_of_day_drawdown_units'] = round(drawdown, 4)
    return {'version': 'banker-ev-shadow-v1', 'view': version, 'until': until, 'probability_model_id': model_id,
            'status': 'NEEDS_MORE_TESTING', 'promotion_allowed': False,
            'recorded_game_opportunities': len(opportunities), 'opportunity_days': len(days),
            'incomplete_games': incomplete, 'arms': by_arm,
            'paired_roi_delta_ci95': {'B1_minus_B0': interval('B1', 'B0'), 'B2_minus_B1': interval('B2', 'B1')},
            'note': 'Diagnostic intervals only. No-bet ROI is undefined (not zero); absent comparisons remain null. '
                    'No automatic promotion; independent power assessment and Holm adjustment required before any adoption.'}


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description="NBA combo ROI by type")
    parser.add_argument("--date", required=True)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--shadow", action="store_true", help="read-only banker EV forward experiment")
    args = parser.parse_args(argv)
    if args.shadow:
        print(json.dumps(banker_shadow(args.date), ensure_ascii=False, indent=2))
        return 0
    reports = write_reports(args.date) if args.write else {
        "daily": daily(args.date), "cumulative": cumulative(until=args.date)}
    print("\n".join(message_lines(reports)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
