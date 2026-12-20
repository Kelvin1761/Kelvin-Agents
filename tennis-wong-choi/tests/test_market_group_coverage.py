"""Only in-memory synthetic receipts; no external feeds or real data."""
import json
import sqlite3

import pytest
from tennis_wc import monitor


@pytest.fixture
def db():
    c = sqlite3.connect(':memory:')
    c.execute('CREATE TABLE matches (id INTEGER, match_date TEXT, market_event_id TEXT)')
    c.execute('CREATE TABLE raw_api_responses (id INTEGER, provider_name TEXT, endpoint TEXT, response_json TEXT, fetched_at TEXT, status_code INTEGER DEFAULT 200)')
    c.execute('CREATE TABLE market_captures (raw_response_id INTEGER, match_id INTEGER, event_id TEXT, source_provider TEXT, target_table TEXT, listed INTEGER)')
    c.executemany('INSERT INTO matches (id,match_date) VALUES (?,?)', [(1, '2026-12-20'), (2, '2026-12-21')])
    yield c
    c.close()


def receipt(c, rid, match, event, *, fetched='2026-12-19T10:00:00Z', coverage=None, capture=True):
    if coverage is None:
        coverage = {'num_markets': 10, 'page_markets': 2, 'group_markets_added': 1, 'groups_failed': []}
    body = json.dumps({'event_id': event, 'market_coverage': coverage})
    c.execute('INSERT INTO raw_api_responses (id,provider_name,endpoint,response_json,fetched_at) VALUES (?,?,?,?,?)', (rid, 'sportsbet', '/event-odds', body, fetched))
    c.execute("UPDATE matches SET market_event_id=? WHERE id=?", (event, match))
    if capture:
        c.execute("INSERT INTO market_captures VALUES (?,?,?,'sportsbet','market_odds_snapshots',1)", (rid, match, event))
    return {'raw_id': rid, 'match_id': match, 'event_id': event, 'success': True}


def check(c, attempts, day='2026-12-20'):
    detail = {}
    result = monitor.market_group_coverage(c, day, monitor.MIN_MARKET_COVERAGE, attempts, detail)
    return result, detail


def test_prior_utc_date_for_tomorrow_and_sydney_09(db):
    for n, fetched in enumerate(('2026-12-19T10:00:00Z', '2026-12-19T22:00:00Z'), 1):
        attempt = receipt(db, n, 1, 'event-a', fetched=fetched)
        warnings, info = check(db, [attempt])
        assert warnings[0]['source'] == 'sportsbet_market_coverage'
        assert warnings[0]['coverage'] == .3
        assert info == {'code': 'observed', 'expected_events': 1, 'verified_events': 1, 'unknown_events': 0}


def test_wrong_event_match_date_and_unbound_are_unknown(db):
    wrong_day = receipt(db, 1, 2, 'other')
    wrong_event = receipt(db, 2, 1, 'right') | {'event_id': 'wrong'}
    unbound = receipt(db, 3, 1, 'third', capture=False)
    for attempt in (wrong_day, wrong_event, unbound):
        warnings, info = check(db, [attempt])
        assert warnings == [] and info['code'] == 'unverified' and info['unknown_events'] == 1


def test_latest_retry_only_and_final_failure_unknown(db):
    first = receipt(db, 1, 1, 'event-a')
    second = receipt(db, 2, 1, 'event-a', coverage={'num_markets': 10, 'page_markets': 10,
                                                    'group_markets_added': 0, 'groups_failed': []})
    warnings, info = check(db, [first, second])
    assert not warnings and info['verified_events'] == 1 and info['code'] == 'observed'
    final_failed = {'raw_id': None, 'match_id': 1, 'event_id': 'event-a', 'success': False}
    warnings, info = check(db, [first, final_failed])
    assert not warnings and info['code'] == 'unverified' and info['unknown_events'] == 1


def test_malformed_empty_and_mixed_partial_not_healthy(db):
    no_block = receipt(db, 1, 1, 'a', coverage={})
    warnings, info = check(db, [no_block])
    assert not warnings and info['code'] == 'unverified'
    good = receipt(db, 2, 1, 'b')
    missing = {'raw_id': None, 'match_id': 99, 'event_id': 'c', 'success': False}
    warnings, info = check(db, [good, missing])
    assert warnings and info['code'] == 'partial' and info['verified_events'] == 1 and info['unknown_events'] == 1
    assert check(db, [])[1]['code'] == 'unverified'
    assert check(db, None)[1]['code'] == 'unverified'


def test_ambiguous_fixture_and_raw_reuse_are_unknown(db):
    a = receipt(db, 1, 1, 'a')
    b = receipt(db, 2, 1, 'b')
    assert check(db, [a, b])[1]['unknown_events'] == 2
    # Same raw id cannot stand for two fixtures, even if bad data claims so.
    db.execute("INSERT INTO market_captures VALUES (1,2,'a','sportsbet','market_odds_snapshots',1)")
    db.execute("UPDATE matches SET match_date='2026-12-20' WHERE id=2")
    other = {'raw_id': 1, 'match_id': 2, 'event_id': 'a', 'success': True}
    assert check(db, [a, other])[1]['unknown_events'] == 2


def test_enrichment_receipts_flow_to_coverage_with_same_event(db, monkeypatch):
    from tennis_wc.sources import ingest_odds
    from types import SimpleNamespace
    db.row_factory = sqlite3.Row
    db.execute('ALTER TABLE raw_api_responses ADD COLUMN entity_type TEXT')
    db.execute('ALTER TABLE raw_api_responses ADD COLUMN entity_external_id TEXT')
    db.execute('CREATE TABLE odds_snapshots (event_id TEXT,match_id INTEGER,source_provider TEXT,raw_response_id INTEGER)')
    db.execute('INSERT INTO raw_api_responses (id,provider_name,endpoint,response_json,fetched_at,entity_type,entity_external_id) VALUES (?,?,?,?,?,?,?)',
               (10, 'sportsbet', '/odds', json.dumps([{'event_id': 'event-a'}]), '2026-12-19T10:00:00Z', 'odds', '2026-12-20'))
    db.execute("INSERT INTO odds_snapshots VALUES ('event-a',1,'sportsbet',10)")
    receipt(db, 20, 1, 'event-a')
    monkeypatch.setattr(ingest_odds, 'get_connection', lambda: db)
    monkeypatch.setattr(ingest_odds, 'get_odds_provider', lambda: SimpleNamespace(fetch_event_odds=lambda *a: None))
    def fake_ingest(event_ref, match_id, *, receipt_ids):
        receipt_ids.append(20)
        return 1
    monkeypatch.setattr(ingest_odds, 'ingest_event_odds', fake_ingest)
    audit = ingest_odds.enrich_sportsbet_event_markets('2026-12-20')
    assert audit['events'] == audit['enriched'] == 1
    assert audit['receipt_attempts'] == [{'raw_id': 20, 'match_id': 1, 'event_id': 'event-a', 'success': True}]
    warnings, info = check(db, audit['receipt_attempts'])
    assert warnings[0]['coverage'] == .3 and info['verified_events'] == 1


def test_raw_event_identity_cannot_be_borrowed_from_capture(db):
    attempt = receipt(db, 1, 1, 'a')
    db.execute('UPDATE raw_api_responses SET response_json=? WHERE id=1',
               (json.dumps({'event_id': 'different', 'market_coverage': {
                   'num_markets': 10, 'page_markets': 1, 'group_markets_added': 0, 'groups_failed': []}}),))
    warnings, info = check(db, [attempt])
    assert not warnings and info['code'] == 'unverified' and info['unknown_events'] == 1


def test_bad_attempt_cannot_mask_real_low_coverage(db):
    a = receipt(db, 1, 1, "a")
    warnings, info = check(db, [a, {"match_id": None}])
    assert info["unbound_attempts"] == 1 and info["code"] == "partial"
    assert warnings[0]["coverage"] == .3


@pytest.mark.parametrize("change", ["failure", "overshoot", "too_deep", "overflow"])
def test_unknown_receipt_cannot_inflate_coverage(db, change):
    a = receipt(db, 1, 1, "a")
    if change == "stale":
        db.execute("UPDATE matches SET market_event_id='new' WHERE id=1")
    elif change == "failure":
        db.execute("UPDATE raw_api_responses SET status_code=503 WHERE id=1")
    elif change == "overshoot":
        a = receipt(db, 2, 1, "a", coverage={"num_markets": 2, "page_markets": 2,
                                            "group_markets_added": 1, "groups_failed": []})
    elif change == "too_deep":
        db.execute("UPDATE raw_api_responses SET response_json=?", ("[" * 4000 + "]" * 4000,))
    else:
        a["raw_id"] = 2**80
    warnings, info = check(db, [a])
    assert not warnings and info["code"] == "unverified" and info["unknown_events"] == 1


def test_one_event_cannot_be_counted_for_two_matches(db):
    db.execute("UPDATE matches SET match_date='2026-12-20'")
    first, second = receipt(db, 1, 1, "a"), receipt(db, 2, 2, "a")
    assert check(db, [first, second])[1]["unknown_events"] == 2


def test_fixture_feed_id_does_not_mask_bookmaker_coverage(db):
    attempt = receipt(db, 1, 1, 'bookmaker-1')
    db.execute("UPDATE matches SET market_event_id='espn-1' WHERE id=1")
    warnings, info = check(db, [attempt])
    assert warnings[0]['coverage'] == .3
    assert info['verified_events'] == 1
