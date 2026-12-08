"""Shared, clock-only decision for an NBA game without a final result.

Callers must persist a void decision before treating it as settled.  This
function alone cannot preserve the decision if a later result appears.
"""
from datetime import datetime, timedelta, timezone


def _utc(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def postponed_void(now, tip, has_final):
    """Return whether a game without a final has reached tip + 48 hours.

    Missing, malformed or timezone-naive times are never guessed. Callers
    must separately report those cases as diagnostics.
    """
    now, tip = _utc(now), _utc(tip)
    return bool(not has_final and now is not None and tip is not None
                and now >= tip + timedelta(hours=48))
