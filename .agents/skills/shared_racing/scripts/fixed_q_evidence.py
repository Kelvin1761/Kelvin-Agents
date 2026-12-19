"""Validate a captured Fixed Q and its adjacent fixed-win book, for diagnostics only."""
from datetime import datetime
from hashlib import sha256
import json
import math


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _norm(value):
    return ''.join(c for c in str(value or '').lower() if c.isalnum())


def _time(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.utcoffset() is None:
        raise ValueError('missing timezone')
    return dt


def _number(value):
    if type(value) is int and value > 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdigit() and int(value) > 0 and str(int(value)) == value:
        return int(value)
    raise ValueError('invalid runner number')


def validate(evidence, race, row, *, day, venue, race_number, max_age_seconds=60):
    """Return validated inputs; no pick, recommendation, stake or profit claim.

    The checksum detects accidental corruption; it is not proof of origin.
    Meeting identity and the independently captured race roster are required.
    """
    try:
        if evidence.get('version') != 2 or evidence.get('sha256') != _digest({k: v for k, v in evidence.items() if k != 'sha256'}):
            raise ValueError('missing or invalid evidence')
        source = evidence['source']
        event = source['event']
        if source.get('event_sha256') != _digest(event):
            raise ValueError('invalid event digest')
        if (source['date'] != day or _norm(source['venue']) != _norm(venue) or not _norm(venue)
                or _number(source['race_number']) != _number(race_number)
                or str(event['raceNumber']) != str(race_number)
                or str(event['id']) != source['event_id'] or not source['event_id']):
            raise ValueError('event identity mismatch')
        off, seal = _time(race['race_start']), _time(race['sealed_at'])
        captured, quoted = _time(source['captured_at']), _time(evidence['price_captured_at'])
        epoch = event['startTime']
        if type(epoch) not in (int, float) or not math.isfinite(epoch):
            raise ValueError('invalid start')
        if epoch / (1000 if epoch > 10**11 else 1) != off.timestamp():
            raise ValueError('changed start')
        if not seal <= captured <= quoted < off or (quoted - captured).total_seconds() > max_age_seconds:
            raise ValueError('stale or invalid chronology')
        if not 0 <= max_age_seconds <= 60:
            raise ValueError('invalid maximum age')
        roster = {}
        for runner in race['runners']:
            number, name = _number(runner['no']), _norm(runner['name'])
            if number in roster or not name or name in roster.values():
                raise ValueError('duplicate roster identity')
            roster[number] = name
        if len(roster) < 3:
            raise ValueError('incomplete roster')
        markets = event['markets']
        if len(markets) != 1 or _norm(markets[0]['name']) != 'winorplace':
            raise ValueError('ambiguous win book')
        book, seen, seen_names = {}, set(), set()
        for selection in markets[0]['selections']:
            number, name = _number(selection['runnerNumber']), _norm(selection['name'])
            if number in seen or not name or name in seen_names:
                raise ValueError('duplicate source runner')
            seen.add(number)
            seen_names.add(name)
            status, out = selection.get('statusCode'), selection.get('isOut')
            if (out is not None and type(out) is not bool) or (status is not None and status not in ('A', 'S')) or (status is None and out is None):
                raise ValueError('unknown runner status')
            if out or status == 'S':
                continue
            prices = selection['prices']
            if len(prices) != 1 or prices[0].get('priceCode') != 'L':
                raise ValueError('missing fixed price')
            price = prices[0]['winPrice']
            if type(price) not in (int, float) or not math.isfinite(price) or price <= 1:
                raise ValueError('invalid fixed price')
            if roster.get(number) != name:
                raise ValueError('runner identity mismatch')
            book[number] = price
        if set(book) != set(roster):
            raise ValueError('active roster mismatch')
        pair = [_number(n) for n in evidence['combo']]
        if len(pair) != 2 or len(set(pair)) != 2 or pair != sorted(pair) or not set(pair) <= set(book):
            raise ValueError('invalid pair')
        if sorted(_number(n) for n in row['combo']) != pair:
            raise ValueError('quote pair mismatch')
        quote_id = evidence['quote_id']
        if not isinstance(quote_id, str) or not quote_id.strip() or quote_id != row['quotation_id']:
            raise ValueError('quote ID mismatch')
        price = evidence['price']
        if type(price) not in (int, float) or not math.isfinite(price) or price <= 1 or price != row['price'] or _time(row['price_captured_at']) != quoted:
            raise ValueError('quote mismatch')
        request, bindings = evidence['request'], evidence['bindings']
        if (set(request) != {'classId', 'legSort', 'priceType', 'eventExternalId', 'outcomesExternalIds'}
                or request['classId'] != 1 or request['legSort'] != 'QN' or request['priceType'] != 'FixedOdds'
                or not isinstance(request['eventExternalId'], str) or not request['eventExternalId'].strip()
                or request['eventExternalId'] != evidence['event_external_id']
                or len(request['outcomesExternalIds']) != 2 or len(bindings) != 2):
            raise ValueError('invalid request')
        if request['outcomesExternalIds'][0].get('marketExternalId') != request['outcomesExternalIds'][1].get('marketExternalId'):
            raise ValueError('crossed market')
        ids = set()
        for leg, binding in zip(request['outcomesExternalIds'], bindings):
            if set(leg) != {'marketExternalId', 'outcomeExternalId'} or any(not isinstance(v, str) or not v.strip() for v in leg.values()):
                raise ValueError('invalid external ID')
            number = _number(binding['number'])
            if set(binding) != {'number', 'name', 'marketExternalId', 'outcomeExternalId'} or number not in pair or binding['name'] != roster[number] or any(binding[k] != v for k, v in leg.items()):
                raise ValueError('crossed request binding')
            ids.add((number, leg['outcomeExternalId']))
        if len(ids) != 2 or len({n for n, _ in ids}) != 2 or len({i for _, i in ids}) != 2:
            raise ValueError('duplicate request binding')
        return {'odds': book, 'pair': tuple(pair), 'price': price, 'elapsed_seconds': (quoted - captured).total_seconds()}
    except (KeyError, TypeError, AttributeError, OverflowError) as exc:
        raise ValueError('malformed evidence') from exc
