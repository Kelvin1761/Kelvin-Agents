"""Anonymous Sportsbet exotic quotes. Never place bets or maintain a session."""
from __future__ import annotations

import json
import math
import time
from urllib.error import HTTPError

from sb_http_fetch import _norm, fixed_win_source

API = 'https://www.sportsbet.com.au/apigw/sportsbook-racing/Sportsbook/Racing/'
PRICE_URL = 'https://www.sportsbet.com.au/apigw/multi-pricer-racing/combinations/price/racing'
LEGS = {'Q': ('QN', ('top2', 'top2')), 'Exacta': ('SF', ('win', 'top2')),
        'Trifecta': ('TC', ('win', 'top2', 'top3'))}


def _request(url, body=None):
    # Same client as sb_http_fetch (requests, default UA): urllib's UA gets 403 (live 2026-12-18).
    import requests
    response = (requests.get(url, timeout=15) if body is None
                else requests.post(url, json=body, timeout=15))
    if response.status_code >= 400:
        raise HTTPError(url, response.status_code, response.text[:200], None, None)
    return response.json()


class RaceRequests:
    """Share spacing across discovery GETs and quote POSTs; 2 discovery GETs + 3 quotes per race."""
    def __init__(self, *, clock, start, request=_request, sleep=time.sleep, monotonic=time.monotonic):
        self.clock, self.start, self.request = clock, start, request
        self.sleep, self.monotonic = sleep, monotonic
        self.count, self.last = 0, None

    def __call__(self, url, body=None):
        if self.count >= 5:
            raise ValueError('request_limit')
        if self.last is not None:
            self.sleep(max(0, 1 - (self.monotonic() - self.last)))
        if self.clock() >= self.start:
            raise ValueError('after_jump')
        self.count += 1
        self.last = self.monotonic()
        return self.request(url, body) if body is not None else self.request(url)


def racecard(day, venue, race, *, clock, start, request=_request):
    """Find exactly one AU horse event by venue and number; do not guess ambiguous names."""
    if clock() >= start:
        raise ValueError('after_jump')
    payload = request(API + 'AllRacing/' + day)
    ids = set()
    for block in payload.get('dates', []):
        for section in block.get('sections', []):
            if section.get('raceType') != 'horse':
                continue
            for meeting in section.get('meetings', []):
                if meeting.get('regionName') != 'Australia' or _norm(meeting.get('name')) != _norm(venue):
                    continue
                ids.update(str(e['id']) for e in meeting.get('events', [])
                           if str(e.get('raceNumber')) == str(race) and e.get('id'))
    if len(ids) != 1:
        raise ValueError('event_unmatched_or_ambiguous')
    if clock() >= start:
        raise ValueError('after_jump')
    event_id = ids.pop()
    captured = clock()
    if captured >= start:
        raise ValueError('after_jump')
    card = request(API + 'Events/' + event_id + '/RacecardWithContext')
    if clock() >= start:
        raise ValueError('after_jump')
    event = card.get('racecardEvent') or {}
    if (str(event.get('id')) != event_id or str(event.get('raceNumber')) != str(race)):
        raise ValueError('event_identity_mismatch')
    # This is the existing discovery response, prior to the first quote.
    # A changed scheduled off voids *this comparison*, not a saved early view.
    card.pop('_fixed_win_source', None)
    try:
        epoch = event['startTime']
        if (type(epoch) in (int, float) and math.isfinite(epoch)
                and epoch / (1000 if epoch > 10**11 else 1) == start.timestamp()):
            card['_fixed_win_source'] = fixed_win_source(
                event, day, venue, event_id, int(race), captured.isoformat())
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        pass
    return card


def fixed_q_evidence(card, numbers, quote, *, sealed, start, request_body=None):
    """Keep an ungraded input pair. Binds the Q quote to its own win source.

    Validation of the full active field, scratches and staleness is left to
    the read-only analysis. Missing evidence never substitutes an early quote.
    """
    import hashlib
    from datetime import datetime
    source = card.get('_fixed_win_source') or {}
    if not source:
        return None
    try:
        received = datetime.fromisoformat(source['captured_at'])
        at = datetime.fromisoformat(quote['price_captured_at'])
        if (not sealed <= received <= at < start or len(numbers) != 2
                or not quote['quotation_id'] or type(quote['price']) not in (int, float)
                or not math.isfinite(quote['price']) or quote['price'] <= 1):
            return None
        pair = sorted(int(n) for n in numbers)
        if pair[0] <= 0 or pair[0] == pair[1]:
            return None
        evidence = dict(source=source, combo=pair, quote_id=quote['quotation_id'],
                        price=quote['price'], price_captured_at=quote['price_captured_at'])
        if request_body is not None:
            if request_body != build_body(card, 'Q', numbers):
                return None
            event = card['racecardEvent']
            matches = []
            for number, leg in zip(numbers, request_body['outcomesExternalIds']):
                candidates = [selection for market in event.get('srmExoticsMarketList', [])
                              if market.get('externalId') == leg['marketExternalId'] and _norm(market.get('name')) == 'top2'
                              for selection in market.get('selections', [])
                              if selection.get('externalId') == leg['outcomeExternalId']]
                if len(candidates) != 1:
                    return None
                matches.append({'number': int(number), 'name': _norm(candidates[0]['name']), **leg})
            evidence.update(version=2, request=request_body, bindings=matches,
                            event_external_id=event['externalId'])
        body = json.dumps(evidence, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
        return {**evidence, 'sha256': hashlib.sha256(body.encode('utf-8')).hexdigest()}
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return None


def build_body(card, label, numbers):
    event = card['racecardEvent']
    sort, markets = LEGS[label]
    if len(numbers) != len(markets) or len(set(map(str, numbers))) != len(numbers):
        raise ValueError('invalid_combination')
    names = {}
    withdrawn = set()
    for market in event.get('markets') or []:
        for selection in market.get('selections') or []:
            try:
                name, number = _norm(selection['name']), str(int(selection['runnerNumber']))
                if name:
                    names.setdefault(name, set()).add(number)
                if _norm(market.get('name')) == 'winorplace' and (selection.get('isOut') or selection.get('statusCode') == 'S'):
                    withdrawn.add(number)
            except (KeyError, TypeError, ValueError):
                continue
    legs = []
    for number, market_name in zip(numbers, markets):
        if str(int(number)) in withdrawn:
            raise ValueError('runner_withdrawn')
        matches = []
        for market in event.get('srmExoticsMarketList') or []:
            if _norm(market.get('name')) != market_name:
                continue
            for selection in market.get('selections') or []:
                ns = names.get(_norm(selection.get('name')), set())
                if ns == {str(int(number))} and not selection.get('isOut') and selection.get('statusCode') != 'S':
                    if market.get('externalId') and selection.get('externalId'):
                        matches.append((market['externalId'], selection['externalId']))
        if len(matches) != 1:
            raise ValueError('runner_or_market_unmatched')
        market_id, outcome_id = matches[0]
        legs.append({'marketExternalId': market_id, 'outcomeExternalId': outcome_id})
    if not event.get('externalId'):
        raise ValueError('event_external_id_missing')
    return {'classId': 1, 'legSort': sort, 'priceType': 'FixedOdds',
            'eventExternalId': event['externalId'], 'outcomesExternalIds': legs}


class Quoter:
    def __init__(self, card, *, clock, start, request=_request, sleep=time.sleep, monotonic=time.monotonic, max_requests=3):
        self.card, self.clock, self.start, self.request = card, clock, start, request
        self.sleep, self.monotonic = sleep, monotonic
        self.count, self.last, self.max_requests = 0, None, min(3, max_requests)
        self.last_request = None

    def quote(self, label, numbers):
        try:
            body = build_body(self.card, label, numbers)
            if self.count >= self.max_requests:
                return None, 'request_limit'
            if self.last is not None:
                self.sleep(max(0, 1 - (self.monotonic() - self.last)))
            if self.clock() >= self.start:
                return None, 'after_jump'
            self.count += 1
            self.last = self.monotonic()
            self.last_request = None
            payload = self.request(PRICE_URL, body)
            self.last_request = body
            at = self.clock()
            if at >= self.start:
                return None, 'after_jump'
            if 'price' not in payload:
                return None, str(payload.get('code') or payload.get('errorCode') or 'price_unavailable')
            price = payload['price']
            fraction = price['minimumPrice']
            odds = 1 + float(fraction['numerator']) / float(fraction['denominator'])
            if not math.isfinite(odds) or odds <= 1 or not price.get('quotationId'):
                return None, 'invalid_price'
            return {'price': odds, 'quotation_id': price['quotationId'], 'price_captured_at': at.isoformat()}, None
        except HTTPError as exc:
            return None, f'http_{exc.code}'
        except Exception as exc:  # optional quote must not prevent sealing
            return None, f'{type(exc).__name__}: {exc}'
