from dataclasses import replace
from datetime import date, datetime, timezone, timedelta

from tennis_wc.sources.calendar_surface_candidate import CalendarSurface, resolve_calendar_surface


NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)
ROW = CalendarSurface('event-123', 'ATP', date(2026, 10, 1), date(2026, 10, 7),
                      'hard', 'indoor', NOW, 'https://example.org/calendar')


def resolve(records=None, **kw):
    args = dict(event_key='event-123', tour='ATP', match_date=date(2026, 10, 2),
                as_of=NOW, match_start=NOW + timedelta(days=1), records=records if records is not None else [ROW])
    args.update(kw)
    return resolve_calendar_surface(**args)


def test_disabled_and_explicit_exact_match():
    assert resolve() is None
    assert resolve(enabled=True) == ROW
    assert resolve(enabled=True, event_key='event-12') is None
    assert resolve(enabled=True, tour='WTA') is None


def test_future_naive_or_wrong_edition_is_rejected():
    assert resolve([replace(ROW, observed_at=NOW + timedelta(seconds=1))], enabled=True) is None
    assert resolve([replace(ROW, observed_at=NOW.replace(tzinfo=None))], enabled=True) is None
    assert resolve(enabled=True, as_of=NOW.replace(tzinfo=None)) is None
    assert resolve(enabled=True, match_start=NOW) is None
    assert resolve(enabled=True, match_start=NOW.replace(tzinfo=None)) is None
    assert resolve(enabled=True, match_date=date(2027, 10, 2)) is None


def test_conflict_or_missing_evidence_is_rejected():
    assert resolve([ROW, replace(ROW, surface='clay')], enabled=True) is None
    assert resolve([ROW, replace(ROW, indoor_outdoor='outdoor')], enabled=True) is None
    assert resolve([ROW, replace(ROW, end=date(2026, 10, 8))], enabled=True) is None
    assert resolve([replace(ROW, indoor_outdoor='')], enabled=True) is None
    assert resolve([replace(ROW, source_url='')], enabled=True) is None
