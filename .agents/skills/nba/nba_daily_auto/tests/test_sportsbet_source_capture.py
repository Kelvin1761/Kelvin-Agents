"""Synthetic Sportsbet source-projection capture; no network or live data."""
import copy
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / 'nba_data_extractor/scripts'
sys.path.insert(0, str(SCRIPTS))
import claw_sportsbet_odds as claw


def book():
    return {'markets': {'m1': {'name': 'Synthetic Player - Points', 'eventId': 123,
                                'outcomeIds': [11, 12]},
                        'm2': {'name': 'Match Betting', 'eventId': 123, 'outcomeIds': [13]},
                        'other': {'name': 'Match Betting', 'eventId': 999, 'outcomeIds': [14]}},
            'outcomes': {'11': {'name': 'Over', 'handicap': {'display': '+22.5'}, 'winPrice': {'num': 9, 'den': 10}},
                         '12': {'name': 'Under', 'handicap': {'display': '+22.5'}, 'winPrice': {'num': 10, 'den': 10}},
                         '13': {'name': 'Boston Celtics', 'winPrice': 1.7},
                         '14': {'name': 'Boston Celtics', 'winPrice': 5.0}}}


def capture(extractor, payload, *, event=123, at='2026-12-19T01:00:02+00:00'):
    parsed = extractor._parse_normalized_markets(payload, event)
    formatted = extractor._format_as_sportsbet('synthetic', 'BOS', 'LAL', extractor._clean_markets(parsed), {'event_id': event})
    return formatted, extractor._research_source_capture(payload, event, at, parsed, formatted)


def test_projection_binds_one_response_time_and_normalized_odds():
    ex = claw.SportsbetNBAExtractor(); formatted, receipt = capture(ex, book())
    assert receipt['response_completed_at_utc'] == '2026-12-19T01:00:02+00:00'
    assert receipt['event_id'] == '123' and receipt['source'] == 'sportsbet_response_projection'
    over = next(x for x in receipt['source_rows'] if x['outcome_id'] == '11')
    assert over == {'market_id': 'm1', 'outcome_id': '11', 'market': 'Synthetic Player - Points',
                    'selection': 'Over +22.5', 'source_price': {'num': 9, 'den': 10}, 'normalized_price': '1.9'}
    assert formatted['player_props']['points']['Synthetic Player']['lines']['22.5'] == '1.9'
    assert all(x['outcome_id'] != '14' for x in receipt['source_rows'])
    normal = {k: formatted.get(k) for k in ('game_lines', 'player_props', 'player_props_two_way')}
    digest = hashlib.sha256(json.dumps(normal, sort_keys=True, ensure_ascii=False,
                                      separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    assert receipt['normalized_odds_sha256'] == digest
    assert datetime.fromisoformat(receipt['response_completed_at_utc']).utcoffset() is not None
    assert not any(k in json.dumps(receipt).lower() for k in ('cookie', 'authorization', 'html', 'headers'))


def test_duplicate_source_and_missing_event_do_not_forge_binding():
    ex = claw.SportsbetNBAExtractor(); payload = book()
    payload['markets']['duplicate'] = {'name': 'Synthetic Player - Points', 'eventId': 123, 'outcomeIds': [11]}
    _, receipt = capture(ex, payload)
    assert all(x['outcome_id'] != '11' for x in receipt['source_rows'])
    assert receipt['ambiguous_rows_omitted'] >= 1
    payload = book(); payload['markets']['m1'].pop('eventId')
    _, receipt = capture(ex, payload)
    assert all(x['market_id'] != 'm1' for x in receipt['source_rows'])
    _, absent = capture(ex, book(), event=None)
    assert absent is None


def test_traversal_actual_get_clock_and_optional_failure_do_not_change_odds():
    payload = book()
    html = 'window.__PRELOADED_STATE__ = ' + json.dumps({'entities': {'sportsbook': payload}}) + ';\n'
    match = [{'game_name': 'Boston Celtics at Los Angeles Lakers', 'url': 'https://example.invalid', 'event_id': 123}]
    ex = claw.SportsbetNBAExtractor()
    with mock.patch.object(ex.session, 'get', return_value=mock.Mock(text=html)):
        out = ex.traverse_and_extract(match)['BOS_LAL']
    assert out['research_source_capture']['response_completed_at_utc'] == out['research_markets']['captured_at']
    assert out['research_source_capture']['event_id'] == '123'
    ex2 = claw.SportsbetNBAExtractor()
    with mock.patch.object(ex2.session, 'get', return_value=mock.Mock(text=html)), \
         mock.patch.object(ex2, '_research_source_capture', side_effect=RuntimeError('synthetic')):
        without = ex2.traverse_and_extract(match)['BOS_LAL']
    assert 'research_source_capture' not in without
    for obj in (out, without):
        for k in ('research_source_capture', 'research_markets', 'captured_at_utc', 'extraction_time'):
            obj.pop(k, None)
    assert out == without


def test_reuse_in_even_an_ignored_market_cannot_confirm_outcome():
    ex = claw.SportsbetNBAExtractor()
    for extra in ({"name": "Other", "eventId": 123},
                  {"name": "Match Betting", "eventId": 999},
                  {"name": "Match Betting", "eventId": 123, "active": False}):
        payload = book()
        payload["markets"]["bad"] = dict(extra, outcomeIds=["11"])
        _, receipt = capture(ex, payload)
        assert receipt["ambiguous_rows_omitted"] >= 1
        assert {r["outcome_id"] for r in receipt["source_rows"]} == {"12", "13"}


def test_direct_outcome_and_market_references_must_agree():
    ex = claw.SportsbetNBAExtractor()
    for entity, key, value in [
            ("outcome","eventId",999),("outcome","eventId",None),
            ("outcome","marketId","m2"),("outcome","marketId",None),
            ("outcome","id",12),("market","id","other")]:
        payload = book()
        target = payload["outcomes"]["11"] if entity == "outcome" else payload["markets"]["m1"]
        target[key] = value
        _, receipt = capture(ex, payload)
        assert not any(r["outcome_id"] == "11" for r in receipt["source_rows"])
    payload = book()
    payload["outcomes"]["11"].update(eventId="123", marketId="m1", id=11)
    _, receipt = capture(ex, payload)
    assert any(r["outcome_id"] == "11" for r in receipt["source_rows"])


def test_detect_duplicate_leg_even_if_one_source_fails_the_proof():
    ex = claw.SportsbetNBAExtractor()
    for error in ("reused", "wrong_event", "market_id", "outcome_id", "wrong_price"):
        payload = book()
        payload["markets"]["other"] = {"name":"Match Betting", "eventId":123, "outcomeIds":[15]}
        item = payload["outcomes"]["15"] = dict(payload["outcomes"]["13"])
        if error == "reused":
            payload["markets"]["ignored"] = {"name":"Other","eventId":999,"outcomeIds":[15]}
        elif error == "wrong_event":
            item["eventId"] = 999
        elif error == "market_id":
            payload["markets"]["other"]["id"] = "m2"
        elif error == "outcome_id":
            item["id"] = 13
        elif error == "wrong_price":
            item["winPrice"] = {"num":"7", "den":"10"}
        formatted, receipt = capture(ex, payload)
        assert receipt["ambiguous_rows_omitted"] >= 1
        assert {r["outcome_id"] for r in receipt["source_rows"]} == {"11","12"}
        assert formatted["player_props"]["points"]["Synthetic Player"]["lines"]["22.5"] == "1.9"
