"""Validate independently captured ESPN and Sportsbet game starts."""
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def trusted_game(espn_raw, odds_raw, tag, day):
    espn = json.loads(espn_raw, object_pairs_hook=_unique)['meta']
    odds = json.loads(odds_raw, object_pairs_hook=_unique)
    away, home = tag.split('_')
    start = datetime.fromisoformat(espn['date'].replace('Z', '+00:00'))
    book = datetime.fromisoformat(odds['event_start_time'].replace('Z', '+00:00'))
    if (start.utcoffset() is None or book.utcoffset() is None
            or start.utcoffset().total_seconds() != 0
            or abs((start - book).total_seconds()) > 900
            or start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != day
            or espn['away']['abbr'] != away or espn['home']['abbr'] != home
            or odds['away_team'] != away or odds['home_team'] != home
            or odds.get('target_analysis_date') != day
            or not str(odds.get('sportsbet_event_id') or '')):
        raise ValueError('no_trusted_start')
    return {'date': day, 'away': away, 'home': home, 'away_abbr': away,
            'home_abbr': home, 'event_id': str(odds['sportsbet_event_id']),
            'espn_event_id': str(espn.get('game_id') or ''),
            'book_start': book.astimezone(timezone.utc).isoformat(),
            'start': start.astimezone(timezone.utc).isoformat()}
