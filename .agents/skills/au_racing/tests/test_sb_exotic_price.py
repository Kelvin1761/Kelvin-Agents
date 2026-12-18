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
