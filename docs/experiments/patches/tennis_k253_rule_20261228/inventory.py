"""K253 ③＋⑥：真 DB 唯讀盤點——每個賽事名嘅級別分類、UTR／ITF 停抓會剔邊啲、內部編號 WTA 賽事對應證據。

用法：
  python3 inventory.py --db <tennis_wc.db> [--since 2026-10-01] [--until 2026-12-31] [--out 檔.json]

只讀。分類一律用 tennis_wc 自己嘅 ``props.match_tier``（定價／每日頁／揀注同一個）同 ``ingest_odds.tier_policy``
（K253 第 5 點：skip＝唔抓唔定價、fetch＝主要賽事、unknown＝未明照抓兼報警）。

輸出：
  tournaments   每個賽事：名、tour、級別（tier／level）、K253 處理、每月場數、資格賽場數、來源、警號
  alarms        要人睇嘅：主要賽事字眼但會被剔（SUSPECT_MISDROP）、名有 UTR／ITF 字母但唔係獨立字、級別未明
  monthly       每月 tier × 處理 場數（第 5 點影響幾多場）
  internal_codes ⑥：只得內部編號名（例如 801-2026）嘅賽事，逐個列：所有來源欄、級別行、場數、
                同一對球員 ±1 日喺有正名賽事嘅對應場（候選名、佔幾成）、同球員同日喺邊個正名賽事，
                以及「呢個編號嘅場係咪只係歷史賽果重複行」嘅實數。唔會自動定對應；
                只有候選名唯一而且覆蓋 ≥ --min-coverage 先標 unanimous，其餘一律 ambiguous／none。
"""
from __future__ import annotations

import argparse
import re
from collections import Counter

from _ro import INTERNAL_CODE, columns, dump, has_table, open_ro

MAIN_WORDS = re.compile(r"\b(?:ATP|WTA|CHALLENGER|125|UNITED CUP|DAVIS|BILLIE JEAN|HOPMAN|LAVER|QUALIF\w*|"
                        r"GRAND SLAM|OPEN|MASTERS)\b", re.I)
TEAM_WORDS = re.compile(r"united cup|davis|billie jean|hopman|laver|team", re.I)
LETTERS_ONLY = re.compile(r"ITF|UTR|FUTURE", re.I)
TOKEN = re.compile(r"\b(?:ITF|UTR|FUTURES?)\b", re.I)


def _qualifying(round_name) -> bool:
    text = str(round_name or "").strip().upper()
    return bool(re.fullmatch(r"Q(?:R?\d+)?", text)) or "QUAL" in text


def build(conn, since: str, until: str, min_coverage: float) -> dict:
    from tennis_wc.pricing.props import match_tier
    from tennis_wc.sources.ingest_odds import tier_policy

    mcols = columns(conn, "matches")
    src_col = "m.source_provider" if "source_provider" in mcols else "NULL"
    rows = conn.execute(f"""
        SELECT m.id, m.match_date, m.tour, m.round, m.tournament_id, m.player_a_id, m.player_b_id,
               {src_col} AS source_provider, t.name AS tournament_name
        FROM matches m LEFT JOIN tournaments t ON t.id = m.tournament_id
        WHERE m.match_date BETWEEN ? AND ? AND COALESCE({src_col}, '') != 'mock'
        ORDER BY m.match_date, m.id""", (since, until)).fetchall()

    def has(table, col="match_id"):
        if not has_table(conn, table):
            return set()
        return {int(r[0]) for r in conn.execute(
            f"SELECT DISTINCT x.{col} FROM {table} x JOIN matches m ON m.id = x.{col} "
            "WHERE m.match_date BETWEEN ? AND ?", (since, until)) if r[0] is not None}

    with_odds = has("odds_snapshots")
    with_results = has("match_results")
    with_pred = has("predictions")
    with_props = has("prop_tracker")
    value_props = ({int(r[0]) for r in conn.execute(
        "SELECT DISTINCT match_id FROM prop_tracker WHERE is_value = 1 AND match_date BETWEEN ? AND ?", (since, until))}
        if has_table(conn, "prop_tracker") else set())

    per_t: dict = {}
    monthly: Counter = Counter()
    match_info = {}
    for r in rows:
        tier, level = match_tier(conn, int(r["id"]))
        policy = tier_policy(conn, int(r["id"]))
        match_info[int(r["id"])] = dict(r) | {"tier": tier, "level": level, "policy": policy}
        key = r["tournament_id"]
        t = per_t.setdefault(key, {"tournament_id": key, "name": r["tournament_name"], "tours": Counter(),
                                   "tiers": Counter(), "levels": Counter(), "policies": Counter(),
                                   "months": Counter(), "qualifying": 0, "sources": Counter(), "matches": 0,
                                   "with_odds": 0, "with_results": 0, "with_predictions": 0, "with_value_props": 0})
        mid = int(r["id"])
        t["matches"] += 1
        t["tours"][r["tour"]] += 1
        t["tiers"][tier] += 1
        t["levels"][str(level)] += 1
        t["policies"][policy] += 1
        t["months"][r["match_date"][:7]] += 1
        t["qualifying"] += _qualifying(r["round"])
        t["sources"][str(r["source_provider"])] += 1
        t["with_odds"] += mid in with_odds
        t["with_results"] += mid in with_results
        t["with_predictions"] += mid in with_pred
        t["with_value_props"] += mid in value_props
        monthly[(r["match_date"][:7], tier, policy)] += 1

    alarms = []
    tournaments = []
    for t in per_t.values():
        name = str(t["name"] or "")
        flags = []
        if INTERNAL_CODE.match(name):
            flags.append("INTERNAL_CODE_NAME")
        if t["policies"].get("skip") and MAIN_WORDS.search(name):
            flags.append("SUSPECT_MISDROP")      # 主要賽事字眼但 K253 會唔抓：一定要人睇
        if LETTERS_ONLY.search(name) and not TOKEN.search(name):
            flags.append("TIER_LETTERS_NOT_TOKEN")   # 例如 Utrecht：match_tier 可能當 UTR
        if t["policies"].get("unknown"):
            flags.append("UNKNOWN_TIER_STILL_FETCHED")
        if len(t["tiers"]) > 1:
            flags.append("MIXED_TIER_WITHIN_TOURNAMENT")
        if TEAM_WORDS.search(name):
            flags.append("TEAM_EVENT")
        if t["qualifying"]:
            flags.append("HAS_QUALIFYING")
        item = {**t, "flags": flags, **{k: dict(t[k]) for k in ("tours", "tiers", "levels", "policies", "months", "sources")}}
        tournaments.append(item)
        if {"SUSPECT_MISDROP", "TIER_LETTERS_NOT_TOKEN", "UNKNOWN_TIER_STILL_FETCHED", "MIXED_TIER_WITHIN_TOURNAMENT"} & set(flags):
            alarms.append({"tournament_id": t["tournament_id"], "name": name, "flags": flags,
                           "tiers": dict(t["tiers"]), "policies": dict(t["policies"]), "matches": t["matches"]})
    tournaments.sort(key=lambda x: (sorted(x["tiers"])[0] if x["tiers"] else "", -x["matches"], str(x["name"])))

    internal = _internal_codes(conn, per_t, match_info, with_odds, with_results, with_pred, with_props,
                               value_props, min_coverage)
    return {"window": [since, until], "matches": len(rows),
            "monthly": [{"month": m, "tier": t, "policy": p, "matches": n} for (m, t, p), n in sorted(monthly.items())],
            "alarms": alarms, "tournaments": tournaments, "internal_codes": internal}


def _internal_codes(conn, per_t, match_info, with_odds, with_results, with_pred, with_props, value_props,
                    min_coverage) -> list[dict]:
    from tennis_wc.pricing.props import match_tier

    code_ids = [k for k, t in per_t.items() if INTERNAL_CODE.match(str(t["name"] or ""))]
    out = []
    lcols = columns(conn, "tournament_levels") if has_table(conn, "tournament_levels") else set()
    for tid in code_ids:
        trow = conn.execute("SELECT * FROM tournaments WHERE id = ?", (tid,)).fetchone()
        levels = ([dict(r) for r in conn.execute("SELECT * FROM tournament_levels WHERE tournament_id = ? ORDER BY id",
                                                 (tid,))] if lcols else [])
        mids = [mid for mid, info in match_info.items() if info["tournament_id"] == tid]
        pair_names: Counter = Counter()
        day_names: Counter = Counter()
        matched, history_dup = 0, 0
        examples = []
        for mid in mids:
            info = match_info[mid]
            a, b = info["player_a_id"], info["player_b_id"]
            twins = conn.execute("""
                SELECT m.id, m.match_date, t.name AS tname, m.tournament_id
                FROM matches m LEFT JOIN tournaments t ON t.id = m.tournament_id
                WHERE m.id != ? AND m.tournament_id IS NOT ?
                  AND ((m.player_a_id = ? AND m.player_b_id = ?) OR (m.player_a_id = ? AND m.player_b_id = ?))
                  AND abs(julianday(m.match_date) - julianday(?)) <= 1""",
                (mid, tid, a, b, b, a, info["match_date"])).fetchall()
            named = [t for t in twins if not INTERNAL_CODE.match(str(t["tname"] or ""))]
            if named:
                matched += 1
                for t in {(x["tname"], x["tournament_id"]) for x in named}:
                    pair_names[t[0]] += 1
                # 重複行：編號嗰行只有賽果、冇盤口冇預測，同場正名嗰行有
                twin_live = any(int(x["id"]) in with_odds or int(x["id"]) in with_pred for x in named)
                if mid in with_results and mid not in with_odds and mid not in with_pred and twin_live:
                    history_dup += 1
                if len(examples) < 5:
                    x = named[0]
                    tier, level = match_tier(conn, int(x["id"]))
                    examples.append({"code_match": mid, "date": info["match_date"], "twin_match": int(x["id"]),
                                     "twin_date": x["match_date"], "twin_tournament": x["tname"],
                                     "twin_tier": tier, "twin_level": level})
            for pid in (a, b):
                for t in conn.execute("""
                    SELECT DISTINCT t.name FROM matches m JOIN tournaments t ON t.id = m.tournament_id
                    WHERE m.match_date = ? AND m.tournament_id IS NOT ? AND (m.player_a_id = ? OR m.player_b_id = ?)""",
                        (info["match_date"], tid, pid, pid)):
                    if not INTERNAL_CODE.match(str(t[0] or "")):
                        day_names[t[0]] += 1
        coverage = matched / len(mids) if mids else 0.0
        if len(pair_names) == 1 and coverage >= min_coverage:
            status = "unanimous"     # 只係候選，要人核實先入對應表
        elif pair_names:
            status = "ambiguous"
        else:
            status = "none"
        out.append({
            "tournament_id": tid, "code": trow["name"] if trow else None,
            "tournament_row": dict(trow) if trow else None, "level_rows": levels,
            "tiers": dict(per_t[tid]["tiers"]), "months": dict(per_t[tid]["months"]),
            "matches": len(mids),
            "with_odds": sum(m in with_odds for m in mids), "with_predictions": sum(m in with_pred for m in mids),
            "with_props": sum(m in with_props for m in mids), "with_value_props": sum(m in value_props for m in mids),
            "with_results": sum(m in with_results for m in mids),
            "pair_twin_coverage": round(coverage, 3), "pair_twin_names": dict(pair_names.most_common()),
            "same_player_same_day_names": dict(day_names.most_common(5)),
            "history_duplicate_rows": history_dup, "candidate_status": status, "examples": examples,
        })
    out.sort(key=lambda x: -x["matches"])
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--since", default="2026-10-01")
    ap.add_argument("--until", default="2026-12-31")
    ap.add_argument("--min-coverage", type=float, default=0.8)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    conn = open_ro(args.db)
    try:
        result = build(conn, args.since, args.until, args.min_coverage)
    finally:
        conn.close()
    dump(result, args.out)
    print(f"賽事 {len(result['tournaments'])} 個｜警號 {len(result['alarms'])}｜內部編號 {len(result['internal_codes'])}")


if __name__ == "__main__":
    main()
