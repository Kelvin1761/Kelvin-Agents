#!/usr/bin/env python3
"""補收 TennisExplorer 漏咗嘅單打賽果（I128 第一步；只補完全冇入庫嘅場，唔郁舊往績、唔改男女標籤、唔合併球員）。

2026-08-09 大批匯入將所有球員標做 ATP，11-04 加防呆後標籤唔夾就成場剔走，女子低級賽事只收到約一成。
身份唔靠姓名或者標籤估，只靠證據：來源頁面嘅球員網址編號，喺同一日同我哋賽程（matches）兩邊姓名都對得上。
兩邊都有證據先寫；預設只出計劃（dry-run），預設拒絕寫正式資料庫。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from tennis_wc.sources import identity  # noqa: E402
from tennis_wc.sources import ingest_tennisexplorer_history as te  # noqa: E402
from tennis_wc.sources.name_matching import normalise_player_name  # noqa: E402
from tennis_wc.sources.providers.tennisexplorer_provider import (  # noqa: E402
    SourceLayoutChanged, validated_results_page)
from tennis_wc.store.payload_archive import read_payload  # noqa: E402

PRODUCTION = Path("/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db")


normalised = lru_cache(maxsize=None)(normalise_player_name)


@lru_cache(maxsize=None)
def compatible(source_name: str, our_name: str) -> bool:
    a, b = normalised(source_name), normalised(our_name)
    return bool(a and b) and identity._names_compatible(a, b)


def load_pages(conn, since: str, until: str):
    """{日期: (raw id, 單打賽果)}；讀唔到嘅日子另外列出。"""
    pages, bad = {}, {}
    day, last = date.fromisoformat(since), date.fromisoformat(until)
    while day <= last:
        key = day.isoformat()
        day += timedelta(days=1)
        row = conn.execute(
            "SELECT id, response_json FROM raw_api_responses WHERE endpoint='tennisexplorer/results' "
            "AND json_extract(request_params_json,'$.match_date')=? ORDER BY id DESC LIMIT 1", (key,)).fetchone()
        if row is None:
            bad[key] = "no_page"
            continue
        try:
            page = json.loads(read_payload(conn, "raw_response", row[0], row[1]))
            if page.get("match_date") != key:
                raise ValueError("page date mismatch")
            pages[key] = (row[0], [r for r in validated_results_page(page["html"])[0]
                                   if r.draw_kind == "SINGLES" and r.tour in ("ATP", "WTA") and not r.classification_warnings
                                   and r.player_a_source_ref and r.player_b_source_ref])
        except (SourceLayoutChanged, ValueError, KeyError, TypeError) as exc:
            bad[key] = type(exc).__name__
    return pages, bad


def fixtures_by_day(conn, since: str, until: str) -> dict:
    out = defaultdict(set)
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM players")}
    for day, a, b in conn.execute("SELECT match_date, player_a_id, player_b_id FROM matches WHERE match_date BETWEEN ? AND ? "
                                  "AND COALESCE(fixture_status,'ACTIVE')='ACTIVE'",
                                  (since, until)):
        a, b = identity.terminal_canonical_id(conn, a), identity.terminal_canonical_id(conn, b)
        if a and b and a != b and "/" not in f"{names.get(a)}{names.get(b)}":
            out[day].add(tuple(sorted((a, b))))
    return out, names


def disputed_pairs(conn, since: str, until: str) -> set:
    """(日期, 球員組合)：賽程本身有爭議，就算兩位球員喺其他日子確認到身份，嗰場都唔補。"""
    return {(day, frozenset((identity.terminal_canonical_id(conn, a), identity.terminal_canonical_id(conn, b))))
            for day, a, b in conn.execute(
                "SELECT match_date, player_a_id, player_b_id FROM matches WHERE match_date BETWEEN ? AND ? "
                "AND fixture_status='DISPUTED'", (since, until))}


def resolve_identities(conn, pages: dict, fixtures: dict, names: dict):
    """{來源編號: {id, 證據}}。同一編號只可以對一個人、同一人只可以對一個編號、排名巡迴賽唔可以相反。"""
    votes = defaultdict(lambda: defaultdict(list))
    tours = defaultdict(set)
    for day, (raw_id, results) in pages.items():
        for r in results:
            tours[r.player_a_source_ref].add(r.tour)
            tours[r.player_b_source_ref].add(r.tour)
            hits = []
            for a, b in fixtures.get(day, ()):
                for x, y in ((a, b), (b, a)):
                    if compatible(r.player_a_name, names.get(x) or "") and compatible(r.player_b_name, names.get(y) or ""):
                        hits.append((x, y))
            for i, ref, label in ((0, r.player_a_source_ref, r.player_a_name), (1, r.player_b_source_ref, r.player_b_name)):
                found = {h[i] for h in hits}
                if len(found) == 1:
                    votes[ref][found.pop()].append((day, raw_id, label))
                elif found:
                    votes[ref][None].append((day, raw_id, label))
    owners = defaultdict(set)
    for ref, by_id in votes.items():
        for pid in by_id:
            owners[pid].add(ref)
    chosen, held = {}, Counter()
    for ref, by_id in votes.items():
        ids = set(by_id) - {None}
        if len(tours[ref]) != 1:
            held["ref_on_both_tours"] += 1
        elif len(ids) != 1 or None in by_id:
            held["ref_matches_several_players"] += 1
        else:
            pid, = ids
            ranked = identity.ranking_tour(conn, pid)
            if len(owners[pid]) != 1:
                held["player_matches_several_refs"] += 1
            elif ranked and ranked != next(iter(tours[ref])):
                held["ranking_tour_conflict"] += 1
            else:
                first = min(by_id[pid])
                chosen[ref] = {"id": pid, "name": names[pid], "source_name": first[2], "tour": next(iter(tours[ref])),
                               "first_known": first[0], "evidence_raw_id": first[1], "evidence_days": len(by_id[pid])}
    return chosen, dict(held)


def conflicting_refs(pages: dict) -> set:
    """同一來源賽事編號喺唔同日子嘅贏家、比分或者退賽狀態唔同：邊份啱冇得知，成組唔收。"""
    facts = defaultdict(set)
    for _, results in pages.values():
        for r in results:
            by_ref = {r.player_a_source_ref: r.player_a_name, r.player_b_source_ref: r.player_b_name}
            winner = next(ref for ref, name in by_ref.items() if name == r.winner_name)
            flip = r.player_a_source_ref > r.player_b_source_ref
            sets = tuple((x["player_b_games"], x["player_a_games"]) if flip else (x["player_a_games"], x["player_b_games"]) for x in r.sets)
            facts[r.match_source_ref].add((frozenset(by_ref), winner, sets, r.retired))
    return {ref for ref, seen in facts.items() if len(seen) > 1}


def already_known(conn, a: int, b: int, day: str) -> bool:
    """任何來源、任何身份寫法已經有呢場（部分來源記賽事開始日）。"""
    start = date.fromisoformat(day)
    return conn.execute(
        "SELECT 1 FROM player_match_history WHERE player_id=? AND opponent_id=? AND history_status='ACTIVE' "
        "AND match_date BETWEEN ? AND ? LIMIT 1",
        (a, b, (start - timedelta(days=13)).isoformat(), (start + timedelta(days=1)).isoformat())).fetchone() is not None


def repair(conn, since: str, until: str) -> dict:
    pages, bad = load_pages(conn, since, until)
    fixtures, names = fixtures_by_day(conn, since, until)
    chosen, held = resolve_identities(conn, pages, fixtures, names)
    stats, added, seen_fixture, conflicts = Counter(), [], set(), conflicting_refs(pages)
    disputed = disputed_pairs(conn, since, until)

    stored = {key for row in conn.execute(
        "SELECT provider_match_id, source_match_ref FROM player_match_history WHERE source_provider=? AND match_date BETWEEN ? AND ?",
        (te.PROVIDER_NAME, since, until)) for key in row if key}

    def resolver(_conn, _name, ref, tour):
        found = chosen.get(ref)
        return found["id"] if found and found["tour"] == tour else None

    for day, (raw_id, results) in pages.items():
        todo = []
        for r in results:
            stats[f"{r.tour}_source"] += 1
            refs = (r.player_a_source_ref, r.player_b_source_ref)
            known = [chosen.get(x) for x in refs]
            winner, loser = (r.player_a_name, r.player_b_name) if r.winner_name == r.player_a_name else (r.player_b_name, r.player_a_name)
            key = f"te-{day}-{normalise_player_name(winner).replace(' ', '')}-{normalise_player_name(loser).replace(' ', '')}-winner"
            if key in stored:
                stats[f"{r.tour}_already_stored"] += 1
            elif not all(known):
                stats[f"{r.tour}_{'one' if any(known) else 'no'}_side_confirmed"] += 1
            elif r.match_source_ref in conflicts:
                stats[f"{r.tour}_source_conflict"] += 1
            elif (day, frozenset(x["id"] for x in known)) in disputed:
                stats[f"{r.tour}_disputed_fixture"] += 1
            elif r.retired:
                stats[f"{r.tour}_retired_held"] += 1
            elif r.match_source_ref in seen_fixture or already_known(conn, known[0]["id"], known[1]["id"], day):
                stats[f"{r.tour}_known_elsewhere"] += 1
            else:
                seen_fixture.add(r.match_source_ref)
                todo.append(r)
        if not todo:
            continue
        counts = te._store_history(conn, day, todo, raw_id, resolve_source_player=resolver)
        for reason, n in counts["held_reasons"].items():
            stats[f"held_{reason}"] += n
        stats["added_matches"] += counts["matches"]
        for r in todo:
            stats[f"{r.tour}_added_or_held"] += 1
            added.append({"day": day, "tour": r.tour, "tournament": r.tournament_name, "a": r.player_a_name, "b": r.player_b_name,
                          "a_id": chosen[r.player_a_source_ref]["id"], "b_id": chosen[r.player_b_source_ref]["id"]})
    return {"since": since, "until": until, "unreadable_days": bad, "identities": chosen, "identity_held": held,
            "stats": dict(stats), "matches": added}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--since", default="2026-11-02")
    parser.add_argument("--until", default="2026-12-15")
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--allow-production", action="store_true")
    parser.add_argument("--expect-added", type=int, help="副本核對過嘅補回場數；寫正式庫必填，唔啱就全部還原")
    args = parser.parse_args(argv)
    if args.apply and not args.allow_production and args.db.resolve() == PRODUCTION.resolve():
        parser.error("拒絕寫正式資料庫；要先喺副本重播過，再加 --allow-production")
    if args.apply and args.allow_production and args.expect_added is None:
        parser.error("寫正式庫要有 --expect-added（副本核對過嘅場數）")
    if args.plan:
        if args.plan.resolve() in (args.db.resolve(), PRODUCTION.resolve()):
            parser.error("計劃檔唔可以係資料庫")
        args.plan.write_text("{}", encoding="utf-8")        # 寫唔到就喺掂資料庫之前停
    if not args.db.is_file():
        parser.error(f"搵唔到資料庫：{args.db}")
    conn = sqlite3.connect(args.db, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.isolation_level = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        first = conn.execute("SELECT COALESCE(MAX(id),0) FROM player_match_history").fetchone()[0]
        out = repair(conn, args.since, args.until)
        added = out["stats"].get("added_matches", 0)
        written = conn.execute("SELECT COUNT(*), COALESCE(SUM(won),0) FROM player_match_history WHERE id>?", (first,)).fetchone()
        if tuple(written) != (2 * added, added):
            raise RuntimeError(f"寫入行數唔啱：{tuple(written)}，應該 {(2 * added, added)}；已還原")
        if args.expect_added is not None and added != args.expect_added:
            raise RuntimeError(f"補回 {added} 場，同核對過嘅 {args.expect_added} 場唔同；已還原")
        conn.execute("COMMIT" if args.apply else "ROLLBACK")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()
    if args.plan:
        args.plan.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"applied": args.apply, "identities": len(out["identities"]), "identity_held": out["identity_held"],
                      "stats": out["stats"], "unreadable_days": out["unreadable_days"]}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
