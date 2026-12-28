"""K253 ④：真 DB 唯讀重播 12-01 至 12-21，新規則（featured-k253-v1）對舊精選，逐日列差異。

用法：
  python3 replay.py --db <tennis_wc.db> [--since 2026-12-01] [--until 2026-12-21] [--out 檔.json]

做法（唔估、唔補）：
  * 輪次 = featured_run_log 當日每一行（run_label、ran_at）；``now`` = ran_at（record 寫 featured_at 同 ran_at 係同一刻）。
  * 每輪用 ``featured.candidates(..., pending_only=False)`` 重組候選（輪次時嘅開賽時間、狀態、價格版本），
    再過 ``featured.rule_pool``、``featured.choose``；同真 record 一樣：一場一注、每日 10 注、已揀過嘅場唔再揀。
  * 兩條重播：replay_old = 當輪實際規則（featured_rule_runs）→ 量重播準唔準（同 actual 比）；
    replay_new = K253 規則。任何一輪 ReplayUnavailable → 成日標「無法重播」，唔出新精選。
  * 結果只係事後描述（ROI 只供參考，唔係判決，唔入任何前向序列）。
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta

from _ro import dump, has_table, open_ro


def _days(since: str, until: str) -> list[str]:
    d, end = date.fromisoformat(since), date.fromisoformat(until)
    out = []
    while d <= end:
        out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def _parse(value) -> datetime:
    from tennis_wc.select import featured
    moment = featured._utc(value)
    if moment is None:
        raise ValueError(f"輪次時間讀唔到：{value!r}")
    return moment


def _result(conn, prop_id):
    row = conn.execute("SELECT result_status FROM prop_tracker WHERE id = ?", (prop_id,)).fetchone()
    return row[0] if row else None


def _pick(conn, c, run_label, tier_cache) -> dict:
    from tennis_wc.pricing.props import match_tier
    from tennis_wc.select import featured

    if c.match_id not in tier_cache:
        tier_cache[c.match_id] = match_tier(conn, c.match_id)
    status = _result(conn, c.prop_id)
    return {"prop_id": c.prop_id, "match_id": c.match_id, "market_key": c.market_key, "selection": c.selection,
            "odds": c.odds, "edge": c.edge, "run_label": run_label, "tier": tier_cache[c.match_id][0],
            "result_status": status, "unit_profit": featured.unit_profit(status, float(c.odds))}


def _replay_day(conn, day, passes, rule_of_run, rule_override, taken0, used0, tier_cache):
    """一條重播：每輪按規則加注；rule_override=None 用當輪實際規則。"""
    from tennis_wc.select import featured

    taken, used, picks = set(taken0), set(used0), []
    original = featured.RULE
    try:
        for run_label, ran_at, run_id in passes:
            # 冇 featured_rule_runs 紀錄嘅輪次（規則登記之前）當 PRE_MAX20_RULE；輸出 rule_assumed 標明，對唔上實際會喺 fidelity 見到
            featured.RULE = rule_override or rule_of_run.get(run_id) or featured.PRE_MAX20_RULE
            now = _parse(ran_at)
            pool = featured.candidates(conn, day, now, pending_only=False)
            pool = featured.rule_pool(conn, pool, day, as_of=featured._iso(now), rule_override=rule_override)
            chosen = featured.choose([c for c in pool if c.prop_id not in used], taken,
                                     featured.MAX_PER_DAY - len(picks))
            for c in chosen:
                taken.add(c.match_id)
                used.add(c.prop_id)
                picks.append(_pick(conn, c, run_label, tier_cache))
    finally:
        featured.RULE = original
    return picks


def _summary(rows):
    from tennis_wc.select import featured
    perf = featured.performance([dict(r) for r in rows])
    return {k: perf[k] for k in ("picks", "settled", "wins", "pending", "pnl", "roi", "ci_low", "ci_high")}


def _k253_fails(conn, p) -> list[str]:
    """實際舊精選逐條對 K253 新加／改變嘅條件（級別、賠率 <3 全日子、差距 ≤20pp），用凍結嗰注自己嘅數，唔使重播。
    空 list = 新規則照樣容許呢注（但重播先知佢會唔會被同場更好嘅注頂走）。"""
    from tennis_wc.pricing.props import BETTABLE_TIERS, match_tier
    from tennis_wc.select import featured

    reasons = []
    tier, level = match_tier(conn, int(p["match_id"]), p.get("featured_at"))
    p["tier"], p["level"] = tier, level
    if tier not in BETTABLE_TIERS:
        reasons.append(f"級別 {tier}")
    if float(p["odds"]) >= featured.ODDS_CAP:
        reasons.append(f"賠率 {float(p['odds']):.2f} ≥ {featured.ODDS_CAP:g}")
    if float(p["edge"] or 0) > featured.MAX_DISAGREEMENT:
        reasons.append(f"差距 {float(p['edge']) * 100:.1f}pp > {featured.MAX_DISAGREEMENT * 100:g}pp")
    return reasons


def build(conn, since: str, until: str) -> dict:
    from tennis_wc.select import featured

    for table in ("featured_picks", "featured_run_log", "prop_tracker", "matches"):
        if not has_table(conn, table):
            raise SystemExit(f"缺表 {table}，唔重播")
    rule_of_run = ({r[0]: r[1] for r in conn.execute("SELECT run_id, rule FROM featured_rule_runs")}
                   if has_table(conn, "featured_rule_runs") else {})
    taken = {int(r[0]) for r in conn.execute("SELECT match_id FROM featured_picks WHERE match_date < ?", (since,))}
    used = {int(r[0]) for r in conn.execute("SELECT prop_id FROM featured_picks WHERE match_date < ?", (since,))}
    taken_old, used_old, taken_new, used_new = set(taken), set(used), set(taken), set(used)
    tier_cache: dict = {}
    days, all_actual, all_new, all_replay_old = [], [], [], []
    every_actual, every_allowed = [], []
    for day in _days(since, until):
        actual = [dict(r) | {"result_status": _result(conn, r["prop_id"])} for r in conn.execute(
            "SELECT prop_id, match_id, market_key, selection, odds, edge, run_label, rule, featured_at "
            "FROM featured_picks WHERE match_date = ? ORDER BY rank", (day,))]
        for a in actual:
            a["unit_profit"] = featured.unit_profit(a["result_status"], float(a["odds"]))
            a["k253_fails"] = _k253_fails(conn, a)     # 確實數：唔靠重播
        every_actual += actual
        every_allowed += [a for a in actual if not a["k253_fails"]]
        passes = [(r[0], r[1], r[2]) for r in conn.execute(
            "SELECT run_label, ran_at, run_id FROM featured_run_log WHERE match_date = ? ORDER BY ran_at, run_label",
            (day,))]
        item = {"day": day, "passes": [{"run_label": p[0], "ran_at": p[1], "rule": rule_of_run.get(p[2]),
                                        "rule_assumed": p[2] not in rule_of_run} for p in passes],
                "actual": actual, "actual_dropped_by_k253": [a for a in actual if a["k253_fails"]]}
        if not passes:
            item["status"] = "無法重播：冇輪次紀錄"
            days.append(item)
            continue
        try:
            replay_old = _replay_day(conn, day, passes, rule_of_run, None, taken_old, used_old, tier_cache)
            replay_new = _replay_day(conn, day, passes, rule_of_run, featured.K253_RULE, taken_new, used_new, tier_cache)
        except featured.ReplayUnavailable as exc:
            item["status"] = f"無法重播：{exc}"
            days.append(item)
            continue
        taken_old |= {p["match_id"] for p in replay_old}; used_old |= {p["prop_id"] for p in replay_old}
        taken_new |= {p["match_id"] for p in replay_new}; used_new |= {p["prop_id"] for p in replay_new}
        actual_ids = {a["prop_id"] for a in actual}
        new_ids = {p["prop_id"] for p in replay_new}
        old_ids = {p["prop_id"] for p in replay_old}
        item.update({
            "status": "ok",
            "replay_old": replay_old, "replay_new": replay_new,
            "replay_fidelity": {"same": sorted(actual_ids & old_ids), "only_actual": sorted(actual_ids - old_ids),
                                "only_replay": sorted(old_ids - actual_ids)},
            "kept": sorted(actual_ids & new_ids),
            "dropped": [{"prop_id": a["prop_id"], "match_id": a["match_id"], "odds": a["odds"], "edge": a["edge"],
                         "result_status": a["result_status"],
                         "why": a["k253_fails"] or ["其他（名額／同場另一注頂咗／輪次）"]}
                        for a in actual if a["prop_id"] not in new_ids],
            "added": [p for p in replay_new if p["prop_id"] not in actual_ids],
        })
        days.append(item)
        all_actual += actual
        all_new += replay_new
        all_replay_old += replay_old
    ok = [d for d in days if d["status"] == "ok"]
    fail_counts: dict = {}
    for a in every_actual:
        for reason in a["k253_fails"]:
            key = reason.split(" ")[0]
            fail_counts[key] = fail_counts.get(key, 0) + 1
    return {
        "window": [since, until], "rule_new": featured.K253_RULE,
        # 全部日子都有嘅確實數：實際舊精選有幾多注新規則唔容許（同場補上咩要重播先知）
        "actual_all_days": {"all": _summary(every_actual), "allowed_by_k253": _summary(every_allowed),
                            "dropped_by_k253": len(every_actual) - len(every_allowed), "drop_reasons": fail_counts},
        "days_ok": len(ok), "days_unreplayable": [{"day": d["day"], "status": d["status"]} for d in days if d["status"] != "ok"],
        "totals_on_replayable_days": {"actual": _summary(all_actual), "replay_old": _summary(all_replay_old),
                                      "replay_new": _summary(all_new)},
        "fidelity_mismatch_days": [d["day"] for d in ok if d["replay_fidelity"]["only_actual"] or d["replay_fidelity"]["only_replay"]],
        "note": "事後描述，唔係判決；舊精選唔改、唔入任何前向序列。",
        "days": days,
    }


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--since", default="2026-12-01")
    ap.add_argument("--until", default="2026-12-21")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    conn = open_ro(args.db)
    try:
        result = build(conn, args.since, args.until)
    finally:
        conn.close()
    dump(result, args.out)
    t = result["totals_on_replayable_days"]
    print(f"可重播 {result['days_ok']} 日｜無法重播 {len(result['days_unreplayable'])} 日｜"
          f"實際 {t['actual']['picks']} 注、重播舊規則 {t['replay_old']['picks']} 注、新規則 {t['replay_new']['picks']} 注｜"
          f"重播對唔上實際嘅日子 {len(result['fidelity_mismatch_days'])}")


if __name__ == "__main__":
    main()
