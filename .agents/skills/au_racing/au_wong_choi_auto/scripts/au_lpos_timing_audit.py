"""Anonymous timing diagnostics for already verified AU sectional seals.

This does not establish ingestion, page provenance, browser publication or
independent clock evidence. Missing seals are outside the supplied population.
"""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json

from au_lpos_common import valid_prerace_snapshot, venue_key


def _time(value):
    value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError('missing timezone')
    return value


def _event_id(race):
    seal = race['seal']
    sealed = json.loads(seal.verified('Race_Start_Times.sealed.json'))
    raw = seal.verified('Race_Start_Times.json')
    if (sealed['source']['name'] != 'Race_Start_Times.json'
            or sealed['source']['sha256'] != hashlib.sha256(raw).hexdigest()):
        raise ValueError('unmatched timetable')
    table = json.loads(raw)
    if (table.get('source') != 'sportsbet-allracing'
            or venue_key(table.get('venue')) != venue_key(race['venue'])):
        raise ValueError('unverified timetable identity')
    event = table['events'][str(race['race'])]['id']
    if type(event) is not int or event <= 0:
        raise ValueError('missing event id')
    return event


def audit(races, pages):
    """Return aggregate, mutually exclusive race classes; no raw rows emitted."""
    grouped = defaultdict(list)
    unassigned = 0
    for page in pages:
        try:
            day, venue, number = page['day'], venue_key(page['venue']), page['race']
            if not isinstance(day, str) or not venue or type(number) is not int or number < 1:
                raise ValueError('invalid identity')
            grouped[(day, venue, number)].append(page)
        except (KeyError, ValueError, TypeError, AttributeError):
            unassigned += 1
    counts = Counter(races=len(races), unassigned_pages=unassigned)
    for race in races:
        rows = race['rows']
        signal = any(r.get('status') == 'ok' for r in rows)
        counts['sealed_signal'] += int(signal)
        try:
            seal, jump = race['seal'], race['jump']
            created, completed = seal.created, seal.completed
            if (created.tzinfo is None or created.utcoffset() is None or completed is None
                    or completed.tzinfo is None or completed.utcoffset() is None
                    or jump.tzinfo is None or jump.utcoffset() is None
                    or not created <= completed < jump):
                raise ValueError('unverified seal time')
            event = _event_id(race)
            candidates = grouped.get((race['date'], venue_key(race['venue']), race['race']), [])
            if not candidates:
                counts['unknown' if unassigned else 'missing_page'] += 1
                continue
            if len(candidates) != 1:
                raise ValueError('ambiguous page')
            page = candidates[0]
            fetched = _time(page['fetched_at'])
            if (type(page.get('event_id')) is not int or page['event_id'] != event
                    or page.get('day') != race['date'] or not isinstance(page.get('runners'), list)):
                raise ValueError('identity mismatch')
            if fetched >= jump:
                counts['after_jump'] += 1
            elif fetched >= created:
                counts['after_seal_start'] += 1
            elif not valid_prerace_snapshot(page, event_id=event, race_day=race['date'],
                                            scored_at=created, jump_at=jump):
                raise ValueError('invalid page')
            else:
                counts['before_seal_with_signal' if signal else 'before_seal_no_signal'] += 1
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            counts['unknown'] += 1
    for key in ('sealed_signal', 'missing_page', 'unknown', 'after_jump', 'after_seal_start',
                'before_seal_with_signal', 'before_seal_no_signal'):
        counts.setdefault(key, 0)
    return dict(counts)


def main():
    import argparse
    from pathlib import Path
    import au_mobile_sectionals
    import au_sectional_audit
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--day', required=True)
    args = parser.parse_args()
    races, exclusions = au_sectional_audit.collect(args.root, args.day)
    pages = au_mobile_sectionals.load_prerace(args.day, before=datetime.now(timezone.utc), root=args.root)
    print(json.dumps({'timing': audit(races, pages), 'seal_exclusions': exclusions}, sort_keys=True))


if __name__ == '__main__':
    main()
