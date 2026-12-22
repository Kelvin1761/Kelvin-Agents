"""Book adapters reuse the existing price validity and repricing policy."""
from datetime import datetime, timezone
import math
import json
import re
from urllib.parse import urlencode

from ..books import MIN_SGM_PRICE, ODDS_KEY, bettable, reprice
from nba_identity import cross_book_key


def ladbrokes_lookup(book):
    lookup = {}
    for stat, players in book.get('milestones', {}).items():
        for player, lines in players.items():
            for line, value in lines.items():
                key = (cross_book_key(player), stat, int(line))
                lookup[key] = None if key in lookup else value
    return lookup


def ladbrokes_leg(lookup, leg):
    return lookup.get((cross_book_key(leg.player), ODDS_KEY[leg.stat], int(leg.line)))


def sportsbet_quote(quote_fn, odds, payload):
    quote = quote_fn(odds, payload).quote
    price = quote.get('decimal_odds')
    if quote.get('status') != 'ok':
        raise ValueError('quote failed')
    return price


def ladbrokes_quote(quote_fn, book, selections):
    if not book or not book.get('ladbrokes_event_id'):
        raise ValueError('event unmatched')
    return quote_fn(book['ladbrokes_event_id'], [selections])[0]


def _instant(value):
    parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('event time has no timezone')
    return parsed


def match_event(odds, events):
    """Reject ambiguous matches instead of guessing."""
    from nba_daily_auto.nba_ladbrokes import _team_abbr
    try:
        start = _instant(odds['event_start_time'])
        matches = [event for event in events
                   if event['away_team'] == _team_abbr(odds['away_team'])
                   and event['home_team'] == _team_abbr(odds['home_team'])
                   and abs((_instant(event['advertised_start']) - start).total_seconds()) <= 10800]
        return matches[0] if len(matches) == 1 else None
    except (ValueError, KeyError, TypeError):
        return None




def validate_quote(price, start, now):
    received = now(timezone.utc)
    captured = received.isoformat()
    if received >= start:
        raise ValueError('quote received after official tipoff')
    if isinstance(price, (int, float)) and not isinstance(price, bool) and math.isfinite(price) and price < MIN_SGM_PRICE:
        return captured, True
    if not bettable(price) or not math.isfinite(price):
        raise ValueError('quote unavailable')
    return captured, False


STATS = {'Points': 'points', 'Rebounds': 'rebounds', 'Assists': 'assists',
         'Three Point FG': 'threes_made', 'Threes': 'threes_made'}
BASE = 'https://api.ladbrokes.com.au/v2/sport/'


def _decimal(value):
    try:
        odds = value['odds']
        price = round(1 + odds['numerator'] / odds['denominator'], 3)
        return price if price > 1 else None
    except (KeyError, TypeError, ZeroDivisionError):
        return None


# 獨立 sentinel：明確傳 None（例如 patch 成 None）要同舊版一樣照用，唔可以靜靜退返預設（Astra PR2c r2）
_UNSET = object()

def parse_event_card(card, *, stats=_UNSET, decimal=_UNSET):
    stats = STATS if stats is _UNSET else stats
    decimal = _decimal if decimal is _UNSET else decimal
    milestones, two_way, two_way_market = {}, {}, {}
    prices = {}
    for key, value in card.get('prices', {}).items():
        price = decimal(value)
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
                milestones.setdefault(stats[match[3]], {}).setdefault(player, {})[match[2]] = value
            elif entrant['name'].lower() in ('over', 'under'):
                # 同一球員同項目有第二個盤：只認第一個，唔可以將第二條線嘅選項撈入第一條線。
                if two_way_market.setdefault((stats[ou[1]], ou[2]), market['id']) != market['id']:
                    continue
                player = two_way.setdefault(stats[ou[1]], {}).setdefault(ou[2], {'line': market.get('handicap')})
                player[entrant['name'].lower()] = value
    return {'milestones': milestones, 'two_way': two_way}



def quote_sgm(event_id, combos, *, get, base=_UNSET, decimal=_UNSET):
    base = BASE if base is _UNSET else base
    decimal = _decimal if decimal is _UNSET else decimal
    if not combos:
        return []
    selections = [{'event_id': event_id, 'selections': combo} for combo in combos]
    query = urlencode({'event_selections': json.dumps(selections, separators=(',', ':'))})
    data = get(base + 'sport-v2/BatchGetSGMPrices?' + query, timeout=20)
    prices = data.get('prices') or []
    return [decimal(prices[i]) if i < len(prices) and prices[i].get('event_id') == event_id else None
            for i in range(len(combos))]
