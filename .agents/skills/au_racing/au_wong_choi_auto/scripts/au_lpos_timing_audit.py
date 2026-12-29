"""Anonymous timing diagnostics for already verified AU sectional seals.

This does not establish ingestion, page provenance, browser publication or
independent clock evidence. Missing seals are outside the supplied population.
"""
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
import hashlib
import json
import re

from au_lpos_common import _norm, valid_prerace_snapshot, venue_key
from au_lpos_input_audit import FIELDS, audit_inputs
from au_sectional_split_quality import SEG, TAILS, cumulative_start, examine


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
    # The earliest known jump can differ after a delay. Compare the day, not
    # exact seconds. The timetable itself must predate this seal.
    number = str(race['race'])
    epoch = table['races'][number]
    zone = sealed["tz_basis"]["timezone"]
    if (not isinstance(zone, str) or not zone.startswith("Australia/")
            or type(epoch) is not int or
            datetime.fromtimestamp(epoch, ZoneInfo(zone)).date().isoformat() != race["date"]
            or _time(table["fetched_at"]) > seal.created):
        raise ValueError("timetable day or time mismatch")
    event = table['events'][number]['id']
    if type(event) is not int or event <= 0:
        raise ValueError('missing event id')
    return event


def audit(races, pages):
    """Return aggregate, mutually exclusive race classes; no raw rows emitted."""
    grouped = defaultdict(list)
    unassigned = 0
    events = Counter()
    for page in pages:
        if isinstance(page, dict) and type(page.get("event_id")) is int:
            events[page["event_id"]] += 1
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
            if (events[event] != 1 or type(page.get('event_id')) is not int or page['event_id'] != event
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


def _verified_extras(race, active, others):
    """Only a contemporaneous, hash-verified scratched entry can explain an extra runner."""
    seal = race['seal']
    card = f"{race['date'][5:]} Race {race['race']} Racecard.md"
    text = seal.verified(card).decode('utf-8')
    starters, withdrawn, seen, numbers = set(), set(), set(), set()
    for line in text.splitlines():
        if not re.match(r'^\d+\.', line):
            continue
        match = re.fullmatch(r'([1-9]\d*)\. (.+?) (?:- (status:Scratched)|\([^()]*\))', line)
        if not match:
            raise ValueError('unreadable starter')
        n, name = int(match[1]), _norm(match[2])
        if not name or n in numbers or name in seen:
            raise ValueError('conflicting card')
        numbers.add(n)
        seen.add(name)
        (withdrawn if match[3] else starters).add((n, name))
    return active == starters and others <= withdrawn


def segment_coverage(races, pages, *, expected):
    """Count only verified pre-seal pages; expected is a list of (day, venue, race).

    Race identities are supplied independently by the caller. Results contain
    counts only. A complete set of segments must belong to the same prior run;
    no independent starting-position measurement is supplied by this API.
    """
    def identity(item):
        day, venue, number = item
        if (not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
                or not isinstance(venue, str) or not venue_key(venue)
                or type(number) is not int or number < 1):
            raise ValueError('invalid expected race')
        return day, venue_key(venue), number

    if not isinstance(expected, (list, tuple)) or not expected:
        raise ValueError('expected race inventory required')
    keys = [identity(item) for item in expected]
    if len(keys) != len(set(keys)):
        raise ValueError('duplicate expected race')
    by_race = defaultdict(list)
    for race in races:
        key = identity((race['date'], race['venue'], race['race']))
        if key not in keys:
            raise ValueError('race outside expected inventory')
        by_race[key].append(race)
    counts = Counter(expected_races=len(keys), independent_start_data=0)
    for key in keys:
        candidates = by_race[key]
        if not candidates:
            counts['missing_sealed_race'] += 1
            continue
        if len(candidates) != 1:
            counts['duplicate_sealed_race'] += 1
            continue
        race = candidates[0]
        status = audit([race], pages)
        if not (status['before_seal_with_signal'] or status['before_seal_no_signal']):
            for reason in ('missing_page', 'unknown', 'after_jump', 'after_seal_start'):
                counts['race_' + reason] += status[reason]
            continue
        matching = [p for p in pages if isinstance(p, dict) and isinstance(p.get('venue'), str)
                    and (p.get('day'), venue_key(p['venue']), p.get('race')) == key]
        if len(matching) != 1:
            counts['race_unknown'] += 1
            continue
        runners = race['rows']
        mobile = matching[0]['runners']
        try:
            def runner_id(row, number_key):
                number, name = row[number_key], row['name']
                if type(number) is not int or number < 1 or not isinstance(name, str) or not _norm(name):
                    raise ValueError('invalid runner')
                return number, _norm(name)
            left = [runner_id(row, 'n') for row in runners]
            right = [runner_id(row, 'number') for row in mobile]
            if (not left or len({n for n, _ in left}) != len(left)
                    or len({name for _, name in left}) != len(left)
                    or len({n for n, _ in right}) != len(right)
                    or len({name for _, name in right}) != len(right)
                    or not set(left) <= set(right)):
                raise ValueError('ambiguous roster')
            extra = set(right) - set(left)
            if extra:
                if not _verified_extras(race, set(left), extra):
                    raise ValueError('unconfirmed withdrawal')
                mobile = [row for row, key in zip(mobile, right) if key not in extra]
                counts['races_with_verified_withdrawals'] += 1
                counts['withdrawn_excluded'] += len(extra)
        except (KeyError, TypeError, ValueError, AttributeError, OSError):
            counts['race_roster_unverified'] += 1
            continue
        counts['verified_races'] += 1
        counts['verified_runners'] += len(left)
        counts.update(audit_inputs(race, mobile))
        target = date.fromisoformat(key[0])
        for horse in mobile:
            runs = horse.get('runs')
            if not isinstance(runs, list):
                counts['runner_invalid_history'] += 1
                continue
            by_day = defaultdict(list)
            for run in runs:
                try:
                    raw_day = run['date']
                    when = date.fromisoformat(raw_day)
                    if when.isoformat() != raw_day or when >= target:
                        raise ValueError('not prior')
                    by_day[when].append(run)
                except (KeyError, ValueError, TypeError):
                    counts['invalid_or_nonprior_runs'] += 1
            seen = set()
            for same_day in by_day.values():
                if len(same_day) != 1:
                    counts['duplicate_date_runs'] += len(same_day)
                    continue
                run = same_day[0]
                if not isinstance(run.get('split'), dict) or not isinstance(run.get('kmh'), dict):
                    counts['invalid_run'] += 1
                    continue
                quality = examine(run)
                if quality['invalid_distance']:
                    counts['invalid_run'] += 1
                    continue
                counts['valid_prior_runs'] += 1
                for label, (start, _) in SEG.items():
                    if start == run['distance']:
                        counts['first_candidate'] += 1
                        counts['first_valid' if quality['valid_' + label] else
                               'first_blank' if quality['blank_' + label] else 'first_invalid'] += 1
                    if start > run['distance']:
                        counts['cell_insufficient_distance'] += 1
                    elif quality['blank_' + label]:
                        counts['cell_missing'] += 1
                        counts['cell_placeholder'] += quality['placeholder_' + label]
                    elif quality['valid_' + label]:
                        counts['cell_valid'] += 1
                    else:
                        counts['cell_invalid'] += 1
                groups = {group for group in ('first', 'middle', 'last')
                          if quality['exact_' + group + '_200']}
                seen.update(groups)
                # Count subtraction separately from actual cells. In particular, never
                # add these to "first", even if the residual length happens to be 200m.
                for tail in TAILS:
                    status, estimate = cumulative_start(run, tail, quality=quality)
                    counts[f'lead_to_{tail}_{status}'] += 1
                    if estimate is not None:
                        length, _ = estimate
                        seen.add(f'lead_to_{tail}')
                        if length == 200:
                            counts[f'lead_to_{tail}_residual_200'] += 1
                        if {'middle', 'last'} <= groups:
                            seen.add(f'lead_to_{tail}_with_middle_last')
                        # An overlapping middle cell would double count part of
                        # the inferred interval. Report disjoint coverage separately.
                        if ('middle' in groups and 'last' in groups
                                and 2 * length <= run['distance'] - 200):
                            seen.add(f'lead_to_{tail}_disjoint')
                if len(groups) == 3:
                    seen.add('all_three_same_run')
                    counts['runs_all_three_same_run'] += 1
                if all(quality['valid_' + label] for label in SEG):
                    seen.add('six_same_run')
                    counts['runs_six_same_run'] += 1
            for name in seen:
                counts['runner_' + name] += 1
    for name in ('missing_sealed_race', 'duplicate_sealed_race', 'race_missing_page',
                 'race_unknown', 'race_after_jump', 'race_after_seal_start',
                 'race_roster_unverified', 'verified_races', 'verified_runners',
                 'races_with_verified_withdrawals', 'withdrawn_excluded',
                 'runner_invalid_history', 'invalid_or_nonprior_runs', 'duplicate_date_runs',
                 'invalid_run', 'valid_prior_runs', 'cell_insufficient_distance',
                 'first_candidate', 'first_blank', 'first_valid', 'first_invalid',
                 'cell_missing', 'cell_placeholder', 'cell_valid', 'cell_invalid', 'runner_first',
                 'runner_middle', 'runner_last', 'runner_all_three_same_run',
                 'runner_six_same_run', 'runs_all_three_same_run', 'runs_six_same_run'):
        counts.setdefault(name, 0)
    for field in FIELDS:
        counts.setdefault(field, 0)
    for tail in TAILS:
        for kind in ('estimated', 'missing_mobile', 'nonpositive', 'outside', 'invalid_total', 'residual_200'):
            counts.setdefault(f'lead_to_{tail}_{kind}', 0)
        for suffix in ('', '_with_middle_last', '_disjoint'):
            counts.setdefault(f'runner_lead_to_{tail}{suffix}', 0)
    return dict(sorted(counts.items()))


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
