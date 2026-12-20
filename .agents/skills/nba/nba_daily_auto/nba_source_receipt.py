"""Pure, local NBA source-projection validation; no independent time claim.

Input bytes must be exactly those read by the caller before `observed_at`.
This helper performs no I/O, records no ledger and exposes no source rows.
"""
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import math
import re
from zoneinfo import ZoneInfo

SCHEMA = 'nba-source-receipt-v1'
STATS = {'Points': 'points', 'Rebounds': 'rebounds', 'Assists': 'assists', 'Made Threes': 'threes_made'}


def _time(value):
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.utcoffset() is None:
        raise ValueError('naive timestamp')
    return dt.astimezone(timezone.utc)


def _id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)) or not str(value).strip():
        raise ValueError('missing identity')
    return str(value)


def _encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def _source_price(row):
    value = row['source_price']
    if isinstance(value, dict):
        if set(value) != {'num', 'den'}:
            raise ValueError('bad source price')
        num, den = value['num'], value['den']
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in (num, den)) or den <= 0:
            raise ValueError('bad source price')
        value = round(1 + num / den, 2)
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 1:
        raise ValueError('bad source price')
    if row['normalized_price'] != str(value):
        raise ValueError('source price differs')
    return str(value)


def _map_prop(row, odds):
    """Check only the existing extractor's full-game player market shapes.

    Other kinds are unsupported, not silently interpreted. This verifier is
    versioned and must change if the producer's mapping contract changes.
    """
    market, selection, price = row['market'], row['selection'], row['normalized_price']
    a = re.fullmatch(r'(.+?)\s*-\s*(Points|Rebounds|Assists|Made Threes)', market)
    b = re.fullmatch(r'(?:To Score (\d+)\+ (Points)|To Record (\d+)\+ (Rebounds|Assists)|(\d+)\+ (Made Threes))', market)
    if a:
        player, stat = a.group(1).strip(), STATS[a.group(2)]
        if re.search(r'\+|\b(?:points?|rebounds?|assists?|pts|reb|ast|steals?|blocks?|double|triple|threes?)\b', player, re.I):
            return None
        match = re.fullmatch(r'(Over|Under)\s+\+?([0-9]+\.5)', selection)
        if not match:
            return None
        side = match.group(1).lower()
        line = match.group(2)
        key = (stat, player, line, side)
        if side == 'over':
            actual = odds['player_props'][stat][player]['lines'][line]
            if actual != price:
                raise ValueError('normalized prop differs')
        pair = (odds.get('player_props_two_way') or {}).get(stat, {}).get(player, {}).get(line)
        if pair is not None and pair.get(side) != price:
            raise ValueError('normalized pair differs')
        if side == 'under' and pair is None:
            return None
        return key
    if b:
        line = b.group(1) or b.group(3) or b.group(5)
        stat = STATS[b.group(2) or b.group(4) or b.group(6)]
        # Only an unqualified player name or a matching over leg proves N+.
        # Proof cannot turn an Under or an unrelated alternate line into Over.
        match = re.fullmatch(r'(.+?)(?: Over(?: \+?([0-9]+)\.5)?)?', selection)
        if not match or (match.group(2) is not None and int(match.group(2)) + 1 != int(line)):
            return None
        player = match.group(1).strip()
        if re.search(r'\b(?:under|over)\b|[0-9+/]|(?:^| )-|-(?: |$)', player, re.I):
            return None
        if not player or odds['player_props'][stat][player]['lines'][line] != price:
            raise ValueError('normalized prop differs')
        return (stat, player, line, 'over')
    return None


def inspect(odds_bytes, *, expected_day, expected_tag, expected_event_id,
            observed_at, official_tip, cutoff_at):
    """Produce aggregate local receipt; failures return reason codes only.

    A successful status proves internal consistency only, not provider origin,
    complete source coverage, trusted wall-clock synchronization or a price
    actually offered at a given instant. `observed_at` must be recorded by the
    caller immediately after reading exactly `odds_bytes`.
    """
    def fail(reason):
        return {'version': SCHEMA, 'status': 'unverified', 'reason': reason,
                'independent_time_proven': False}
    try:
        if not isinstance(odds_bytes, bytes) or not odds_bytes:
            return fail('invalid_input')
        day = date.fromisoformat(expected_day)
        if day.isoformat() != expected_day or not isinstance(expected_tag, str) or not re.fullmatch(r'[A-Z]{2,4}_[A-Z]{2,4}', expected_tag):
            return fail('invalid_identity')
        event_id = _id(expected_event_id)
        observed, tip, cutoff = map(_time, (observed_at, official_tip, cutoff_at))
        if tip.astimezone(ZoneInfo('Australia/Sydney')).date() != day:
            return fail('invalid_identity')
        if observed >= cutoff or cutoff >= tip:
            return fail('late_observation')
        def unique(pairs):
            result = {}
            for key, value in pairs:
                if key in result: raise ValueError('duplicate JSON')
                result[key] = value
            return result
        def bad_constant(_): raise ValueError('invalid JSON number')
        odds = json.loads(odds_bytes, object_pairs_hook=unique, parse_constant=bad_constant)
        if not isinstance(odds, dict) or odds.get('source') != 'Sportsbet_Extractor':
            return fail('wrong_source')
        if (odds.get('target_analysis_date') != expected_day
                or f"{odds.get('away_team')}_{odds.get('home_team')}" != expected_tag
                or _id(odds.get('sportsbet_event_id')) != event_id):
            return fail('identity_mismatch')
        book_tip = _time(odds['event_start_time'])
        if cutoff >= book_tip:
            return fail('late_observation')
        if book_tip != tip:
            return fail('tip_conflict')
        source = odds.get('research_source_capture')
        if not isinstance(source, dict):
            return fail('source_missing')
        if (source.get('version') != 1 or source.get('source') != 'sportsbet_response_projection'
                or source.get('mapping_scope') != 'partial_unverified' or _id(source.get('event_id')) != event_id):
            return fail('source_identity')
        capture = _time(source['response_completed_at_utc'])
        if capture > observed or capture >= min(cutoff, tip, book_tip):
            return fail('capture_time')
        normalized = {key: odds.get(key) for key in ('game_lines', 'player_props', 'player_props_two_way')}
        normalized_sha = sha256(_encoded(normalized)).hexdigest()
        if source.get('normalized_odds_sha256') != normalized_sha:
            return fail('normalized_digest')
        rows = source['source_rows']
        omitted = source.get('ambiguous_rows_omitted')
        if not isinstance(rows, list) or not rows or type(omitted) is not int or omitted < 0:
            return fail('source_rows_invalid')
        source_ids, outcome_ids, identities, prop_keys = set(), set(), set(), set()
        market_names, market_ids = {}, {}
        matched = unsupported = 0
        for row in rows:
            if not isinstance(row, dict) or set(row) != {'market_id', 'outcome_id', 'market', 'selection', 'source_price', 'normalized_price'}:
                return fail('source_rows_invalid')
            market_id, outcome_id = _id(row['market_id']), _id(row['outcome_id'])
            if not isinstance(row['market'], str) or not row['market'] or not isinstance(row['selection'], str) or not row['selection']:
                return fail('source_rows_invalid')
            pair, identity = (market_id, outcome_id), (row['market'], row['selection'])
            if (pair in source_ids or outcome_id in outcome_ids or identity in identities
                    or market_names.get(row['market'], market_id) != market_id
                    or market_ids.get(market_id, row['market']) != row['market']):
                return fail('duplicate_source')
            source_ids.add(pair); outcome_ids.add(outcome_id); identities.add(identity)
            market_names[row['market']] = market_id; market_ids[market_id] = row['market']
            _source_price(row)
            key = _map_prop(row, odds)
            if key is None:
                unsupported += 1
            elif key in prop_keys:
                return fail('duplicate_normalized')
            else:
                prop_keys.add(key); matched += 1
        if not matched:
            return fail('no_supported_mapping')
        body = {'version': SCHEMA, 'status': 'local_partial', 'independent_time_proven': False,
                'odds_sha256': sha256(odds_bytes).hexdigest(), 'normalized_odds_sha256': normalized_sha,
                'source_projection_sha256': sha256(_encoded(source)).hexdigest(),
                'response_completed_at_utc': capture.isoformat(), 'observed_at_utc': observed.isoformat(),
                'source_rows': len(rows), 'matched_prop_sides': matched, 'unsupported_rows': unsupported,
                'ambiguous_source_rows_omitted': omitted}
        return {**body, 'receipt_sha256': sha256(_encoded(body)).hexdigest()}
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, UnicodeError, RecursionError, ZeroDivisionError):
        return fail('invalid_or_mismatch')
