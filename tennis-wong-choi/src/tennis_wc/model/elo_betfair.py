"""低級賽事 Elo 接力：重建評分嗰刻，直接讀 Betfair 已收市場嘅贏家（TennisExplorer 2026-12-16 永久結業）。

唔寫入 player_match_history：近況、對賽、休息日、身份合併同結算全部睇唔到。每次重建由頭計，
所以 Betfair 更正贏家會自動跟，關掉就即刻還原，冇嘢要清。
冇比分，亦分唔到退賽，所以只當勝負觀察。只配新版 Elo（舊版評分寫咗唔會改，還原唔到）。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from tennis_wc.sources.name_matching import normalise_player_name
from tennis_wc.store.history_observations import PUBLIC

PROVIDER_NAME = "betfair_winner"
ENABLED = False                 # 會改勝算：Kelvin 批咗先開
SINCE = "2026-12-16"            # 舊來源最後一日之後


def _people(conn) -> dict[str, set[int]]:
    """全名 → 正身；縮寫、雙打唔收。兩個人同名就有兩個 id，之後唔會用。"""
    rows = conn.execute("SELECT id, name, canonical_player_id FROM players").fetchall()
    parent = {r[0]: r[2] for r in rows if r[2] is not None}

    def terminal(pid: int) -> int:
        for _ in range(8):
            if pid not in parent:
                return pid
            pid = parent[pid]
        return -1                                   # 兜圈：當認唔到

    index: dict[str, set[int]] = defaultdict(set)
    for pid, name, _ in rows:
        words = normalise_player_name(name).split()
        if "/" not in (name or "") and len(words) >= 2 and len(words[0]) >= 2 and len(words[-1]) >= 2:
            index[" ".join(words)].add(terminal(pid))
    return index


def _same_match(row: dict, winner: int, day: date) -> bool:
    """年度檔只記賽事開始日：睇前 13 日而且同一個贏家；其他來源日期準：前後一日就係同一場。"""
    gap = (day - date.fromisoformat(str(row["match_date"])[:10])).days
    if row["source_provider"] in PUBLIC:
        return -1 <= gap <= 13 and row["player_id"] == winner
    return -1 <= gap <= 1


def winner_rows(conn, known: list[dict], since: str = SINCE) -> tuple[list[dict], dict]:
    """(評分用嘅贏家行, 計數)。``known`` = 今次重建已經有嘅贏家行，有咗嘅場唔重複計。"""
    counts = {"markets": 0, "used": 0, "known": 0, "identity_unclear": 0}
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='betfair_results'").fetchone():
        return [], counts
    markets = conn.execute(
        "SELECT m.market_id, m.market_start_utc, m.runner_a, m.runner_b, m.selection_a, m.selection_b, r.winner_selection "
        "FROM betfair_markets m JOIN betfair_results r USING (market_id) "
        "WHERE r.outcome = 'WINNER' AND m.market_start_utc >= ? ORDER BY m.market_start_utc, m.market_id", (since,)).fetchall()
    people = _people(conn) if markets else {}
    earliest = (date.fromisoformat(since) - timedelta(days=14)).isoformat()
    by_pair = defaultdict(list)
    for row in known:
        if str(row["match_date"]) >= earliest:
            by_pair[frozenset((row["player_id"], row["opponent_id"]))].append(row)
    out = []
    for market, start, name_a, name_b, sel_a, sel_b, won in markets:
        counts["markets"] += 1
        a, b = (people.get(normalise_player_name(n), set()) for n in (name_a, name_b))
        if len(a) != 1 or len(b) != 1 or a == b or -1 in a | b or won not in (sel_a, sel_b):
            counts["identity_unclear"] += 1
            continue
        (a,), (b,) = a, b
        winner, loser = (a, b) if won == sel_a else (b, a)
        # 同賽程一樣用悉尼日期，唔係 UTC
        day = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(ZoneInfo("Australia/Sydney")).date()
        pair = by_pair[frozenset((a, b))]
        if any(_same_match(row, winner, day) for row in pair):
            counts["known"] += 1
            continue
        row = {"source_provider": PROVIDER_NAME, "provider_match_id": f"bf-{market}-winner", "player_id": winner,
               "opponent_id": loser, "match_date": day.isoformat(), "surface": None}
        pair.append(row)
        out.append(row)
        counts["used"] += 1
    return out, counts
