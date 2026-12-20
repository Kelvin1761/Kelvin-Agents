"""In-memory sectional page binding for an externally sealed receipt.

Content hashes and caller-supplied timestamps do not prove origin or clock time.
This module does not capture, persist, publish or authenticate source bytes.
"""
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

SCRIPTS = Path(__file__).resolve().parents[4] / '.agents/skills/au_racing/au_wong_choi_auto/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import au_mobile_sectionals as mobile
from au_lpos_common import _norm, valid_prerace_snapshot, venue_key

SOURCE = 'sportsbetform-mobile-sectionals'
MAX_BYTES = 4 * 1024 * 1024


def _clock(value):
    if not isinstance(value, str):
        raise ValueError('timestamp must be an aware ISO string')
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None:
        raise ValueError('timestamp requires timezone')
    return parsed.astimezone(timezone.utc)


def _roster(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError('missing roster')
    out = []
    for item in rows:
        if not isinstance(item, dict):
            raise ValueError('invalid runner')
        number, name = item.get('number'), item.get('name')
        if type(number) is not int or number < 1 or not isinstance(name, str) or not _norm(name):
            raise ValueError('invalid runner identity')
        out.append((number, _norm(name)))
    if len({n for n, _ in out}) != len(out) or len({n for _, n in out}) != len(out):
        raise ValueError('ambiguous runner identities')
    return sorted(out)


def make_receipt(raw, *, slot, event_id, day, venue, race, captured_at,
                 scored_at, jump_at, roster):
    """Bind exact HTML bytes to a caller-verified full roster and timing.

    Roster entries are {'number': integer, 'name': string}. The returned
    metadata contains no page text or names. Caller must independently verify
    source, roster, event, timestamps and externally seal the whole receipt.
    """
    if (type(raw) is not bytes or not mobile.MIN_BYTES <= len(raw) <= MAX_BYTES
            or type(event_id) is not int or event_id < 1
            or type(race) is not int or race < 1
            or not isinstance(slot, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', slot)
            or not isinstance(venue, str) or not venue_key(venue)
            or not isinstance(day, str) or date.fromisoformat(day).isoformat() != day):
        raise ValueError('invalid page metadata')
    captured, scored, jump = map(_clock, (captured_at, scored_at, jump_at))
    if scored >= jump:
        raise ValueError('invalid scoring cutoff')
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError as exc:
        raise ValueError('page must be UTF-8') from exc
    if mobile.MARKER not in text:
        raise ValueError('missing sectional page marker')
    runners = mobile.parse(text)
    expected, observed = _roster(roster), _roster(runners)
    if expected != observed:
        raise ValueError('roster mismatch')
    page = {'day': day, 'event_id': event_id, 'fetched_at': captured.isoformat(), 'runners': runners}
    if not valid_prerace_snapshot(page, event_id=event_id, race_day=day, scored_at=scored, jump_at=jump):
        raise ValueError('page not before scoring')
    roster_bytes = json.dumps(expected, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    return {'version': 1, 'source_id': SOURCE, 'slot': slot, 'event_id': event_id,
            'day': day, 'venue': venue_key(venue), 'race': race,
            'captured_at': captured.isoformat(), 'scored_at': scored.isoformat(),
            'jump_at': jump.isoformat(), 'content_sha256': hashlib.sha256(raw).hexdigest(),
            'roster_sha256': hashlib.sha256(roster_bytes).hexdigest(), 'runner_count': len(expected)}


def verify_receipt(receipt, raw, *, peers=(), **kwargs):
    """Check an independently retained receipt against exact bytes and inputs.

    ``peers`` is the complete caller-supplied set of receipts for the relevant
    source, event and day. It detects contradictory content at the same instant;
    it cannot prove the set is complete or independently authenticate a clock.
    """
    actual = make_receipt(raw, **kwargs)
    try:
        same_receipt = (isinstance(receipt, dict)
                        and json.dumps(receipt, sort_keys=True, allow_nan=False, separators=(',', ':'))
                        == json.dumps(actual, sort_keys=True, allow_nan=False, separators=(',', ':')))
    except (TypeError, ValueError):
        same_receipt = False
    if not same_receipt:
        raise ValueError('receipt mismatch')
    for peer in peers:
        if not isinstance(peer, dict):
            raise ValueError('invalid peer receipt')
        try:
            if (not isinstance(peer['source_id'], str) or type(peer['event_id']) is not int
                    or peer['event_id'] < 1 or not isinstance(peer['day'], str)
                    or date.fromisoformat(peer['day']).isoformat() != peer['day']):
                raise ValueError('invalid peer identity')
            same = (peer['source_id'] == actual['source_id'] and peer['event_id'] == actual['event_id']
                    and peer['day'] == actual['day'] and _clock(peer['captured_at']) == _clock(actual['captured_at']))
            digest = peer['content_sha256']
            if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
                raise ValueError('invalid peer digest')
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('invalid peer receipt') from exc
        if same and digest != actual['content_sha256']:
            raise ValueError('conflicting content at capture time')
    return {'status': 'matched_conditional_on_external_evidence',
            'independent_source_and_clock_verified': False}
