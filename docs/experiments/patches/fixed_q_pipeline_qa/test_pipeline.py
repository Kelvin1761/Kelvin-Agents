"""Synthetic-only integration: no live calls, production records, or scoring."""
import copy
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
for p in (ROOT / '.agents/skills/au_racing', ROOT / '.agents/skills/au_racing/au_daily_auto',
          ROOT / '.agents/skills/shared_racing/scripts', ROOT / 'Horse_Racing_Dashboard/backend'):
    sys.path.insert(0, str(p))
import sb_exotic_price as sb
import au_exotic_shadow as shadow
import au_exotic_settlement as settlement
from fixed_q_evidence import validate
from services import au_exotic_display as display, ticket_display as tickets

NOW = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
START = NOW + timedelta(minutes=30)
NAMES = ['Alpha', 'Beta', 'Gamma', 'Delta']


def make_event():
    return {'id': 123, 'raceNumber': 2, 'startTime': int(START.timestamp()), 'externalId': 'event',
            'markets': [{'name': 'Win or Place', 'selections': [
                {'runnerNumber': i, 'name': name, 'statusCode': 'A',
                 'prices': [{'priceCode': 'L', 'winPrice': 3.0 + i}]} for i, name in enumerate(NAMES, 1)]}],
            'srmExoticsMarketList': [{'name': 'Top 2', 'externalId': 'top2', 'selections': [
                {'name': name, 'externalId': f'outcome-{i}'} for i, name in enumerate(NAMES, 1)]}]}


def race():
    return {'status': 'ok', 'source': 'early_market', 'field_source': 'sb_status',
            'sealed_at': NOW.isoformat(), 'race_start': START.isoformat(),
            'quote_captured_at': NOW.isoformat(), 'odds_sha256': 'a' * 64, 'code_sha256': 'b' * 64,
            'runners': [{'no': i, 'name': name} for i, name in enumerate(NAMES, 1)],
            'Q': [{'combo': [1, 2], 'p': .3}], 'Exacta': [], 'Trifecta': [], 'Duet': []}


def produce(monkeypatch, event=None, *, clock=lambda: NOW, response=None, result=None):
    event = event or make_event()
    result, calls = result or race(), []
    discovery = {'dates': [{'sections': [{'raceType': 'horse', 'meetings': [
        {'regionName': 'Australia', 'name': 'Test', 'events': [{'id': 123, 'raceNumber': 2}]}]}]}]}
    def request(url, body=None):
        calls.append((url, body))
        if 'AllRacing/' in url: return discovery
        if 'RacecardWithContext' in url: return {'racecardEvent': copy.deepcopy(event)}
        return response if response is not None else {'price': {'quotationId': 'q-1',
                                                  'minimumPrice': {'numerator': 4, 'denominator': 1}}}
    # Preserve the real shared request limiter and call graph while intercepting transport.
    monkeypatch.setattr(sb, 'RaceRequests', lambda **kw: original(**kw, request=request, sleep=lambda _: None))
    shadow._price_combinations(result, Path('2026-12-19 Test Race 2-2'), 2, START, clock)
    return result, calls


original = sb.RaceRequests


def render(monkeypatch, race_data, *, at=NOW, venue='Test'):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return at
    monkeypatch.setattr(display, 'datetime', Clock)
    field = {i: {'horse_name': name} for i, name in enumerate(NAMES, 1)}
    race_view = {'race_number': 2, 'horses': [{'horse_number': i, **v} for i, v in field.items()]}
    display.attach_au_exotic(race_view, Path('2026-12-19 Test Race 2-2'), 2,
                             board={'races': {'2': race_data}})
    dist = {'Q': {(1, 2): .3}, 'QP': {(1, 2): .5}, 'Trifecta': {(1, 2, 3): .1}}
    output = tickets._attach_prices(race_view, field, dist, START, 'au', None,
                                    meta={'date': '2026-12-19', 'venue': venue}, now=at)
    return race_view, output


def test_supplier_shape_to_verified_display_and_paper_price(monkeypatch):
    r, calls = produce(monkeypatch)
    assert len(calls) == 3 and calls[-1][1]['legSort'] == 'QN'
    assert calls[-1][1]['outcomesExternalIds'] == [
        {'marketExternalId': 'top2', 'outcomeExternalId': 'outcome-1'},
        {'marketExternalId': 'top2', 'outcomeExternalId': 'outcome-2'}]
    row = r['Q'][0]
    verified = validate(r['fixed_q_evidence'], r, row, day='2026-12-19', venue='Test', race_number=2)
    assert set(verified['odds']) == {1, 2, 3, 4}
    assert row['ev'] == pytest.approx(.3 * 5 - 1)
    assert row['bonus_conversion'] == pytest.approx(.3 * 4)
    view, output = render(monkeypatch, r)
    assert output['fixed_q_evidence']['status'] == 'verified'
    assert output['fixed_q_evidence']['numbers'] == [1, 2]
    assert 'winPrice' not in json.dumps(view)
    assert settlement.valid_price(row, r['race_start'], r['sealed_at'])


def test_drift_wrong_race_legacy_unopened_and_scratched(monkeypatch):
    r, _ = produce(monkeypatch)
    for delta in (-1, 61):
        _, output = render(monkeypatch, r, at=NOW + timedelta(seconds=delta))
        assert output['fixed_q_evidence']['status'] == 'stale'
    _, output = render(monkeypatch, r, venue='Wrong')
    assert output['fixed_q_evidence']['status'] == 'invalid'
    old = copy.deepcopy(r); old.pop('fixed_q_evidence')
    _, output = render(monkeypatch, old)
    assert output['fixed_q_evidence']['status'] == 'unverified'
    monkeypatch.undo()
    unopened, calls = produce(monkeypatch, response={'code': 'MARKET_UNOPENED'})
    assert 'fixed_q_evidence' not in unopened and unopened['Q'][0].get('price') is None
    assert calls[-1][1] is not None
    monkeypatch.undo()
    event = make_event(); event['markets'][0]['selections'][0]['statusCode'] = 'S'
    scratched, calls = produce(monkeypatch, event=event)
    assert 'fixed_q_evidence' not in scratched and len(calls) == 2
    assert 'runner_withdrawn' in scratched['Q'][0]['price_reason']


def test_score_only_does_not_prove_missing_roster_names(monkeypatch):
    r, _ = produce(monkeypatch)
    r['runners'][0]['name'] = None
    _, output = render(monkeypatch, r)
    assert output.get('fixed_q_evidence', {}).get('status') != 'verified'


def test_first_runner_scratched_other_pair_can_validate(monkeypatch):
    event = make_event()
    event['markets'][0]['selections'][0]['statusCode'] = 'S'
    r = race(); r['runners'] = r['runners'][1:]; r['Q'][0]['combo'] = [2, 3]
    r, _ = produce(monkeypatch, event=event, result=r)
    inputs = validate(r['fixed_q_evidence'], r, r['Q'][0], day='2026-12-19', venue='Test', race_number=2)
    assert set(inputs['odds']) == {2, 3, 4}


def test_settlement_rejects_quote_older_than_probability_seal():
    # Known failure before the chronology fix. Paper settlement remains
    # separate from v2 adjacent-book diagnostic eligibility.
    item = {'price': 5.0, 'price_captured_at': (NOW - timedelta(seconds=1)).isoformat()}
    assert settlement.valid_price(item, START.isoformat(), NOW.isoformat()) is False


def test_adjacent_window_and_event_identity_fail_closed(monkeypatch):
    from fixed_q_evidence import _digest
    r, _ = produce(monkeypatch)
    evidence, row = r['fixed_q_evidence'], r['Q'][0]
    with pytest.raises(ValueError):
        validate(evidence, r, row, day='2026-12-19', venue='Test', race_number=3)
    # Test source-to-Q drift, distinct from freshness when rendering.
    late = (NOW + timedelta(seconds=61)).isoformat()
    row['price_captured_at'] = late
    evidence['price_captured_at'] = late
    evidence['sha256'] = _digest({k: v for k, v in evidence.items() if k != 'sha256'})
    with pytest.raises(ValueError, match='chronology'):
        validate(evidence, r, row, day='2026-12-19', venue='Test', race_number=2)
