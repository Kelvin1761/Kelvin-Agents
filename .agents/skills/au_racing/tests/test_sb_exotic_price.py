import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sb_exotic_price as sb


@pytest.fixture
def card():
    return {'racecardEvent': {'externalId': 'event',
        'markets': [{'selections': [{'name': 'Alpha Star', 'runnerNumber': 1},
                                    {'name': "Beta's Boy", 'runnerNumber': 2},
                                    {'name': 'Gamma', 'runnerNumber': 3}]}],
        'srmExoticsMarketList': [{'name': name, 'externalId': name,
            'selections': [{'name': horse, 'externalId': name + str(i)}
                           for i, horse in enumerate(['ALPHA-STAR', 'Betas Boy', 'Gamma'], 1)]}
            for name in ('Win', 'Top 2', 'Top 3')]}}


@pytest.mark.parametrize('label,numbers,sort,markets', [
    ('Q', [1, 2], 'QN', ['Top 2', 'Top 2']),
    ('Exacta', [1, 2], 'SF', ['Win', 'Top 2']),
    ('Trifecta', [1, 2, 3], 'TC', ['Win', 'Top 2', 'Top 3'])])
def test_bodies_and_name_mapping(card, label, numbers, sort, markets):
    body = sb.build_body(card, label, numbers)
    assert body == {'classId': 1, 'legSort': sort, 'priceType': 'FixedOdds', 'eventExternalId': 'event',
                    'outcomesExternalIds': [{'marketExternalId': m, 'outcomeExternalId': m + str(n)}
                                            for n, m in zip(numbers, markets)]}


def test_unmatched_and_ambiguous(card):
    with pytest.raises(ValueError, match='unmatched'):
        sb.build_body(card, 'Q', [1, 99])
    card['racecardEvent']['markets'][0]['selections'].append({'name': 'Alpha Star', 'runnerNumber': 4})
    with pytest.raises(ValueError, match='unmatched'):
        sb.build_body(card, 'Q', [1, 2])


def test_limit_spacing_and_errors(card):
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    ticks, sleeps, calls = [0.0], [], []
    def sleep(seconds):
        sleeps.append(seconds)
        ticks[0] += seconds
    def request(url, body):
        calls.append(body)
        return {'price': {'quotationId': 'q', 'minimumPrice': {'numerator': 29, 'denominator': 4}}}
    q = sb.Quoter(card, clock=lambda: now, start=now + timedelta(hours=1), request=request,
                  sleep=sleep, monotonic=lambda: ticks[0])
    for _ in range(3):
        result, reason = q.quote('Q', [1, 2])
        assert not reason and result['price'] == 8.25 and result['quotation_id'] == 'q'
    assert q.quote('Q', [1, 2])[1] == 'request_limit'
    assert len(calls) == 3 and sleeps == [1, 1]
    def fail(exc):
        def request(*_):
            raise exc
        return request
    for exc, expected in [(HTTPError('x', 400, 'bad', {}, None), 'http_400'),
                          (TimeoutError('late'), 'TimeoutError')]:
        q = sb.Quoter(card, clock=lambda: now, start=now + timedelta(hours=1), request=fail(exc))
        assert expected in q.quote('Q', [1, 2])[1]
    q = sb.Quoter(card, clock=lambda: now, start=now + timedelta(hours=1),
                  request=lambda *_: {'code': 'ERR-MP-MAP-001'})
    assert q.quote('Q', [1, 2])[1] == 'ERR-MP-MAP-001'
    q = sb.Quoter(card, clock=lambda: now, start=now, request=fail(AssertionError('called')))
    assert q.quote('Q', [1, 2])[1] == 'after_jump'


def test_discovery_and_quotes_share_budget_and_spacing():
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    ticks, calls, sleeps = [0.0], [], []
    def request(*args):
        calls.append(args)
        return {}
    def sleep(seconds):
        sleeps.append(seconds)
        ticks[0] += seconds
    limited = sb.RaceRequests(clock=lambda: now, start=now + timedelta(hours=1),
                              request=request, sleep=sleep, monotonic=lambda: ticks[0])
    limited('discovery')
    limited('racecard')
    for _ in range(3):
        limited('price', {})  # 2 discovery GETs + 3 quotes per race
    with pytest.raises(ValueError, match='request_limit'):
        limited('price', {})
    assert len(calls) == 5 and sleeps == [1, 1, 1, 1]


@pytest.mark.parametrize('field,value', [('isOut', True), ('statusCode', 'S')])
def test_main_market_withdrawal_blocks_quote(card, field, value):
    market = card['racecardEvent']['markets'][0]
    market['name'] = 'Win or Place'
    market['selections'][0][field] = value
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    calls = []
    quoter = sb.Quoter(card, clock=lambda: now, start=now + timedelta(hours=1),
                       request=lambda *args: calls.append(args))
    quote, reason = quoter.quote('Q', [1, 2])
    assert quote is None and 'runner_withdrawn' in reason
    assert calls == []


def test_retain_fixed_q_book_from_same_discovery_without_extra_requests(card):
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    start = now + timedelta(hours=1)
    calls = []
    event = card['racecardEvent']
    event.update(id=1234, raceNumber=2, startTime=int(start.timestamp()))
    event["markets"][0]["name"] = "Win or Place"
    for item in event["markets"][0]["selections"]:
        item.update(statusCode="A", prices=[{"priceCode": "L", "winPrice": 2.90, "placePrice": 1.30},
                                             {"priceCode": "O", "winPrice": 2.20}])
    def get(url):
        calls.append(url)
        if 'AllRacing' in url:
            return {'dates': [{'sections': [{'raceType': 'horse', 'meetings': [
                {'regionName': 'Australia', 'name': 'Test', 'events': [{'id': 1234, 'raceNumber': 2}]}]}]}]}
        return card
    def fetch():
        return sb.racecard('2026-12-19', 'Test', 2, clock=lambda: now, start=start, request=get)
    raw = fetch()
    q = dict(quotation_id='sample', price=5.0, price_captured_at=(now + timedelta(seconds=2)).isoformat())
    evidence = sb.fixed_q_evidence(raw, ['2', '1'], q, sealed=now, start=start)
    assert evidence["combo"] == [1, 2] and len(evidence["sha256"]) == 64
    m = evidence['source']['event']['markets'][0]
    assert m['selections'][0]['prices'] == [{'priceCode': 'L', 'winPrice': 2.9, 'placePrice': 1.3}]
    assert len(calls) == 2
    for at in [now - timedelta(seconds=1), start, start.replace(tzinfo=None)]:
        invalid = {**q, "price_captured_at": at.isoformat()}
        assert not sb.fixed_q_evidence(raw, [1, 2], invalid, sealed=now, start=start)
    assert not sb.fixed_q_evidence(raw, [1, 1], q, sealed=now, start=start)
    assert not sb.fixed_q_evidence(raw, [1, 2], q, sealed=now + timedelta(seconds=1), start=start)
    event['startTime'] -= 300
    assert '_fixed_win_source' not in fetch()
    event['id'] = 9999
    with pytest.raises(ValueError, match='identity'):
        fetch()


def test_fixed_q_request_evidence_is_bound_to_sent_ids(card):
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    start = now + timedelta(hours=1)
    event = card['racecardEvent']
    event.update(id=1234, raceNumber=2, startTime=int(start.timestamp()))
    event['markets'][0]['name'] = 'Win or Place'
    for item in event['markets'][0]['selections']:
        item.update(statusCode='A', prices=[{'priceCode': 'L', 'winPrice': 2.9}])
    from sb_http_fetch import fixed_win_source
    card['_fixed_win_source'] = fixed_win_source(event, '2026-12-19', 'Test', 1234, 2, now.isoformat())
    sent = []
    def request(url, body):
        sent.append(body)
        return {'price': {'quotationId': 'qid', 'minimumPrice': {'numerator': 4, 'denominator': 1}}}
    quoter = sb.Quoter(card, clock=lambda: now, start=start, request=request)
    quote, reason = quoter.quote('Q', [1, 2])
    evidence = sb.fixed_q_evidence(card, [1, 2], quote, sealed=now, start=start,
                                   request_body=quoter.last_request)
    assert not reason and evidence['request'] == sent[0]
    assert evidence['request']['outcomesExternalIds'][0]['outcomeExternalId'] == 'Top 21'
    bad = dict(sent[0], eventExternalId='other')
    assert sb.fixed_q_evidence(card, [1, 2], quote, sealed=now, start=start, request_body=bad) is None


def test_adjacent_evidence_rejects_stale_crossed_and_tampered_fields(card, tmp_path, monkeypatch):
    import copy
    import json
    import hashlib
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'))
    from fixed_q_evidence import validate
    from sb_http_fetch import fixed_win_source
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    start = now + timedelta(minutes=30)
    event = card['racecardEvent']
    event.update(id=1234, raceNumber=2, startTime=int(start.timestamp()))
    event['markets'][0]['name'] = 'Win or Place'
    event['markets'][0]['statusCode'] = 'A'
    for i, item in enumerate(event['markets'][0]['selections']):
        item.update(statusCode='A', prices=[{'priceCode': 'L', 'winPrice': 2.0 + i * 0.5}])
    card['_fixed_win_source'] = fixed_win_source(event, '2026-12-19', 'Test', 1234, 2, now.isoformat())
    q = sb.Quoter(card, clock=lambda: now, start=start, request=lambda *_: {
        'price': {'quotationId': 'qid', 'minimumPrice': {'numerator': 4, 'denominator': 1}}})
    quote, _ = q.quote('Q', [2, 1])
    evidence = sb.fixed_q_evidence(card, [2, 1], quote, sealed=now, start=start, request_body=q.last_request)
    race = {'status': 'ok', 'sealed_at': now.isoformat(), 'race_start': start.isoformat(),
            'runners': [{'no': x['runnerNumber'], 'name': x['name']} for x in event['markets'][0]['selections']]}
    row = {**quote, 'combo': [2, 1]}
    def check(ev=evidence, r=race, ro=row):
        return validate(ev, r, ro, day='2026-12-19', venue='Test', race_number=2)
    assert check()['odds'] == {1: 2.0, 2: 2.5, 3: 3.0}
    from fixed_q_diagnostic import audit_adjacent_quote
    race['fixed_q_evidence'] = evidence
    race['Q'] = [row]
    analysis = audit_adjacent_quote(race, row, day='2026-12-19', venue='Test', race_number=2)
    assert analysis['diagnostic_only'] is True
    assert analysis['snr'] == pytest.approx(analysis['harville'] * (quote['price'] - 1))
    assert analysis['cash'] == pytest.approx(analysis['harville'] * quote['price'] - 1)
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'Horse_Racing_Dashboard' / 'backend'))
    from services.ticket_display import _attach_prices
    from services.au_exotic_display import attach_au_exotic
    import services.au_exotic_display as display_module
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr(display_module, 'datetime', Clock)
    field = {x['no']: {'horse_name': x['name']} for x in race['runners']}
    shadow = {**race, 'status': 'ok', 'Q': [row], 'Duet': [], 'Trifecta': []}
    display_race = {'race_number': 2, 'horses': [
        {'horse_number': n, 'horse_name': horse['horse_name']} for n, horse in field.items()]}
    meeting = tmp_path / '2026-12-19 Test'
    meeting.mkdir()
    attach_au_exotic(display_race, meeting, 2, board={'races': {'2': shadow}})
    assert 'fixed_q_evidence' not in display_race['au_exotic_shadow']
    assert display_race['au_exotic_shadow']['fixed_q_status']['status'] == 'verified'
    dist = {'Q': {(1, 2): .4, (1, 3): .3, (2, 3): .3},
            'QP': {(1, 2): .8, (1, 3): .7, (2, 3): .6},
            'Trifecta': {(1, 2, 3): .1, (1, 3, 2): .1, (2, 1, 3): .1}}
    def display(current=now, meta=None):
        return _attach_prices(display_race, field, dist, start, 'au', None,
                              meta=meta or {'date': '2026-12-19', 'venue': 'Test'}, now=current)
    assert display()['fixed_q_evidence']['status'] == 'verified'
    assert display(now + timedelta(seconds=61))['fixed_q_evidence']['status'] == 'stale'
    assert display(meta={'date': '2026-12-19', 'venue': 'Wrong'})['fixed_q_evidence']['status'] == 'invalid'
    display_race['au_exotic_shadow'].pop('fixed_q_status')
    assert display()['fixed_q_evidence']['status'] == 'unverified'
    for change in ('stale', 'crossed', 'duplicate', 'id', 'price'):
        altered = copy.deepcopy(evidence)
        if change == 'stale':
            altered['price_captured_at'] = (now + timedelta(seconds=61)).isoformat()
            changed_row = {**row, 'price_captured_at': altered['price_captured_at']}
        else:
            changed_row = row
        if change == 'crossed':
            altered['bindings'][0]['number'] = 1
        if change == 'duplicate':
            altered['request']['outcomesExternalIds'][1] = altered['request']['outcomesExternalIds'][0].copy()
        if change == 'id':
            altered['request']['eventExternalId'] = 'other'
        if change == 'price':
            altered['price'] = 999
        altered['sha256'] = hashlib.sha256(json.dumps({k: v for k, v in altered.items() if k != 'sha256'}, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        with pytest.raises(ValueError):
            check(altered, ro=changed_row)
    for mutation in ('missing', 'tote', 'out', 'swapped'):
        altered = copy.deepcopy(evidence)
        source = altered['source']
        selections = source['event']['markets'][0]['selections']
        if mutation == 'missing':
            selections.pop()
        elif mutation == 'tote':
            selections[0]['prices'][0]['priceCode'] = 'O'
        elif mutation == 'out':
            selections[0]['isOut'] = True
        else:
            selections[0]['name'], selections[1]['name'] = selections[1]['name'], selections[0]['name']
        encode = lambda x: json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        source['event_sha256'] = hashlib.sha256(encode(source['event'])).hexdigest()
        altered['sha256'] = hashlib.sha256(encode({k: v for k, v in altered.items() if k != 'sha256'})).hexdigest()
        with pytest.raises(ValueError):
            check(altered)
    altered_race = copy.deepcopy(race)
    altered_race['runners'][0]['name'] = 'Wrong'
    with pytest.raises(ValueError):
        check(r=altered_race)


def test_ticket_preview_ignores_unknown_order_and_duplicate_quote_without_losing_pools():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'shared_racing' / 'scripts'))
    from ticket_preview import preview
    now = datetime(2026, 12, 19, 3, tzinfo=timezone.utc)
    dist = {'Q': {(1, 2): .4}, 'QP': {(1, 2): .7}, 'Trifecta': {(1, 2, 3): .1}}
    q = {'combo': [1, 2], 'price': 5, 'quotation_id': 'q', 'price_captured_at': now.isoformat()}
    tri = {'combo': [9, 2, 3], 'price': 20, 'quotation_id': 't', 'price_captured_at': now.isoformat()}
    out = preview(dist, quotes={'Q': [q, q], 'Trifecta': [tri]}, start=now + timedelta(minutes=10),
                  sealed=now, fixed=True)
    assert set(out['pools']) == {'Q', 'QP', 'Trifecta'}
    assert 'price' not in out['pools']['Q']['rows'][0]
    assert 'price' not in out['pools']['Trifecta']['rows'][0]
    assert 'price' not in out['pools']['QP']['rows'][0]


def test_win_book_clock_is_conservative_request_start(card):
    now = datetime(2026,12,19,3,tzinfo=timezone.utc)
    start = now + timedelta(minutes=10)
    event=card['racecardEvent']
    event.update(id=1234, raceNumber=2, startTime=int(start.timestamp()))
    event['markets'][0]['name']='Win or Place'
    moments=[now]
    def request(url):
        if 'AllRacing' in url:
            return {'dates':[{'sections':[{'raceType':'horse','meetings':[{'regionName':'Australia','name':'Test','events':[{'id':1234,'raceNumber':2}]}]}]}]}
        moments[0]+=timedelta(seconds=5)
        return card
    result=sb.racecard('2026-12-19','Test',2,clock=lambda:moments[0],start=start,request=request)
    assert result['_fixed_win_source']['captured_at']==now.isoformat()
