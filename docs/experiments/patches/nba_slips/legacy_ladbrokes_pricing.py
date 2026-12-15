"""Frozen pricing functions from nba_ladbrokes.py at commit ff53bda0."""
import json
import re
from urllib.parse import urlencode
from urllib.request import Request, urlopen


BASE = 'https://api.ladbrokes.com.au/v2/sport/'

STATS = {'Points': 'points', 'Rebounds': 'rebounds', 'Assists': 'assists',
         'Three Point FG': 'threes_made', 'Threes': 'threes_made'}

HEADERS = {'User-Agent': 'WongChoi-research/1.0 (personal, read-only)',
           'Accept': 'application/json', 'Content-Type': 'application/json'}

def _get(url, timeout=20):
    with urlopen(Request(url, headers=HEADERS), timeout=timeout) as response:
        return json.load(response)


def _decimal(value):
    try:
        odds = value['odds']
        price = round(1 + odds['numerator'] / odds['denominator'], 3)
        return price if price > 1 else None
    except (KeyError, TypeError, ZeroDivisionError):
        return None

def parse_event_card(card):
    milestones, two_way = {}, {}
    prices = {}
    for key, value in card.get('prices', {}).items():
        price = _decimal(value)
        if price is not None:
            prices.setdefault(key.split(':')[0], price)
    entrants = {}
    for entrant in card.get('entrants', {}).values():
        entrants.setdefault(entrant.get('market_id'), []).append(entrant)
    for market in card.get('markets', {}).values():
        name = market.get('name', '')
        match = re.fullmatch(r'(To Score|To Have|To Make) (\d+)\+ (Points|Rebounds|Assists|Three Point FG)', name)
        ou = re.fullmatch(r'Player (Points|Rebounds|Assists|Threes) O/U - (.+)', name)
        if not (match or ou):
            continue
        for entrant in entrants.get(market['id'], []):
            price = prices.get(str(entrant['id']))
            if price is None:
                continue
            value = {'price': price, 'market_id': market['id'], 'entrant_id': entrant['id']}
            if match:
                player = re.sub(r' \([^()]*\)$', '', entrant['name'])
                milestones.setdefault(STATS[match[3]], {}).setdefault(player, {})[match[2]] = value
            elif entrant['name'].lower() in ('over', 'under'):
                player = two_way.setdefault(STATS[ou[1]], {}).setdefault(ou[2], {'line': market.get('handicap')})
                player[entrant['name'].lower()] = value
    return {'milestones': milestones, 'two_way': two_way}

def quote_sgm(event_id, combos, *, get=_get):
    if not combos:
        return []
    selections = [{'event_id': event_id, 'selections': combo} for combo in combos]
    query = urlencode({'event_selections': json.dumps(selections, separators=(',', ':'))})
    data = get(BASE + 'sport-v2/BatchGetSGMPrices?' + query, timeout=20)
    prices = data.get('prices') or []
    return [_decimal(prices[i]) if i < len(prices) and prices[i].get('event_id') == event_id else None
            for i in range(len(combos))]
