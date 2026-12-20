"""Read-only aggregate recovery leads for Sydney 17–19 Dec 2026.

No raw bodies, player names, prices, stakes or outcome values are returned.
Candidate links never authorize settlement; current fixture metadata is mutable.
"""
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3
import sys
import time

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills'))
from shared_wong_choi.learning_split import _tennis_db

START, END = '2026-12-17', '2026-12-19'
UTC_START, UTC_END = '2026-12-16T13:00:00Z', '2026-12-19T13:00:00Z'


def _time(value):
    try:
        d = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if d.tzinfo is None or d.utcoffset() is None:
            return None
        return d.astimezone(timezone.utc)
    except (AttributeError, ValueError, TypeError):
        return None


def exact_identity(a, b):
    """Strong necessary metadata checks; no identity or result attestation."""
    people_a = (a.get('a'), a.get('b'))
    people_b = (b.get('a'), b.get('b'))
    if (any(type(x) is not int or x <= 0 for x in (*people_a, *people_b))
            or people_a[0] == people_a[1] or set(people_a) != set(people_b)):
        return False
    if not a.get('tournament_id') or a.get('tournament_id') != b.get('tournament_id'):
        return False
    if not a.get('tour') or a['tour'] == 'UNKNOWN' or a['tour'] != b.get('tour'):
        return False
    if not a.get('round') or str(a['round']).strip().upper() in ('UNKNOWN', 'N/A', 'NONE') or a['round'] != b.get('round'):
        return False
    if not a.get('event_id') or a['event_id'] != b.get('event_id'):
        return False
    start_a, start_b = _time(a.get('start')), _time(b.get('start'))
    return start_a is not None and start_a == start_b


def inspect(db=None):
    conn = sqlite3.connect(Path(db if db is not None else _tennis_db()).resolve().as_uri() + '?mode=ro', uri=True, timeout=1)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only=ON')
    conn.execute('PRAGMA trusted_schema=OFF')
    deadline = time.monotonic() + 20
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 10000)
    try:
        pending = '''WITH pending AS (
            SELECT p.match_date,p.match_id,COUNT(*) n FROM prop_tracker p
            WHERE p.match_date BETWEEN ? AND ? AND p.result_status='PENDING'
              AND NOT EXISTS(SELECT 1 FROM match_results r WHERE r.match_id=p.match_id AND r.winner_player_id IS NOT NULL)
            GROUP BY p.match_date,p.match_id) '''
        cohort = conn.execute(pending + '''SELECT p.match_date,COUNT(*) matches,SUM(p.n) pending_rows,
              SUM(CASE WHEN EXISTS(SELECT 1 FROM match_results r WHERE r.match_id=p.match_id) THEN 1 ELSE 0 END) direct_result_rows_present,
              SUM(CASE WHEN m.id IS NULL THEN 1 ELSE 0 END) missing_fixture,
              SUM(CASE WHEN m.round IS NULL OR TRIM(m.round)='' OR UPPER(TRIM(m.round)) IN ('UNKNOWN','N/A','NONE') THEN 1 ELSE 0 END) missing_round,
              SUM(CASE WHEN m.player_a_id IS NULL OR m.player_b_id IS NULL OR m.player_a_id=m.player_b_id THEN 1 ELSE 0 END) invalid_pair,
              SUM(CASE WHEN m.tournament_id IS NULL THEN 1 ELSE 0 END) missing_tournament,
              SUM(CASE WHEN m.start_time_utc IS NULL THEN 1 ELSE 0 END) missing_start
            FROM pending p LEFT JOIN matches m ON m.id=p.match_id GROUP BY p.match_date ORDER BY p.match_date''', (START,END)).fetchall()
        # This deliberately BROADER lead search does not require event id, round,
        # independent evidence, or verify start time zones. Zero is informative;
        # any positive result still needs exact checks and independent provenance.
        broad = conn.execute(pending + '''SELECT p.match_date,COUNT(DISTINCT p.match_id) matches
            FROM pending p JOIN matches a ON a.id=p.match_id
            JOIN matches b ON b.id<>a.id AND b.match_date BETWEEN ? AND ?
              AND a.tournament_id IS NOT NULL AND a.tournament_id=b.tournament_id
              AND a.tour=b.tour AND a.start_time_utc IS NOT NULL AND a.start_time_utc=b.start_time_utc
              AND a.player_a_id<>a.player_b_id
              AND ((a.player_a_id=b.player_a_id AND a.player_b_id=b.player_b_id)
                   OR (a.player_a_id=b.player_b_id AND a.player_b_id=b.player_a_id))
            JOIN match_results r ON r.match_id=b.id AND r.winner_player_id IN (a.player_a_id,a.player_b_id)
            GROUP BY p.match_date ORDER BY p.match_date''', (START,END,START,END)).fetchall()
        exact_rows = conn.execute(pending + '''SELECT p.match_date,p.match_id,b.id other_id,
               a.player_a_id aa,a.player_b_id ab,b.player_a_id ba,b.player_b_id bb,
               a.tournament_id at,b.tournament_id bt,a.tour atour,b.tour btour,
               a.round around,b.round bround,a.market_event_id ae,b.market_event_id be,
               a.start_time_utc ast,b.start_time_utc bst,r.winner_player_id wid
            FROM pending p JOIN matches a ON a.id=p.match_id
            JOIN matches b ON b.id<>a.id AND b.match_date BETWEEN ? AND ?
              AND a.source_provider IS NOT NULL AND b.source_provider IS NOT NULL
              AND a.source_provider<>b.source_provider AND a.market_event_id IS NOT NULL
              AND a.market_event_id=b.market_event_id AND a.tournament_id=b.tournament_id
              AND a.tour=b.tour AND a.round=b.round AND a.start_time_utc=b.start_time_utc
              AND ((a.player_a_id=b.player_a_id AND a.player_b_id=b.player_b_id)
                   OR (a.player_a_id=b.player_b_id AND a.player_b_id=b.player_a_id))
            JOIN match_results r ON r.match_id=b.id AND r.winner_player_id IN (a.player_a_id,a.player_b_id)
            LIMIT 10001''', (START,END,START,END)).fetchall()
        if len(exact_rows) > 10000:
            raise ValueError('candidate row budget exceeded')
        groups = {}
        for r in exact_rows:
            a = dict(a=r['aa'], b=r['ab'], tournament_id=r['at'], tour=r['atour'],
                     round=r['around'], event_id=r['ae'], start=r['ast'])
            b = dict(a=r['ba'], b=r['bb'], tournament_id=r['bt'], tour=r['btour'],
                     round=r['bround'], event_id=r['be'], start=r['bst'])
            if not exact_identity(a, b):
                continue
            key = (r['match_date'], r['match_id'])
            g = groups.setdefault(key, {'other_ids': set(), 'winners': set()})
            g['other_ids'].add(r['other_id']); g['winners'].add(r['wid'])
        exact_counts = Counter()
        for (day, _), group in groups.items():
            category = ('structurally_unambiguous_candidate' if len(group['other_ids']) == 1 and len(group['winners']) == 1
                        else 'ambiguous_candidate')
            exact_counts[(day, category)] += 1
        result_counts = conn.execute('''SELECT m.match_date,r.source_provider,COUNT(*) n,
               SUM(CASE WHEN r.winner_player_id IN (m.player_a_id,m.player_b_id) THEN 1 ELSE 0 END) winner_within_pair
            FROM match_results r JOIN matches m ON m.id=r.match_id
            WHERE m.match_date BETWEEN ? AND ? GROUP BY 1,2 ORDER BY 1,2''', (START,END)).fetchall()
        sources = conn.execute('''SELECT date(fetched_at,'+11 hours') day,provider_name,status_code,COUNT(*) n
            FROM raw_api_responses WHERE provider_name IN ('composite','tennismylife_history','tennisexplorer')
              AND entity_type='match_history' AND julianday(fetched_at)>=julianday(?) AND julianday(fetched_at)<julianday(?)
            GROUP BY 1,2,3 ORDER BY 1,2,3''', (UTC_START,UTC_END)).fetchall()
        return {'scope': 'Sydney 2026-12-17 through 2026-12-19; current mutable DB',
                'no_winner_pending_by_day': [dict(r) for r in cohort],
                'broad_same_pair_tournament_start_other_result_candidates': [dict(r) for r in broad],
                'existing_results_by_source': [dict(r) for r in result_counts],
                'source_history_fetch_metadata': [dict(r) for r in sources],
                'exact_structural_candidates': [{'day':day,'category':category,'matches':n}
                    for (day,category),n in sorted(exact_counts.items())],
                'exact_link_verified': False, 'settlement_authorized': False,
                'limitations': ['source_content_not_inspected', 'current_identity_not_historical_proof',
                                'no_cross_source_event_mapping_attestation', 'http_status_not_result_coverage',
                                'different_id_or_date_candidates_not_searched']}
    finally:
        conn.close()


if __name__ == '__main__':
    print(json.dumps(inspect(), sort_keys=True, indent=2))
