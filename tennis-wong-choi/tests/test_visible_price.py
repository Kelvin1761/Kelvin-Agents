import sqlite3
from tennis_wc.select.visible_price import visible_price
from tennis_wc.select.featured import _pick_lines


def test_latest_capture_does_not_change_frozen_price():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('''CREATE TABLE market_captures (id INTEGER, match_id INTEGER, raw_response_id INTEGER,
      captured_at TEXT, source_provider TEXT, bookmaker TEXT, target_table TEXT, listed INTEGER);
      CREATE TABLE market_odds_snapshots (match_id INTEGER, raw_response_id INTEGER, source_provider TEXT,
      bookmaker TEXT, market_name TEXT, selection_name TEXT, odds REAL);
      INSERT INTO market_captures VALUES (1,1,10,'2026-12-04T12:00:00+00:00','sportsbet','Sportsbet','market_odds_snapshots',1);
      INSERT INTO market_odds_snapshots VALUES (1,10,'sportsbet','Sportsbet','Winner','A',1.44);''')
    p = dict(match_id=1, featured_at='2026-12-04T11:00:00+00:00', feed_market_name='Winner',
             feed_selection_name='A', odds=1.50, start_time_utc='2026-12-05T10:00:00+00:00', rank=1,
             market_key='first_set_winner')
    p['visible_price'] = visible_price(c, p)
    assert p['visible_price']['odds'] == 1.44 and p['odds'] == 1.50
    assert '凍結價 1.50' in '\n'.join(_pick_lines([p])) and '最新可見價 1.44' in '\n'.join(_pick_lines([p]))
    c.execute("INSERT INTO market_captures VALUES (2,1,11,'2026-12-04T13:00:00+00:00','sportsbet','Sportsbet','market_odds_snapshots',0)")
    assert visible_price(c, p)['status'] == 'withdrawn'
    p['featured_at'] = '2026-12-04T14:00:00+00:00'
    assert visible_price(c, p)['status'] == 'unknown'


def test_tab_timeout_returns_unknown_instead_of_withdrawn():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('''CREATE TABLE raw_api_responses (id INTEGER, endpoint TEXT, response_json TEXT);
      CREATE TABLE market_captures (id INTEGER, match_id INTEGER, raw_response_id INTEGER,
      captured_at TEXT, source_provider TEXT, bookmaker TEXT, target_table TEXT, listed INTEGER);
      CREATE TABLE market_odds_snapshots (match_id INTEGER, raw_response_id INTEGER, source_provider TEXT,
      bookmaker TEXT, market_name TEXT, selection_name TEXT, odds REAL);
      INSERT INTO raw_api_responses VALUES (10, '/event-odds', '{"market_coverage":{"groups_failed":["Handicaps: TimeoutError"]}}');
      INSERT INTO raw_api_responses VALUES (11, '/event-odds', '{"market_coverage":{"groups_failed":[]}}');
      INSERT INTO market_captures VALUES (1,1,10,'2026-12-04T12:00:00+00:00','sportsbet','Sportsbet','market_odds_snapshots',1);''')
    p = dict(match_id=1, featured_at='2026-12-04T11:00:00+00:00',
             feed_market_name='Game Handicap', feed_selection_name='A -2.5')
    assert visible_price(c, p)['status'] == 'unknown'
    c.execute("INSERT INTO market_captures VALUES (2,1,11,'2026-12-04T12:30:00+00:00','sportsbet','Sportsbet','market_odds_snapshots',1)")
    assert visible_price(c, p)['status'] == 'withdrawn'
    from tennis_wc.store.payload_archive import compact_payloads
    compact_payloads(c, 'raw_response', 'id=11')
    assert visible_price(c, p)['status'] == 'withdrawn'


def test_missing_http_link_skipped_group_returns_unknown_instead_of_withdrawn():
    c = sqlite3.connect(':memory:')
    c.row_factory = sqlite3.Row
    c.executescript('''CREATE TABLE raw_api_responses (id INTEGER, endpoint TEXT, response_json TEXT);
      CREATE TABLE market_captures (id INTEGER, match_id INTEGER, raw_response_id INTEGER,
      captured_at TEXT, source_provider TEXT, bookmaker TEXT, target_table TEXT, listed INTEGER);
      CREATE TABLE market_odds_snapshots (match_id INTEGER, raw_response_id INTEGER, source_provider TEXT,
      bookmaker TEXT, market_name TEXT, selection_name TEXT, odds REAL);
      INSERT INTO raw_api_responses VALUES (10, '/event-odds', '{"market_coverage":{"groups_failed":[],"groups_skipped":["Top Markets","Handicaps"]}}');
      INSERT INTO raw_api_responses VALUES (11, '/event-odds', '{"market_coverage":{"groups_failed":[],"groups_skipped":["Top Markets","Match Betting","Set 1 Game Markets"]}}');
      INSERT INTO market_captures VALUES (1,1,10,'2026-12-04T12:00:00+00:00','sportsbet','Sportsbet','market_odds_snapshots',1);''')
    p = dict(match_id=1, featured_at='2026-12-04T11:00:00+00:00',
             feed_market_name='Game Handicap', feed_selection_name='A -2.5')
    assert visible_price(c, p)['status'] == 'unknown'
    c.execute("INSERT INTO market_captures VALUES (2,1,11,'2026-12-04T12:30:00+00:00','sportsbet','Sportsbet','market_odds_snapshots',1)")
    assert visible_price(c, p)['status'] == 'withdrawn'
    c.execute("INSERT INTO raw_api_responses VALUES (12, '/event-odds', '{\"market_coverage\":{\"groups_failed\":[],\"groups_skipped\":null}}')")
    c.execute("INSERT INTO market_captures VALUES (3,1,12,'2026-12-04T12:45:00+00:00','sportsbet','Sportsbet','market_odds_snapshots',1)")
    assert visible_price(c, p)['status'] == 'unknown'
