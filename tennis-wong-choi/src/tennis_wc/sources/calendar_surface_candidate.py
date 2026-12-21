"""Disconnected, opt-in resolver for explicitly verified event calendars.

The caller supplies cached observations; this module performs no fetch or writes.
Event keys must be curated exact aliases, not guessed from a city or fuzzy name.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class CalendarSurface:
    event_key: str
    tour: str
    start: date
    end: date
    surface: str
    indoor_outdoor: str
    observed_at: datetime
    source_url: str


def resolve_calendar_surface(*, enabled: bool = False, event_key: str, tour: str,
                             match_date: date, as_of: datetime, match_start: datetime,
                             records: list[CalendarSurface]) -> CalendarSurface | None:
    """Return only an unambiguous same-edition observation available by as_of."""
    if (not enabled or not event_key or not tour or as_of.utcoffset() is None
            or match_start.utcoffset() is None or as_of >= match_start):
        return None
    candidates = []
    for record in records:
        if (record.event_key != event_key or record.tour != tour
                or record.start > match_date or match_date > record.end
                or record.start.year != match_date.year
                or record.end.year != match_date.year
                or record.observed_at.utcoffset() is None
                or record.observed_at > as_of
                or record.surface not in {'hard', 'clay', 'grass', 'carpet'}
                or record.indoor_outdoor not in {'indoor', 'outdoor'}
                or not record.source_url.startswith('https://')):
            continue
        candidates.append(record)
    # Reject even if surface agrees: simultaneous editions are not one event.
    identities = {(r.start, r.end, r.surface, r.indoor_outdoor) for r in candidates}
    if len(identities) != 1:
        return None
    return max(candidates, key=lambda r: r.observed_at)
