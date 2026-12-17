"""Fill missing fixture rounds from same-day ESPN fixture observations."""
from tennis_wc.sources.name_matching import match_pair_score
from tennis_wc.sources.sportsbet_fixture_mapping import sportsbet_round_label
from tennis_wc.store.db import get_connection


def backfill_rounds(conn, match_date: str) -> list[tuple[int, str]]:
    rows = conn.execute("""SELECT m.id, m.source_provider, m.tour, m.round,
        pa.name AS player_a_name, pb.name AS player_b_name
        FROM matches m JOIN players pa ON pa.id=m.player_a_id
        JOIN players pb ON pb.id=m.player_b_id
        WHERE m.match_date=? AND m.fixture_status='ACTIVE'""", (match_date,)).fetchall()
    sources = [r for r in rows if r['source_provider'] in ('espn', 'composite')
               and sportsbet_round_label(r['round'])]
    changes = []
    for target in rows:
        if target['source_provider'] != 'sportsbet' or str(target['round'] or '').strip().upper() not in ('', 'UNKNOWN'):
            continue
        candidates = [r for r in sources if r['tour'] == target['tour'] and
                      match_pair_score(target['player_a_name'], target['player_b_name'],
                                       r['player_a_name'], r['player_b_name'])[1]]
        # Multiple source fixtures may be different events even if labels agree.
        if len(candidates) != 1:
            continue
        label = sportsbet_round_label(candidates[0]['round'])
        cursor = conn.execute("""UPDATE matches SET round=? WHERE id=?
            AND upper(trim(coalesce(round,''))) IN ('','UNKNOWN')""", (label, target['id']))
        if cursor.rowcount:
            changes.append((target['id'], label))
    return changes


def backfill_rounds_for_date(match_date: str) -> int:
    with get_connection() as conn:
        return len(backfill_rounds(conn, match_date))
