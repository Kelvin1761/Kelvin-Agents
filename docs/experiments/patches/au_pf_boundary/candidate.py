"""Research-only PF boundary candidate. Not imported by the scoring engine.

Run-level known_as_of is required as evidence of availability; it must itself
be supported by independent provenance before this candidate could be used.
"""
import json
import re
from datetime import date
from pathlib import Path

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


def day(value):
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def select(meetings, meeting_name, race_number, *, enabled=False):
    """Return eligible runs per horse; absence of provenance fails closed."""
    if not enabled or not isinstance(meetings, dict) or not isinstance(meeting_name, str):
        return {}
    meeting = meetings.get(meeting_name)
    if not isinstance(meeting, dict):
        return {}
    target = day(meeting.get('target_date'))
    labels = _DATE.findall(meeting_name)
    if target is None or labels != [target.isoformat()]:
        return {}
    races = meeting.get('races')
    race = races.get(str(race_number)) if isinstance(races, dict) else None
    if not isinstance(race, dict):
        return {}
    result = {}
    for horse, entry in race.items():
        if not isinstance(entry, dict) or not isinstance(entry.get('runs'), list):
            continue
        accepted = []
        for run in entry['runs']:
            if not isinstance(run, dict):
                continue
            when, known = day(run.get('run_date')), day(run.get('known_as_of'))
            if when is not None and known is not None and when <= known < target:
                accepted.append(dict(run))
        if accepted:
            result[str(horse)] = accepted
    return result


def load(root, filename):
    """No process-global cache: switching roots cannot reuse another corpus."""
    try:
        payload = json.loads((Path(root) / filename).read_text(encoding='utf-8'))
        meetings = payload.get('meetings')
        return meetings if isinstance(meetings, dict) else {}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}
