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
