from __future__ import annotations


def test_name_matching_handles_accents_initials_and_last_first():
    from tennis_wc.sources.name_matching import match_pair_score, same_player_name

    assert same_player_name("M. Arnaldi", "Matteo Arnaldi")
    assert same_player_name("Jodar, Rafael", "Rafael Jodar")
    assert same_player_name("Tallon Griekspoor", "Tallon Griekspoor")
    assert same_player_name("Eero Vasa", "Eero Vasa")

    score, direction = match_pair_score("Arnaldi, Matteo", "R. Jodar", "Matteo Arnaldi", "Rafael Jodar")
    assert score >= 1.84
    assert direction == "direct"


def test_tennismylife_candidate_files_include_quali_and_future_wta_itf():
    from tennis_wc.sources.ingest_tennismylife import _candidate_files

    files = [
        {"name": "2026.csv", "url": "main"},
        {"name": "2026_challenger.csv", "url": "challenger"},
        {"name": "atp_quali/2026_atp_quali.csv", "url": "atp_quali"},
        {"name": "wta_quali/2026_wta_quali.csv", "url": "wta_quali"},
        {"name": "itf/2026_itf.csv", "url": "itf"},
        {"name": "ongoing_tourneys.csv", "url": "ongoing"},
        {"name": "challenger_ongoing_tourneys.csv", "url": "challenger_ongoing"},
        {"name": "2025.csv", "url": "old"},
    ]

    selected = _candidate_files(files, {"2026-05-10"})
    assert [item["url"] for item in selected] == [
        "main",
        "challenger",
        "atp_quali",
        "wta_quali",
        "itf",
        "ongoing",
        "challenger_ongoing",
    ]


def test_bsd_score_payload_extracts_aces_and_double_faults():
    from tennis_wc.settle.results import _score_from_bsd_raw

    payload = _score_from_bsd_raw(
        {
            "sets_detail": [{"p1": 6, "p2": 4}, {"p1": 7, "p2": 5}],
            "p1_aces": 9,
            "p2_aces": 4,
            "p1_df": 2,
            "p2_df": 5,
        }
    )

    assert payload["player_a_aces"] == 9
    assert payload["player_b_aces"] == 4
    assert payload["player_a_double_faults"] == 2
    assert payload["player_b_double_faults"] == 5


def test_result_lookup_dates_include_adjacent_days():
    from tennis_wc.settle.results import _result_lookup_dates

    assert _result_lookup_dates("2026-05-11") == ["2026-05-11", "2026-05-10", "2026-05-12"]


def test_tennismylife_rows_are_matched_on_the_tournament_week():
    """The CSV keys rows by tournament START date, not by match date.

    A one-day window therefore only ever admitted the opening rounds: of 18
    pending ace fixtures present in 2026_wta.csv on 2026-08-09, two fell inside
    it, and the rest -- 2 to 10 days into their event -- were skipped without a
    word. That is why player_aces still had 65 outcomes after months of runs.
    """
    from datetime import date, timedelta

    from tennis_wc.sources.ingest_tennismylife import (
        TOURNAMENT_WINDOW_DAYS,
        _in_tournament_window,
    )

    wanted = {"2026-06-17"}
    # Berlin starts 2026-06-15; a round-of-16 match two days in must be kept.
    assert _in_tournament_window("2026-06-15", wanted)
    assert _in_tournament_window("2026-06-17", wanted)
    # A day either side covers timezone drift between feed and fixture.
    assert _in_tournament_window("2026-06-18", wanted)
    # A tournament that finished long before is not a candidate.
    assert not _in_tournament_window("2026-05-01", wanted)
    assert not _in_tournament_window("2026-06-19", wanted)
    boundary = date.fromisoformat("2026-06-17") - timedelta(days=TOURNAMENT_WINDOW_DAYS)
    assert _in_tournament_window(boundary.isoformat(), wanted)
    assert not _in_tournament_window((boundary - timedelta(days=1)).isoformat(), wanted)
    assert not _in_tournament_window(None, wanted)


def test_tml_pair_scoring_enforces_threshold_and_consistent_orientation():
    from tennis_wc.sources.ingest_tennismylife import _match_by_names_for_dates
    from tennis_wc.sources.name_matching import match_pair_score, same_player_name
    fixtures = [dict(id=1, player_a_name='Matteo Arnaldi', player_b_name='Rafael Jodar')]
    for a, b in [('Unknown Person', 'Rafael Jodar'), (None, None)]:
        assert _match_by_names_for_dates(None, {'2026-01-01'}, a, b, fixtures=fixtures) is None
    for a, b, direction in [('M. Arnaldi', 'R. Jodar', 'direct'), ('R. Jodar', 'M. Arnaldi', 'swapped')]:
        score, actual = match_pair_score(a, b, fixtures[0]['player_a_name'], fixtures[0]['player_b_name'])
        assert score >= 1.84 and actual == direction
        assert same_player_name(a, fixtures[0]['player_a_name']) == (direction == 'direct')
        assert _match_by_names_for_dates(None, {'2026-01-01'}, a, b, fixtures=fixtures) == fixtures[0]
    assert _match_by_names_for_dates(None, {'2026-01-01'}, 'M. Arnaldi', 'R. Jodar', fixtures=fixtures * 2) is None


def test_tml_fixture_query_includes_disputed_fixture():
    import sqlite3
    from tennis_wc.sources.ingest_tennismylife import _match_by_names_for_dates
    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript('''
        CREATE TABLE players (id INTEGER, name TEXT);
        CREATE TABLE matches (id INTEGER, player_a_id INTEGER, player_b_id INTEGER,
                              match_date TEXT, tour TEXT, fixture_status TEXT, tournament_id INTEGER, round TEXT);
        CREATE TABLE tournaments (id INTEGER, name TEXT);
        INSERT INTO players VALUES (1, 'Matteo Arnaldi'), (2, 'Rafael Jodar');
        INSERT INTO matches VALUES (1, 1, 2, '2026-01-01', 'ATP', 'DISPUTED', NULL, NULL);
    ''')
    result = _match_by_names_for_dates(conn, {'2026-01-01'}, 'M. Arnaldi', 'R. Jodar')
    assert result['id'] == 1
    conn.close()


def test_tml_same_initial_winner_is_stored_on_the_right_side(monkeypatch):
    """同姓同首字母：名稱分數打和，都要用全名認返贏家（以前會寫錯邊）。"""
    import json
    import sqlite3

    from tennis_wc.sources import ingest_tennismylife as tml
    from tennis_wc.sources.name_matching import match_pair_score

    conn = sqlite3.connect(':memory:')
    conn.row_factory = sqlite3.Row
    conn.executescript('''
        CREATE TABLE players (id INTEGER, name TEXT);
        CREATE TABLE matches (id INTEGER, player_a_id INTEGER, player_b_id INTEGER,
                              match_date TEXT, tournament_id INTEGER, round TEXT, tour TEXT);
        CREATE TABLE tournaments (id INTEGER, name TEXT);
        CREATE TABLE match_results (match_id INTEGER, winner_player_id INTEGER,
            score_json TEXT, source_provider TEXT, raw_response_id INTEGER,
            created_at TEXT, UNIQUE(match_id, source_provider));
        INSERT INTO players VALUES (1, 'Alex Smith'), (2, 'Aaron Smith');
        INSERT INTO matches VALUES (1, 1, 2, '2026-01-01', NULL, NULL, 'ATP');
    ''')
    monkeypatch.setattr(tml, 'get_connection', lambda: conn)
    row = {'tourney_date': '20260101', 'winner_name': 'Aaron Smith',
           'loser_name': 'Alex Smith', 'score': '6-1 6-2', 'w_ace': '9', 'l_ace': '1'}
    assert match_pair_score('Aaron Smith', 'Alex Smith', 'Alex Smith', 'Aaron Smith') == (2.0, 'swapped')
    for _ in range(2):  # 重跑結果一樣
        assert tml._store_rows([row], {'2026-01-01'}) == (1, 0, 1, 0)
        stored = conn.execute('SELECT winner_player_id, score_json FROM match_results').fetchone()
        score = json.loads(stored['score_json'])
        assert stored['winner_player_id'] == 2  # Aaron 係 player B
        assert (score['player_a_sets'], score['player_b_sets']) == (0, 2)
        assert (score['player_a_aces'], score['player_b_aces']) == (1, 9)
    conn.close()
