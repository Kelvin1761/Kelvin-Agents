import json
import sqlite3
from datetime import timedelta

import pytest

from tennis_wc.select.clean_price import clean_prematch_prices


@pytest.fixture
def conn():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('''CREATE TABLE players(id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE matches(id INTEGER PRIMARY KEY, match_date TEXT, player_a_id INT, player_b_id INT,
            start_time_utc TEXT, fixture_status TEXT DEFAULT 'ACTIVE', market_event_id TEXT);
        CREATE TABLE player_aliases(alias_norm TEXT PRIMARY KEY, canonical_player_id INT);
        CREATE TABLE match_results(id INTEGER PRIMARY KEY, match_id INT, winner_player_id INT, score_json TEXT);
        CREATE TABLE raw_api_responses(id INTEGER PRIMARY KEY, response_json TEXT);
        CREATE TABLE odds_snapshots(id INTEGER PRIMARY KEY, event_id TEXT, match_id INT, bookmaker TEXT, market TEXT,
            player_a_odds REAL, player_b_odds REAL, raw_response_id INT, fetched_at TEXT);
        INSERT INTO players VALUES (1,'Anna Smith'),(2,'Mia Jones'),(3,'Tie Break'),(4,'Net Cord');''')
    return c


def add(c, mid, *, odds=(1.5, 2.6), raw=(1.5, 2.6), names=('Anna Smith', 'Mia Jones'), start='2026-12-01T10:00:00Z',
        raw_start='2026-12-01T10:00:00Z', fetched='2026-12-01T01:00:00Z', raw_event=None, status='ACTIVE', players=(1, 2), event=None):
    c.execute('INSERT INTO matches VALUES (?,?,?,?,?,?,NULL)', (mid, '2026-12-01', *players, start, status))
    event_id = event or str(mid)
    event = {'event_id': raw_event or event_id, 'market': 'match_winner', 'player_a_name': names[0], 'player_b_name': names[1],
             'player_a_odds': raw[0], 'player_b_odds': raw[1], 'start_time_utc': raw_start}
    c.execute('INSERT INTO raw_api_responses VALUES (?,?)', (mid, json.dumps([event])))
    c.execute('INSERT INTO odds_snapshots VALUES (?,?,?,?,?,?,?,?,?)',
              (mid * 10, event_id, mid, 'Sportsbet', 'match_winner', *odds, mid, fetched))


def only(c, **kw):
    prices, dropped = clean_prematch_prices(c, '2026-12-01', **kw)
    return prices, dict(dropped)


def test_first_snapshot_is_used(conn):
    add(conn, 1)
    conn.execute("INSERT INTO odds_snapshots VALUES (99,'1',1,'Sportsbet','match_winner',9,1.1,1,'2026-12-01T12:00:00Z')")
    prices, dropped = only(conn)
    assert dropped == {} and prices[1]['odds_id'] == 10
    assert (prices[1]['a'], prices[1]['b']) == (1.5, 2.6)
    assert prices[1]['p_market'] == pytest.approx((1 / 1.5) / (1 / 1.5 + 1 / 2.6))


def test_page_listing_players_the_other_way_is_fine(conn):
    add(conn, 1, names=('Mia Jones', 'Anna Smith'), raw=(2.6, 1.5))
    assert only(conn)[1] == {}


@pytest.mark.parametrize('kw,reason', [
    ({'odds': (2.6, 1.5)}, 'flipped'),
    ({'names': ('Mia Jones', 'Anna Smith')}, 'flipped'),
    ({'odds': (1.5, 2.7)}, 'bad_price'),
    ({'odds': (1.0, 2.6), 'raw': (1.0, 2.6)}, 'bad_price'),
    ({'names': ('Anna Smith', 'Eva Brown')}, 'identity'),
    ({'start': None, 'raw_start': None}, 'no_start'),
    ({'raw_start': '2026-12-01T00:30:00Z'}, 'in_play'),
    ({'start': None, 'raw_start': '2026-12-01T00:30:00Z'}, 'in_play'),
    ({'fetched': '2026-12-01T10:00:00Z'}, 'in_play'),
    ({'raw_event': 'other'}, 'no_raw'),
    ({'status': 'DISPUTED'}, 'disputed'),
])
def test_dropped_with_reason(conn, kw, reason):
    add(conn, 1, **kw)
    assert only(conn) == ({}, {reason: 1})


def test_conflicting_winners_and_lead_time(conn):
    add(conn, 1)
    add(conn, 2, fetched='2026-12-01T09:30:00Z', players=(3, 4), names=('Tie Break', 'Net Cord'))
    conn.executemany('INSERT INTO match_results(match_id,winner_player_id) VALUES (1,?)', [(1,), (2,)])
    assert only(conn, min_lead=timedelta(hours=1)) == ({}, {'disputed': 1, 'in_play': 1})
    assert list(only(conn)[0]) == [2]


def test_same_match_under_two_ids_counts_once(conn):
    add(conn, 1)
    add(conn, 2, fetched='2026-12-01T02:00:00Z')          # 同日同一對手
    prices, dropped = only(conn)
    assert list(prices) == [1] and dropped == {}
    # 兩個編號勝方唔同 → 成場剔走
    conn.executemany('INSERT INTO match_results(match_id,winner_player_id) VALUES (?,?)', [(1, 1), (2, 2)])
    assert only(conn) == ({}, {'disputed': 1})


def test_selection_names_beat_page_title(conn):
    add(conn, 1)
    page = json.loads(conn.execute('SELECT response_json FROM raw_api_responses').fetchone()[0])
    market = {'market_key': 'match_winner', 'selections': [{'selection_name': 'Anna Smith', 'odds': 1.5},
                                                            {'selection_name': 'Eva Brown', 'odds': 2.6}]}
    page[0]['markets'] = [market]
    conn.execute('UPDATE raw_api_responses SET response_json=?', (json.dumps(page),))
    assert only(conn) == ({}, {'identity': 1})
    market['selections'][1]['selection_name'] = 'Mia Jones'
    page[0]['player_b_name'] = 'Typo Name'
    conn.execute('UPDATE raw_api_responses SET response_json=?', (json.dumps(page),))
    assert only(conn)[1] == {}


def test_doubles_price_and_negative_lead_are_refused(conn):
    add(conn, 1, names=('Anna Smith / Eva Brown', 'Mia Jones / Zoe Lee'))
    assert only(conn) == ({}, {'identity': 1})
    with pytest.raises(ValueError):
        only(conn, min_lead=timedelta(minutes=-1))


def test_first_price_before_the_fixture_was_linked(conn):
    add(conn, 1)
    # 未連接賽程嗰陣已經抓過（頁面次序 Mia 行先）→ 用呢個首價，按 fixture 擺返正
    page = [{'event_id': '1', 'market': 'match_winner', 'player_a_name': 'Mia Jones', 'player_b_name': 'Anna Smith',
             'player_a_odds': 3.0, 'player_b_odds': 1.4, 'start_time_utc': '2026-12-01T10:00:00Z'}]
    conn.execute('INSERT INTO raw_api_responses VALUES (90,?)', (json.dumps(page),))
    conn.execute("INSERT INTO odds_snapshots VALUES (2,'1',NULL,'Sportsbet','match_winner',3.0,1.4,90,'2026-11-30T01:00:00Z')")
    prices, _ = only(conn)
    assert (prices[1]['odds_id'], prices[1]['a'], prices[1]['b']) == (2, 1.4, 3.0)


def test_chain_of_three_ids_is_one_match(conn):
    conn.execute("INSERT INTO players VALUES (5,'Smith Anna Maria'),(6,'Mia Jones')")
    add(conn, 1, event='E1')
    add(conn, 2, event='E2', start='2026-12-01T11:00:00Z')                                  # 同 1 同日同對手
    add(conn, 3, event='E2', players=(6, 5))                                                # 同 2 同賽事編號同球員
    assert list(only(conn)[0]) == [1]
    conn.executemany('INSERT INTO match_results(match_id,winner_player_id) VALUES (?,?)', [(1, 1), (3, 3)])
    assert only(conn) == ({}, {'disputed': 1})


def test_conflicting_id_without_any_price_still_counts(conn):
    add(conn, 1)
    conn.execute("INSERT INTO matches VALUES (5,'2026-12-01',2,1,NULL,'ACTIVE',NULL)")
    conn.executemany('INSERT INTO match_results(match_id,winner_player_id) VALUES (?,?)', [(1, 1), (5, 2)])
    assert only(conn) == ({}, {'disputed': 1})


def test_shared_surname_is_not_identity_but_alias_is(conn):
    add(conn, 1, names=('Bo Smith', 'Mia Jones'))
    assert only(conn) == ({}, {'identity': 1})
    conn.execute("INSERT INTO player_aliases VALUES ('bo smith',1)")
    assert only(conn)[1] == {}


def test_shared_event_id_with_other_players_is_another_match(conn):
    add(conn, 1, event='E')
    add(conn, 2, event='E', players=(3, 4), names=('Tie Break', 'Net Cord'))
    conn.executemany('INSERT INTO match_results(match_id,winner_player_id) VALUES (?,?)', [(1, 1), (2, 3)])
    assert sorted(only(conn)[0]) == [1, 2] and only(conn)[1] == {}


def test_unlinked_snapshot_goes_only_to_the_match_on_its_page(conn):
    add(conn, 1, event='E')
    add(conn, 2, event='E', players=(3, 4), names=('Tie Break', 'Net Cord'))
    conn.execute('INSERT INTO raw_api_responses SELECT 90, response_json FROM raw_api_responses WHERE id=2')
    conn.execute("INSERT INTO odds_snapshots VALUES (2,'E',NULL,'Sportsbet','match_winner',1.5,2.6,90,'2026-11-30T01:00:00Z')")
    prices, _ = only(conn)
    assert (prices[1]['odds_id'], prices[2]['odds_id']) == (10, 2)


@pytest.mark.parametrize('a,b', [('Aahan Aahan', 'Mia Jones'), ('Neel/Olmos', 'Cho/Cho')])
def test_repeated_words_in_a_name(conn, a, b):
    conn.execute('INSERT INTO players VALUES (7,?),(8,?)', (a, b))
    add(conn, 1, players=(7, 8), names=(a, b))
    assert only(conn)[1] == {}


@pytest.mark.parametrize('inner', [{'event': {'status': 'SUSPENDED'}}, {'market': {'active': False}}])
def test_suspended_market_is_dropped(conn, inner):
    add(conn, 1)
    page = json.loads(conn.execute('SELECT response_json FROM raw_api_responses').fetchone()[0])
    page[0]['raw'] = inner
    conn.execute('UPDATE raw_api_responses SET response_json=?', (json.dumps(page),))
    assert only(conn) == ({}, {'suspended': 1})


def test_other_id_of_the_same_match_counts_even_days_apart(conn):
    conn.execute("INSERT INTO players VALUES (5,'Smith Anna Maria')")
    add(conn, 1, event='E')
    add(conn, 2, event='E', players=(5, 2))
    conn.execute("UPDATE matches SET match_date='2026-12-03' WHERE id=2")
    conn.executemany('INSERT INTO match_results(match_id,winner_player_id) VALUES (?,?)', [(1, 1), (2, 5)])
    assert list(clean_prematch_prices(conn, '2026-12-01', '2026-12-01')[0]) == [1]      # 同一個人兩個編號，唔係衝突
    conn.execute("UPDATE matches SET start_time_utc='2026-12-01T00:30:00Z' WHERE id=2")
    assert clean_prematch_prices(conn, '2026-12-01', '2026-12-01') == ({}, {'in_play': 1})
    conn.execute('UPDATE match_results SET winner_player_id=2 WHERE match_id=2')
    assert clean_prematch_prices(conn, '2026-12-01', '2026-12-01') == ({}, {'disputed': 1})


def test_replay_only_uses_a_verified_price_available_at_decision(conn):
    from tennis_wc.model.features import feature_builder as fb

    from tennis_wc.store.markets import ensure_market_captures
    ensure_market_captures(conn)
    conn.execute('CREATE TABLE fixture_observations(match_id INTEGER,fixture_json TEXT,observed_at TEXT)')
    conn.execute('ALTER TABLE odds_snapshots ADD COLUMN created_at TEXT')
    conn.execute('ALTER TABLE raw_api_responses ADD COLUMN created_at TEXT')
    conn.execute('ALTER TABLE raw_api_responses ADD COLUMN fetched_at TEXT')
    conn.execute("ALTER TABLE raw_api_responses ADD COLUMN provider_name TEXT DEFAULT 'sportsbet'")
    conn.execute("ALTER TABLE raw_api_responses ADD COLUMN endpoint TEXT DEFAULT '/odds'")
    conn.execute("INSERT INTO matches VALUES (1,'2026-12-01',1,2,'2026-12-01T10:00:00Z','ACTIVE',NULL)")
    raw = dict(event_id='1', player_a_name='Anna Smith', player_b_name='Mia Jones',
               player_a_odds=1.5, player_b_odds=2.6)
    t = '2026-12-01T07:00:00Z'
    conn.execute('INSERT INTO raw_api_responses(id,response_json,created_at,fetched_at) VALUES (1,?,?,?)', (json.dumps(raw), t, t))
    conn.execute("INSERT INTO odds_snapshots VALUES (1,'1',1,'Sportsbet','match_winner',1.5,2.6,1,?,?)", (t,t))
    def replay(clock):
        return fb._replay_market(conn, 1, '2026-12-01', clock)
    assert replay('2026-12-01T06:59:59Z')['errors']
    assert replay(t)['errors']
    decision = '2026-12-01T18:00:01+11:00'
    good = replay(decision)
    assert good['errors'] == [] and good['player_a_odds']['value'] == 1.5
    conn.execute("INSERT INTO odds_snapshots VALUES (2,'1',1,'Sportsbet','match_winner',5,1.1,1,?,?)",
                 ('2026-12-01T10:01:00Z', '2026-12-01T10:01:00Z'))
    assert replay(decision) == good
    for col in ('odds_snapshots.created_at', 'raw_api_responses.fetched_at', 'raw_api_responses.created_at'):
        table, field = col.split('.')
        conn.execute(f"UPDATE {table} SET {field}='2026-12-01T07:01:00Z' WHERE id=1")
        assert replay(decision)['errors']
        conn.execute(f'UPDATE {table} SET {field}=? WHERE id=1', (t,))
    for clock in ('not a time', '2026-12-01T07:30:00', '2026-12-01T10:00:00Z'):
        assert replay(clock)['errors']
    conn.execute("UPDATE odds_snapshots SET player_a_odds=2.6,player_b_odds=1.5 WHERE id=1")
    assert replay(decision)['errors']
    conn.execute('DELETE FROM raw_api_responses')
    assert replay(decision)['errors']


def test_verified_opening_price_survives_lossless_receipt_compaction(conn, monkeypatch):
    from tennis_wc.store.payload_archive import compact_payloads

    add(conn, 1)
    before = only(conn)
    assert before[0][1]['a'] == 1.5
    compact_payloads(conn, 'raw_response', 'id=?', (1,))
    assert only(conn) == before
    from tennis_wc.select import clean_price
    def unreadable(*args):
        raise clean_price.PayloadArchiveError("missing retained body")
    monkeypatch.setattr(clean_price, "read_payload", unreadable)
    assert only(conn) == ({}, {"no_raw": 1})
