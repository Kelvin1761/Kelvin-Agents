"""Shared, fail-closed ordering for witnessed racing decisions."""
from datetime import datetime, timezone
import json


def _utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('timezone required')
    return value.astimezone(timezone.utc)


def valid_witness(decision_at, observed_at, sealed_start, *, registered_at=None, cutoff=None):
    """Require registration < decision <= witness < start and first-race cutoff.

    A missing registration is permitted only for checking the independent witness;
    callers admitting a forward sample must supply it.
    """
    try:
        decision, observed, start = map(_utc, (decision_at, observed_at, sealed_start))
        return (decision <= observed < start
                and (registered_at is None or _utc(registered_at) < decision)
                and (cutoff is None or observed < _utc(cutoff)))
    except (TypeError, ValueError, OverflowError):
        return False


def sealed_race_times(raw, decision_at, race):
    """Read the sealed race and first-race times; never fall back to live data.

    The caller must first verify the bytes against the snapshot manifest.
    """
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate key')
            result[key] = value
        return result

    try:
        if type(raw) is not bytes or type(race) is not int or race < 1:
            return None
        doc = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
        if not isinstance(doc, dict) or doc.get('status') == 'unavailable':
            return None
        if _utc(doc['decision_at']) != _utc(decision_at):
            return None
        races = doc['races']
        if not isinstance(races, dict):
            return None
        missing = doc.get('missing')
        if not isinstance(missing, list) or missing or not races:
            return None
        start = _utc(races[str(race)])
        first = min(_utc(value) for value in races.values())
        return start, first
    except (KeyError, TypeError, ValueError, OverflowError, UnicodeError):
        return None


def hkjc_card_identity(raw, meeting, race):
    """Validate date, race number and venue, also for replay cards without a clock."""
    import re
    from datetime import date
    day = date.fromisoformat(meeting[:10])
    venues = {'ShaTin': '沙田', 'HappyValley': '跑馬地', '沙田': '沙田', '跑馬地': '跑馬地'}
    venue = venues.get(meeting[11:])
    if venue is None:
        raise ValueError('invalid racecard venue')
    content = raw.decode('utf-8')
    def field(pattern):
        matches = re.findall(pattern, content, re.M)
        if len(matches) != 1:
            raise ValueError('invalid racecard field')
        return matches[0]
    if (field(r'^日期[:：][ \t]*(\d{4}-\d{2}-\d{2})[ \t]*$') != day.isoformat()
            or field(r'^場次[:：][ \t]*第[ \t]*(\d+)[ \t]*場[ \t]*$') != str(race)
            or field(r'^地點[:：][ \t]*(\S+)[ \t]*$') != venue):
        raise ValueError('racecard identity mismatch')
    return day, content


def parse_hkjc_card(raw, meeting, race):
    """Parse identity and scheduled start from sealed racecard bytes."""
    import re
    from zoneinfo import ZoneInfo
    day, content = hkjc_card_identity(raw, meeting, race)
    time_fields = re.findall(r'^(?:開跑)?時間[:：][^\r\n]*', content, re.M)
    if len(time_fields) != 1:
        raise ValueError('invalid racecard time')
    hm = re.fullmatch(r'(?:開跑)?時間[:：][ \t]*(\d{1,2}):(\d{2})[ \t]*', time_fields[0])
    if hm is None:
        raise ValueError('invalid racecard time')
    return datetime(day.year, day.month, day.day, int(hm[1]), int(hm[2]), tzinfo=ZoneInfo('Asia/Hong_Kong')).astimezone(timezone.utc)
