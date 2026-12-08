"""Shared, fail-closed ordering for witnessed racing decisions."""
from datetime import datetime, timezone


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
