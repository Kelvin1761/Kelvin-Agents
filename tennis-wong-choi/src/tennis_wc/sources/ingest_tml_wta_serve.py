"""TML WTA serve-only history. CSV publication time is unknown.

Rows become eligible strictly after tournament week date + 14 days; this is a
conservative assumption, not evidence that TML published them by then.
"""
from __future__ import annotations

from tennis_wc.model.history import clean_history_row
from tennis_wc.sources.entity_mapping import _existing_player_choice, PlayerIdentityConflict
from tennis_wc.sources.ingest_sackmann import _download_csv, _metrics, _parse_tourney_date, _normalise_surface
from tennis_wc.model.features.round_labels import normalise_round

TML_WTA_AVAILABILITY_LAG_DAYS = 14
URL = 'https://stats.tennismylife.org/data/{year}_wta.csv'
METRICS = ('hold_rate', 'first_serve_points_won_pct', 'second_serve_points_won_pct',
           'ace_count', 'service_games_played', 'double_fault_count', 'break_points_saved',
           'break_points_faced', 'break_rate', 'return_points_won_pct',
           'break_points_converted', 'break_points_chances')


def ingest_tml_wta_serve(conn, start_year, end_year, *, download=_download_csv):
    """Only write serve table; resolve existing identities without creating entities."""
    conn.execute('''CREATE TABLE IF NOT EXISTS tml_wta_serve_history (
        id INTEGER PRIMARY KEY, event_key TEXT NOT NULL, player_id INTEGER NOT NULL,
        opponent_id INTEGER NOT NULL, match_date TEXT NOT NULL, surface TEXT,
        tournament_external_id TEXT NOT NULL, round TEXT NOT NULL,
        hold_rate REAL, first_serve_points_won_pct REAL, second_serve_points_won_pct REAL,
        ace_count REAL, service_games_played REAL, double_fault_count REAL,
        break_points_saved REAL, break_points_faced REAL, break_rate REAL,
        return_points_won_pct REAL, break_points_converted REAL, break_points_chances REAL,
        UNIQUE(event_key, player_id))''')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_tml_wta_serve_player_date ON tml_wta_serve_history(player_id, match_date)')
    counts = dict(files=0, matches=0, player_rows=0, unmatched=0, duplicates=0, invalid=0)
    cache = {}
    for year in range(start_year, end_year + 1):
        rows = download(URL.format(year=year))
        counts['files'] += 1
        for row in rows:
            day = _parse_tourney_date(row.get('tourney_date'))
            event = str(row.get('tourney_id') or '')
            stage = normalise_round(row.get('round'))
            if not day or not event or stage == 'UNKNOWN':
                counts['invalid'] += 1
                continue
            ids = []
            for side in ('winner', 'loser'):
                key = (str(row.get(side + '_id') or ''), row.get(side + '_name') or '')
                if key not in cache:
                    try:
                        cache[key] = _existing_player_choice(conn, 'tennismylife_history', key[0], key[1], 'WTA')[1] if all(key) else None
                    except PlayerIdentityConflict:
                        cache[key] = None
                ids.append(cache[key])
            if None in ids or ids[0] == ids[1]:
                counts['unmatched'] += 1
                continue
            # Same event across providers: do not add an existing history match.
            exists = conn.execute("""SELECT round FROM player_match_history WHERE player_id=? AND opponent_id=?
                AND tour='WTA' AND tournament_external_id=? AND history_status='ACTIVE'
                AND typeof(hold_rate) IN ('integer','real') AND hold_rate BETWEEN 0 AND 1""", (ids[0], ids[1], event)).fetchall()
            if any(normalise_round(r['round']) == stage for r in exists):
                counts['duplicates'] += 1
                continue
            event_key = f'{event}|{stage}|{min(ids)}|{max(ids)}'
            added = 0
            for player, opponent, own, other in ((ids[0],ids[1],'w','l'),(ids[1],ids[0],'l','w')):
                metrics = clean_history_row(_metrics(row, own, other))
                fields = ('event_key','player_id','opponent_id','match_date','surface','tournament_external_id','round',*METRICS)
                values = (event_key, player, opponent, day, _normalise_surface(row.get('surface')), event, stage, *(metrics.get(k) for k in METRICS))
                cur = conn.execute(f"INSERT OR IGNORE INTO tml_wta_serve_history ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})", values)
                added += cur.rowcount
            counts['player_rows'] += added
            counts['matches' if added else 'duplicates'] += 1
    conn.commit()
    return counts
