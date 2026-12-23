"""用 Betfair 已收市場嘅贏家接力低級賽事往績（TennisExplorer 2026-12-16 永久結業）。

只有贏家，冇比分：只畀評分（Elo）同近況用，唔會用嚟結算注單（`settle.results` 明文排除呢個來源）。
身份：兩邊全名都要各自對到唯一一個球員；縮寫、同名、雙打一律唔收。
其他來源已經有嘅場唔重複收；之後先補返嘅，會將 Betfair 嗰份退役。
"""
from __future__ import annotations

import json
from datetime import date, timedelta

from tennis_wc.sources import identity
from tennis_wc.sources.name_matching import normalise_player_name
from tennis_wc.sources.ingest_tennisexplorer_history import _tier_of
from tennis_wc.sources.raw_response_store import _hash_request, utc_now
from tennis_wc.store.history_observations import PUBLIC, _observe, upsert_history_observation

PROVIDER_NAME = "betfair_winner"
ENABLED = False                 # 會改勝算：Kelvin 批咗先開
SINCE = "2026-12-16"            # 舊來源最後一日之後


def _full_name_index(conn) -> dict[str, set]:
    index: dict[str, set] = {}
    for pid, name in conn.execute("SELECT id, name FROM players"):
        key = normalise_player_name(name)
        if "/" in (name or "") or len(key.split()) < 2 or min(map(len, key.split()[::len(key.split()) - 1])) < 2:
            continue
        index.setdefault(key, set()).add(identity.terminal_canonical_id(conn, pid))
    return index


def _known_elsewhere(conn, winner: int, loser: int, day: str) -> bool:
    """同一場已經有？年度檔（Sackmann／TML）只記賽事開始日，所以睇前 13 日而且要同一個贏家；
    其他來源日期準，只認前後一日。隔一兩星期再對賽係兩場，唔可以當重複。"""
    start = date.fromisoformat(day)
    near = lambda n: (start + timedelta(days=n)).isoformat()  # noqa: E731
    marks = ",".join("?" * len(PUBLIC))
    return conn.execute(
        f"SELECT 1 FROM player_match_history WHERE player_id=? AND opponent_id=? AND history_status='ACTIVE' AND source_provider != ? AND ("
        f"(source_provider IN ({marks}) AND won=1 AND match_date BETWEEN ? AND ?) "
        f"OR (source_provider NOT IN ({marks}) AND match_date BETWEEN ? AND ?)) LIMIT 1",
        (winner, loser, PROVIDER_NAME, *PUBLIC, near(-13), near(1), *PUBLIC, near(-1), near(1))).fetchone() is not None


def _tour(conn, a: int, b: int) -> str | None:
    """兩邊排名巡迴賽一致先算；只有一邊有就用嗰邊；唔信 players.tour（大批錯標）。"""
    tours = {t for t in (identity.ranking_tour(conn, a), identity.ranking_tour(conn, b)) if t}
    return tours.pop() if len(tours) == 1 else ("UNKNOWN" if not tours else None)


def _raw_id(conn, market_id: str, facts: dict, now: str) -> int:
    """每個市場留一份原始事實；同一市場重跑用返同一份。"""
    old = conn.execute("SELECT id FROM raw_api_responses WHERE provider_name=? AND entity_external_id=? ORDER BY id LIMIT 1",
                       (PROVIDER_NAME, market_id)).fetchone()
    if old:
        return int(old[0])
    params = {"market_id": market_id}
    return int(conn.execute(
        "INSERT INTO raw_api_responses (provider_name, endpoint, request_url_hash, request_params_json, response_json, status_code, "
        "fetched_at, entity_type, entity_external_id, created_at) VALUES (?, 'betfair/results', ?, ?, ?, 200, ?, 'match_history', ?, ?)",
        (PROVIDER_NAME, _hash_request("betfair/results", params), json.dumps(params), json.dumps(facts, ensure_ascii=False, sort_keys=True),
         now, market_id, now)).lastrowid)


def ingest(conn, since: str = SINCE) -> dict:
    """由頭對一次 `since` 之後所有贏家；重跑唔會多寫。呼叫者負責 commit。"""
    counts = {"markets": 0, "added": 0, "unchanged": 0, "known_elsewhere": 0, "identity_unclear": 0, "tour_conflict": 0, "retired": 0}
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='betfair_results'").fetchone():
        return counts
    index, now = _full_name_index(conn), utc_now()
    for row in conn.execute(
            "SELECT m.market_id, m.competition, m.market_start_utc, m.runner_a, m.runner_b, m.selection_a, m.selection_b, "
            "r.winner_selection FROM betfair_markets m JOIN betfair_results r USING (market_id) "
            "WHERE r.outcome='WINNER' AND m.market_start_utc >= ? ORDER BY m.market_start_utc, m.market_id", (since,)).fetchall():
        counts["markets"] += 1
        ids = [index.get(normalise_player_name(n), set()) for n in (row[3], row[4])]
        if any(len(i) != 1 for i in ids) or ids[0] == ids[1] or row[7] not in (row[5], row[6]):
            counts["identity_unclear"] += 1
            continue
        a, b = (next(iter(i)) for i in ids)
        day, ref = row[2][:10], f"bf-{row[0]}"
        winner, loser = (a, b) if row[7] == row[5] else (b, a)
        if _known_elsewhere(conn, winner, loser, day):
            counts["known_elsewhere"] += 1
            for old in conn.execute("SELECT * FROM player_match_history WHERE source_provider=? AND history_status='ACTIVE' "
                                    "AND source_match_ref IN (?, ?)", (PROVIDER_NAME, f"{ref}-winner", f"{ref}-loser")).fetchall():
                _observe(conn, dict(old), "SUPERSEDED", now)
                conn.execute("UPDATE player_match_history SET history_status='SUPERSEDED', provider_match_id=? WHERE id=?",
                             (f"{old['provider_match_id']}::retired::{old['id']}", old["id"]))
                counts["retired"] += 1
            continue
        tour = _tour(conn, a, b)
        if tour is None:
            counts["tour_conflict"] += 1
            continue
        if conn.execute("SELECT COUNT(*) FROM player_match_history WHERE source_provider=? AND history_status='ACTIVE' AND "
                        "((source_match_ref=? AND player_id=?) OR (source_match_ref=? AND player_id=?))",
                        (PROVIDER_NAME, f"{ref}-winner", winner, f"{ref}-loser", loser)).fetchone()[0] == 2:
            counts["unchanged"] += 1
            continue
        raw_id = _raw_id(conn, row[0], {"runner_a": row[3], "runner_b": row[4], "winner": row[3] if winner == a else row[4],
                                        "market_start_utc": row[2], "competition": row[1]}, now)
        for suffix, player, opponent, won in (("winner", winner, loser, 1), ("loser", loser, winner, 0)):
            upsert_history_observation(conn, {
                "provider_match_id": f"{ref}-{suffix}", "player_id": player, "opponent_id": opponent, "tour": tour,
                "match_date": day, "tournament_external_id": row[1] or "UNKNOWN", "tournament_level": _tier_of(row[1]), "round": "R", "format": "BO3",
                "won": won, "source_provider": PROVIDER_NAME, "raw_response_id": raw_id, "created_at": now, "surface": None,
            }, observed_at=now)
        counts["added"] += 1
    return counts


def ingest_daily() -> dict:
    from tennis_wc.store.db import get_connection

    if not ENABLED:
        return {"enabled": False}
    with get_connection() as conn:
        return {"enabled": True, **ingest(conn)}


if __name__ == "__main__":
    print(json.dumps(ingest_daily(), ensure_ascii=False))
