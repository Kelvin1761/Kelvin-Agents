"""Validate a captured Fixed Q and its adjacent fixed-win book, for diagnostics only."""
from datetime import datetime
from hashlib import sha256
import json
import math
import re

AU_EXOTIC_START_HM = (10, 30)  # Existing Sydney capture window.
QUOTE_WINDOW_SECONDS = 60
QUOTE_POOLS = ("Q", "Duet", "QP", "Exacta", "Trifecta", "First4")


def _digest(value):
    return sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def _norm(value):
    return ''.join(c for c in str(value or '').lower() if c.isalnum())


def _time(value):
    # The 60-second interval cannot be proven by a minute-only clock.
    if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}[T ][0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])", value):
        raise ValueError("second-precision timestamp with offset required")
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


def unique_row(race, pair):
    """Find one Q row and reject ID reuse, including in other pools."""
    if not isinstance(pair, (tuple, list)) or len(pair) != 2:
        raise ValueError("invalid pair")
    numbers = sorted(_number(n) for n in pair)
    if numbers[0] == numbers[1]:
        raise ValueError("repeated runner")
    for key in QUOTE_POOLS:
        if key not in race:
            continue
        value = race[key]
        # Small fields legitimately have no Duet distribution (None).
        if value is None and key != "Q":
            continue
        if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
            raise ValueError("malformed pool")
    matches = []
    for row in race.get("Q", []):
        if not isinstance(row, dict) or not isinstance(row.get("combo"), (tuple, list)) or len(row["combo"]) != 2:
            raise ValueError("malformed Q row")
        if sorted(map(_number, row["combo"])) == numbers:
            matches.append(row)
    if len(matches) != 1:
        raise ValueError("ambiguous quote binding")
    quote_id = matches[0].get("quotation_id")
    if not isinstance(quote_id, str) or not quote_id.strip():
        raise ValueError("missing quote ID")
    if sum(row.get("quotation_id") == quote_id
           for key in QUOTE_POOLS
           for row in (race.get(key) or [])) != 1:
        raise ValueError("reused quote identifier")
    return matches[0]


def bound_row(race, pair, quote_id):
    """Bind one unordered Q pair to an independently supplied quote ID."""
    row = unique_row(race, pair)
    if not isinstance(quote_id, str) or row["quotation_id"] != quote_id:
        raise ValueError("ambiguous quote binding")
    return row


def validate(evidence, race, row, *, day, venue, race_number, max_age_seconds=QUOTE_WINDOW_SECONDS):
    """Return validated inputs; no pick, recommendation, stake or profit claim.

    The checksum detects accidental corruption; it is not proof of origin.
    Meeting identity and the independently captured race roster are required.
    """
    try:
        if type(evidence.get('version')) is not int or evidence['version'] != 2 or evidence.get('sha256') != _digest({k: v for k, v in evidence.items() if k != 'sha256'}):
            raise ValueError('missing or invalid evidence')
        if race.get('status') != 'ok':
            raise ValueError('race is not sealed ok')
        if any(key in race for key in QUOTE_POOLS):
            if _digest(bound_row(race, evidence['combo'], evidence['quote_id'])) != _digest(row):
                raise ValueError('quote binding mismatch')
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
        if type(max_age_seconds) not in (int, float) or not math.isfinite(max_age_seconds) or not 0 <= max_age_seconds <= QUOTE_WINDOW_SECONDS:
            raise ValueError('invalid maximum age')
        roster = {}
        for runner in race['runners']:
            number, name = _number(runner['no']), _norm(runner['name'])
            if number in roster or not name or name in roster.values():
                raise ValueError('duplicate roster identity')
            roster[number] = name
        if len(roster) < 3:
            raise ValueError('incomplete roster')
        scratched = race.get('scratched', [])
        if not isinstance(scratched, list) or set(map(_number, scratched)) & set(roster):
            raise ValueError('scratched runner in roster')
        markets = event['markets']
        if len(markets) != 1 or _norm(markets[0]['name']) != 'winorplace':
            raise ValueError('ambiguous win book')
        market = markets[0]
        # Explicit evidence of an open market is required; an absent state
        # cannot certify the fixed win book, even if individual prices exist.
        if not any(k in market for k in ('statusCode', 'status', 'isOpen')):
            raise ValueError('win market status unknown')
        for key in ('statusCode', 'status'):
            if key in market and market[key] not in ('A', 'OPEN', 'ACTIVE'):
                raise ValueError('win market not open')
        for key, good in (('isOpen', True), ('isSuspended', False), ('isClosed', False)):
            if key in market and market[key] is not good:
                raise ValueError('win market not open')
        for key in ('statusCode', 'status'):
            if key in event and event[key] not in ('A', 'OPEN', 'ACTIVE'):
                raise ValueError('event not open')
        for key, good in (('isOut', False), ('isSuspended', False), ('isOpen', True), ('isClosed', False)):
            if key in event and event[key] is not good:
                raise ValueError('event not open')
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
            if 'status' in selection and selection['status'] not in ('A', 'OPEN', 'ACTIVE'):
                raise ValueError('runner not open')
            for key, good in (('isOpen', True), ('isSuspended', False), ('isClosed', False)):
                if key in selection and selection[key] is not good:
                    raise ValueError('runner not open')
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
                or type(request['classId']) is not int or request['classId'] != 1 or request['legSort'] != 'QN' or request['priceType'] != 'FixedOdds'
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
