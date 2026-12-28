"""K253 ③：UTR／ITF 停抓逐場盤口頁之前／之後，Sportsbet 請求量同班次時間。唯讀。

用法：
  python3 request_load.py --db <tennis_wc.db> [--since 2026-12-01] [--until 2026-12-31] [--gap-minutes 30] [--out 檔.json]

  * 收據 = raw_api_responses 入面 provider_name='sportsbet' 嘅行；preclose 同列表分開，逐場收據可能包含多個 HTTP 請求。
  * 逐場頁對返場次：market_captures.raw_response_id → match_id；對唔到嘅另計（unbound）。
  * 每場用 ``ingest_odds.tier_policy``（而家嘅分類）分 skip／fetch／unknown。上線前：skip 嗰份 = 預計慳到嘅請求；
    上線後再跑：skip 嗰份應該接近 0（列表頁照有）。
  * 分組：同一賽日逐場收據之間隔 > gap-minutes 就另開一組；首尾差只係收據時間跨度，唔係班次耗時。
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict

from _ro import columns, dump, has_table, open_ro


def build(conn, since: str, until: str, gap_minutes: float) -> dict:
    from tennis_wc.select import featured
    from tennis_wc.sources.ingest_odds import tier_policy

    if not has_table(conn, "raw_api_responses"):
        raise SystemExit("缺 raw_api_responses")
    time_col = "fetched_at" if "fetched_at" in columns(conn, "raw_api_responses") else "created_at"
    owner = {}
    if has_table(conn, "market_captures"):
        for r in conn.execute("SELECT DISTINCT raw_response_id, match_id FROM market_captures "
                              "WHERE source_provider='sportsbet' AND match_id IS NOT NULL"):
            owner.setdefault(int(r[0]), set()).add(int(r[1]))
    match_date = {}
    policy_cache = {}
    per_day = defaultdict(lambda: {"listing": 0, "preclose": 0, "other": 0, "event_pages": Counter(), "times": []})
    entity_col = "entity_external_id" if "entity_external_id" in columns(conn, "raw_api_responses") else "NULL"
    rows = conn.execute(f"""SELECT id, endpoint, {entity_col} AS entity_external_id, {time_col} AS at FROM raw_api_responses
                            WHERE provider_name='sportsbet' AND substr({time_col}, 1, 10) BETWEEN date(?, '-1 day') AND ?
                            ORDER BY {time_col}""", (since, until)).fetchall()
    for r in rows:
        mids = owner.get(int(r["id"]), set())
        if r["endpoint"] != "/event-odds":
            day = str(r["entity_external_id"] or str(r["at"])[:10]) if r["endpoint"] in ("/odds", "/mock/odds") else str(r["at"])[:10]
            if since <= day <= until:
                key = "preclose" if r["endpoint"] == "/event-odds-preclose" else "listing" if r["endpoint"] in ("/odds", "/mock/odds") else "other"
                per_day[day][key] += 1
            continue
        if len(mids) != 1:
            day = str(r["at"])[:10]
            if since <= day <= until:
                per_day[day]["event_pages"]["unbound"] += 1
            continue
        mid = next(iter(mids))
        if mid not in match_date:
            row = conn.execute("SELECT match_date FROM matches WHERE id=?", (mid,)).fetchone()
            match_date[mid] = row[0] if row else None
            policy_cache[mid] = tier_policy(conn, mid)
        day = match_date[mid]
        if not day or not since <= day <= until:
            continue
        per_day[day]["event_pages"][policy_cache[mid]] += 1
        moment = featured._utc(r["at"])
        if moment is not None:
            per_day[day]["times"].append(moment)

    out = []
    for day in sorted(per_day):
        d = per_day[day]
        pages = d["event_pages"]
        total = sum(pages.values())
        skip_share = pages["skip"] / total if total else 0.0
        runs, current = [], []
        for t in sorted(d["times"]):
            if current and (t - current[-1]).total_seconds() > gap_minutes * 60:
                runs.append(current)
                current = []
            current.append(t)
        if current:
            runs.append(current)
        out.append({"day": day, "listing_requests": d["listing"], "preclose_receipts": d["preclose"], "other_receipts": d["other"], "event_page_requests": total,
                    "by_policy": dict(pages), "skip_share": round(skip_share, 3),
                    "runs": [{"start": featured._iso(rn[0]), "requests": len(rn),
                              "receipt_span_seconds": round((rn[-1] - rn[0]).total_seconds())}
                             for rn in runs]})
    total = Counter()
    for d in out:
        total.update(d["by_policy"])
    pages = sum(total.values())
    return {"window": [since, until], "event_page_requests": pages, "by_policy": dict(total),
            "projected_saved_share": round(total["skip"] / pages, 3) if pages else None,
            "note": "數字係收據行數，逐場收據可包含多個市場 HTTP 請求；首尾差唔係班次耗時，不能推算實際節省。",
            "days": out}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    ap.add_argument("--since", default="2026-12-01")
    ap.add_argument("--until", default="2026-12-31")
    ap.add_argument("--gap-minutes", type=float, default=30)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    conn = open_ro(args.db)
    try:
        result = build(conn, args.since, args.until, args.gap_minutes)
    finally:
        conn.close()
    dump(result, args.out)
    print(f"逐場頁請求 {result['event_page_requests']}｜按處理 {result['by_policy']}｜預計慳 {result['projected_saved_share']}")


if __name__ == "__main__":
    main()
