import sqlite3

from tennis_wc.sources import ingest_tml_wta_serve as tml
from tennis_wc.model.serve import serve_return_profile


def test_serve_only_import_flag_lag_and_dedup(monkeypatch):
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.execute('''CREATE TABLE player_match_history (id INTEGER PRIMARY KEY, player_id INTEGER, opponent_id INTEGER,
        tour TEXT, tournament_external_id TEXT, round TEXT, history_status TEXT, match_date TEXT, created_at TEXT,
        surface TEXT, hold_rate REAL, first_serve_points_won_pct REAL, second_serve_points_won_pct REAL,
        ace_count REAL, service_games_played REAL, double_fault_count REAL, break_points_saved REAL,
        break_points_faced REAL, break_rate REAL, return_points_won_pct REAL, break_points_converted REAL,
        break_points_chances REAL, opponent_elo REAL)''')
    conn.execute('CREATE TABLE rankings_history (id INTEGER)')
    monkeypatch.setattr(tml, '_existing_player_choice', lambda conn, provider, pid, name, tour: (None, int(pid) if pid != '9' else None))
    row = dict(tourney_date='20260601', tourney_id='2026-123', round='F', surface='Hard',
               winner_id='1', winner_name='A One', loser_id='2', loser_name='B Two')
    for side in ('w', 'l'):
        row.update({side+'_SvGms':'10', side+'_bpFaced':'3', side+'_bpSaved':'2',
                    side+'_svpt':'50', side+'_1stIn':'30', side+'_1stWon':'20', side+'_2ndWon':'10'})
    bad = {**row, 'winner_id':'9'}
    fetch = lambda url: [row, row, bad]
    stats = tml.ingest_tml_wta_serve(conn, 2026, 2026, download=fetch)
    assert (stats['matches'], stats['player_rows'], stats['duplicates'], stats['unmatched']) == (1, 2, 1, 1)
    assert conn.execute('SELECT COUNT(*) FROM player_match_history').fetchone()[0] == 0
    assert conn.execute('SELECT COUNT(*) FROM rankings_history').fetchone()[0] == 0
    assert tml.ingest_tml_wta_serve(conn, 2026, 2026, download=fetch)['player_rows'] == 0
    monkeypatch.delenv('TENNIS_TML_WTA_SERVE', raising=False)
    assert serve_return_profile(conn, 1, '2026-06-16').matches == 0
    monkeypatch.setenv('TENNIS_TML_WTA_SERVE', '1')
    assert serve_return_profile(conn, 1, '2026-06-15').matches == 0
    assert serve_return_profile(conn, 1, '2026-06-16').matches == 1
    conn.execute("""INSERT INTO player_match_history
        (id,player_id,opponent_id,tour,tournament_external_id,round,history_status,match_date,created_at,hold_rate,opponent_elo)
        VALUES (1,1,2,'WTA','old','F','ACTIVE','2026-05-01','2026-05-02',0.8,1750)""")
    on = serve_return_profile(conn, 1, '2026-06-16')
    monkeypatch.setenv('TENNIS_TML_WTA_SERVE', '0')
    off = serve_return_profile(conn, 1, '2026-06-16')
    assert on.opponent_elo_mean == off.opponent_elo_mean == 1750
    assert on.matches == off.matches + 1
