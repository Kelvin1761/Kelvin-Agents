"""Offline, fail-closed matching of *asserted* public-document metadata.

Inputs are untrusted assertions, not proof of an official or historical capture.
This module never fetches URLs or reads production data.
"""
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import re
import unicodedata

HK = ZoneInfo('Asia/Hong_Kong')
PATHS = {
    'racing.hkjc.com': {'/zh-hk/local/info/summary', '/zh-hk/local/information/entries'},
    'www.hkjc.com': {'/english/pressrelease/mcs01_showhtml.asp'},
}
LEG_COUNTS = {'3T': 3, 'DT': 2, 'SIX_UP': 6, 'SIX_WIN_BONUS': 6}


def instant(value):
    if not isinstance(value, str):
        raise ValueError('missing timestamp')
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError as exc:
        raise ValueError('invalid timestamp') from exc
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('timestamp must be aware')
    return result


def official_link(value):
    if not isinstance(value, str) or any(ord(c) < 33 for c in value) or '\\' in value:
        return False
    try:
        u = urlsplit(value)
        return (u.scheme == 'https' and u.hostname in PATHS and u.path in PATHS[u.hostname]
                and u.username is None and u.password is None and u.port in (None, 443)
                and not u.fragment)
    except ValueError:
        return False


def market(kind, ordinal, legs):
    if kind not in LEG_COUNTS or type(ordinal) is not int or ordinal < 1:
        raise ValueError('market or ordinal')
    if (not isinstance(legs, list) or len(legs) != LEG_COUNTS[kind]
            or any(type(x) is not int or x < 1 for x in legs)
            or legs != list(range(legs[0], legs[0] + len(legs)))):
        raise ValueError('legs')
    return kind, ordinal, tuple(legs)


def candidate(document, target):
    """Return minimal candidate metadata, never a verified receipt.

    Even matching values, known official host, hash and timestamps are assertions;
    external immutable capture and content verification remain mandatory.
    """
    if not official_link(document.get('url')):
        raise ValueError('source URL')
    if not re.fullmatch(r'[0-9a-f]{64}', document.get('sha256', '')):
        raise ValueError('digest')
    capture, decision, start = map(instant, (document.get('captured_at'), target.get('decision_at'), target.get('start_at')))
    if not capture <= decision < start:
        raise ValueError('timing')
    if document.get('published_at') is not None and instant(document['published_at']) > capture:
        raise ValueError('publication after capture')
    day, venue = target.get('day'), target.get('venue')
    if venue not in ('ST', 'HV') or start.astimezone(HK).date().isoformat() != day:
        raise ValueError('meeting identity')
    if document.get('day') != day or document.get('venue') != venue:
        raise ValueError('document meeting')
    key = market(target.get('pool'), target.get('ordinal'), target.get('legs'))
    records = document.get('records')
    if not isinstance(records, list):
        raise ValueError('records')
    matches = []
    for row in records:
        if not isinstance(row, dict):
            raise ValueError('malformed record')
        row_key = market(row.get('pool'), row.get('ordinal'), row.get('legs'))
        if row_key == key:
            matches.append(row)
    if len(matches) != 1:
        raise ValueError('missing or ambiguous market')
    row = matches[0]
    if row.get('amount_kind') not in ('jackpot_hkd', 'estimated_dividend_hkd'):
        raise ValueError('amount kind')
    if row.get('amount_kind') != target.get('amount_kind'):
        raise ValueError('amount kind mismatch')
    amount = row.get('amount_hkd')
    if type(amount) is not int or amount < 0:
        raise ValueError('unknown or invalid amount')
    return {'status': 'candidate_unverified', 'requires_external_receipt': True,
            'pool': key[0], 'ordinal': key[1], 'legs': list(key[2]),
            'amount_kind': row['amount_kind'], 'amount_hkd': amount}


def _name(value):
    if not isinstance(value, str):
        raise ValueError('missing name')
    value = ' '.join(unicodedata.normalize('NFKC', value).split())
    if not value:
        raise ValueError('missing name')
    return value


def roster_match(left, right):
    """Strict identity cross-check; neither input is independent provenance."""
    for field in ('day', 'venue', 'race', 'start_at'):
        if left.get(field) != right.get(field) or left.get(field) is None:
            raise ValueError('race mismatch')
    if left['venue'] not in ('ST', 'HV') or type(left['race']) is not int or left['race'] < 1:
        raise ValueError('race identity')
    if instant(left['start_at']).astimezone(HK).date().isoformat() != left['day']:
        raise ValueError('day mismatch')
    for side in (left, right):
        if instant(side.get('captured_at')) >= instant(side['start_at']):
            raise ValueError('not pre-race')
    def rows(side):
        runners = side.get('runners')
        if not isinstance(runners, list) or not runners:
            raise ValueError('missing roster')
        result, ids = {}, set()
        for row in runners:
            if not isinstance(row, dict) or type(row.get('number')) is not int or row['number'] < 1:
                raise ValueError('number')
            ident = row.get('horse_id')
            if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9]+', ident):
                raise ValueError('horse id')
            if row['number'] in result or ident in ids or row.get('status') not in ('active', 'scratched'):
                raise ValueError('duplicate or missing status')
            ids.add(ident)
            result[row['number']] = (ident, _name(row.get('name_en')), _name(row.get('name_zh')), row['status'])
        return result
    if rows(left) != rows(right):
        raise ValueError('roster mismatch')
    return {'status': 'candidate_unverified', 'requires_external_receipt': True}
