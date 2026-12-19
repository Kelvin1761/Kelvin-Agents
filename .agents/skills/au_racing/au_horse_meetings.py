"""Shared selection of Australian thoroughbred meetings from AllRacing."""


from contextlib import contextmanager
from contextvars import ContextVar


def _au_horse_meetings(payload):
    for day in (payload or {}).get('dates') or []:
        for section in day.get('sections') or []:
            if str(section.get('raceType') or '').lower() != 'horse':
                continue
            for meeting in section.get('meetings') or []:
                if (meeting.get('regionName') == 'Australia'
                        and not meeting.get('isInternational')
                        and str(meeting.get('name') or '').strip()):
                    yield meeting


# The durable mapping is committed only after the very first page fetch.
# Bind its in-flight discovery record to just this synchronous page batch.

active_race_plan = ContextVar("active_race_plan", default=None)


@contextmanager
def race_page_plan(day, plan):
    token = active_race_plan.set({**plan, "date": day})
    try:
        yield
    finally:
        active_race_plan.reset(token)
