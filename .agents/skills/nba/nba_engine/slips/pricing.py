"""Book adapters reuse the existing price validity and repricing policy."""
from datetime import datetime, timezone
import math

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
