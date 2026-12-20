"""Read-only AU Fixed Q health from explicitly supplied meeting folders.

Counts expected races from the declared folder range; no discovery, results,
network, repair, notification or betting. Identity and arithmetic are separate.
"""
from collections import Counter
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import sys
from zoneinfo import ZoneInfo

SHARED = Path(__file__).resolve().parents[1] / 'skills/shared_racing/scripts'
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))
from fixed_q_evidence import AU_EXOTIC_START_HM, QUOTE_WINDOW_SECONDS, _time, bound_row, validate
from fixed_q_diagnostic import quote_math
from devig import UnderroundError

SYD = ZoneInfo('Australia/Sydney')
FOLDER = re.compile(r'^(\d{4}-\d{2}-\d{2}) (.+) Race (\d+)-(\d+)$', re.I)
MAX_BYTES = 16 * 1024 * 1024


def _window_states(folder, venue, races, now):
    """Sportsbet start times estimate eligibility, never certify a Betfair start.

    This is separate from quote evidence. Keep all unsealed/missing counts
    even outside the acquisition window or when the timetable is broken.
    """
    from sportsbet_race_times import RACE_START_TIMES_FILE
    bf_dir = SHARED.parents[1] / 'au_racing' / 'au_betfair'
    if str(bf_dir) not in sys.path:
        sys.path.insert(0, str(bf_dir))
    from au_betfair_logger import AHEAD_MIN
    state, times = _board(folder / RACE_START_TIMES_FILE)
    if state != 'ok':
        return None
    starts, abandoned = times.get('races'), times.get('abandoned')
    if (times.get('source') != 'sportsbet-allracing' or times.get('venue') != venue
            or not isinstance(starts, dict) or not isinstance(abandoned, list)
            or any(type(n) is not int or n not in races for n in abandoned)
            or len(set(abandoned)) != len(abandoned)
            or set(starts) != {str(n) for n in races if n not in abandoned}):
        return None
    try:
        fetched = _time(times['fetched_at'])
        if fetched > now:
            return None
        result = {n: 'abandoned' for n in abandoned}
        for key, epoch in starts.items():
            if type(epoch) is not int:
                return None
            start = datetime.fromtimestamp(epoch, SYD)
            if start.date() != now.astimezone(SYD).date():
                return None
            remaining = epoch - now.timestamp()
            result[int(key)] = ('started' if remaining <= 0 else
                                'ahead_of_catalogue' if remaining > AHEAD_MIN * 60 else
                                'within_catalogue_window')
        return result, int((now - fetched).total_seconds()), starts
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _unique_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError('duplicate key')
        result[key] = value
    return result


def _board(path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    except FileNotFoundError:
        return 'board_missing', None
    except OSError:
        return 'board_unreadable', None
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_size > MAX_BYTES:
            return 'board_unreadable', None
        with os.fdopen(fd, 'rb', closefd=False) as handle:
            raw = handle.read(MAX_BYTES + 1)
        after, current = os.fstat(fd), os.lstat(path)
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or (current.st_dev, current.st_ino) != (after.st_dev, after.st_ino)):
            return 'board_changing', None
        if len(raw) > MAX_BYTES:
            return 'board_unreadable', None
        try:
            doc = json.loads(raw, object_pairs_hook=_unique_keys)
        except (ValueError, UnicodeDecodeError, RecursionError):
            return 'board_invalid', None
        return ('ok', doc) if isinstance(doc, dict) else ('board_invalid', None)
    except OSError:
        return 'board_unreadable', None
    finally:
        os.close(fd)


def _valid_seal(race, *, day, now):
    if not isinstance(race, dict) or not race.get('sealed_at'):
        return False
    try:
        sealed = _time(race['sealed_at'])
        off = _time(race['race_start'])
        local_seal = sealed.astimezone(SYD)
        if (race.get('status') != 'ok' or sealed > now or sealed >= off
                or local_seal.date().isoformat() != day or off.astimezone(SYD).date().isoformat() != day
                or (local_seal.hour, local_seal.minute) < AU_EXOTIC_START_HM):
            return False
    except (ValueError, TypeError, KeyError, OverflowError):
        return False
    return True


def _race(race, *, day, venue, number, now, before_cutoff):
    if race is None:
        return 'before_cutoff' if before_cutoff else 'race_missing', None
    if not isinstance(race, dict):
        return 'race_invalid', None
    if not race.get('sealed_at'):
        return 'before_cutoff' if before_cutoff else 'unsealed', None
    if not _valid_seal(race, day=day, now=now):
        return 'invalid_seal', None
    q = race.get('Q')
    if q is not None and (not isinstance(q, list) or any(not isinstance(r, dict) for r in q)):
        return 'race_invalid', None
    q = q or []
    evidence = race.get('fixed_q_evidence')
    if not evidence:
        return ('legacy_price_unverified' if any(row.get('price') is not None for row in q)
                else 'quote_unavailable_unknown'), None
    if not isinstance(evidence, dict):
        return 'evidence_invalid', None
    if evidence.get('version') != 2:
        return 'legacy_evidence_unverified', None
    try:
        row = bound_row(race, evidence['combo'], evidence['quote_id'])
        inputs = validate(evidence, race, row, day=day, venue=venue, race_number=number)
        at, start = _time(evidence['price_captured_at']), _time(race['race_start'])
        age = (now - at).total_seconds()
        if age < 0:
            return 'clock_invalid', None
        # Reuse the dashboard's presentational 60s freshness rule, not a new SLO.
        if age > QUOTE_WINDOW_SECONDS or now >= start:
            return 'verified_stale', None
        try:
            quote_math(inputs['odds'], inputs['price'], inputs['pair'])
        except UnderroundError:
            return 'verified_fresh', 'underround'
        except (ValueError, ArithmeticError, RuntimeError):
            return 'verified_fresh', 'math_unavailable'
        return 'verified_fresh', 'math_usable'
    except (KeyError, TypeError, ValueError, OverflowError, AttributeError):
        return 'evidence_invalid', None


def audit(meeting_folders, *, day, now):
    """Return only counts. No rows, names, odds, paths, or exception messages."""
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError('invalid Sydney day')
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise ValueError('aware now required')
    local = now.astimezone(SYD)
    if local.date().isoformat() != day:
        raise ValueError('now must be on requested Sydney day')
    if not isinstance(meeting_folders, (list, tuple)) or not meeting_folders:
        raise ValueError('explicit meeting folders required')
    folders = []
    for value in meeting_folders:
        path = Path(value)
        match = FOLDER.fullmatch(path.name)
        if not match or match.group(1) != day:
            raise ValueError('invalid meeting folder')
        first, last = int(match.group(3)), int(match.group(4))
        if first < 1 or last < first or last > 99:
            raise ValueError('invalid declared race range')
        folders.append((path, match.group(2), range(first, last + 1)))
    if len({str(p.resolve()) for p, _, _ in folders}) != len(folders) or len({p.name for p, _, _ in folders}) != len(folders):
        raise ValueError('duplicate or ambiguous meeting')
    states, maths, inventory, outstanding = Counter(), Counter(), Counter(), Counter()
    no_quote, sealed_timetable = Counter(), Counter()
    cutoff = (local.hour, local.minute) < AU_EXOTIC_START_HM
    source_ages = []
    for folder, venue, races in folders:
        # A failed timing diagnostic must not suppress independent board errors.
        try:
            estimate = _window_states(folder, venue, races, now)
        except Exception:  # timing is supplemental, retain board alarms if it fails
            estimate = None
        if estimate is None:
            window = {n: 'unknown_timetable' for n in races}
            starts = None
        else:
            window, age, starts = estimate
            # Writer retains the old stamp on an unchanged timetable.
            source_ages.append(age)
        inventory.update(window.values())
        state, doc = _board(folder / 'AU_Exotic_Shadow.json')
        if state == 'ok':
            if not isinstance(doc.get('races'), dict):
                state = 'board_invalid'
            else:
                try:
                    generated = _time(doc['generated_at'])
                    if generated > now:
                        state = 'board_clock_invalid'
                    elif generated.astimezone(SYD).date().isoformat() != day:
                        state = 'board_stale'
                except (KeyError, TypeError, ValueError, OverflowError):
                    state = 'board_clock_unknown'
        if state != 'ok':
            states[state] += len(races)
            outstanding.update(window.values())
            continue
        for number in races:
            row = doc['races'].get(str(number))
            category, math = _race(row, day=day, venue=venue,
                                   number=number, now=now, before_cutoff=cutoff)
            states[category] += 1
            relation = None
            if _valid_seal(row, day=day, now=now):
                if starts is None:
                    relation = 'unknown'
                elif window[number] == 'abandoned':
                    relation = 'abandoned'
                else:
                    relation = ('same' if _time(row['race_start']).timestamp() == starts[str(number)]
                                else 'changed')
                sealed_timetable[relation] += 1
            if category in {'before_cutoff', 'race_missing', 'unsealed', 'race_invalid', 'invalid_seal'}:
                outstanding[window[number]] += 1
            if (category == 'unsealed' and row.get('status') == 'unavailable'
                    and row.get('reason') == 'no_eligible_early_quote'):
                no_quote[window[number]] += 1
            if math and relation not in {'changed', 'abandoned'}:
                maths[math] += 1
    return {'day': day, 'before_cutoff': cutoff, 'meetings_expected': len(folders), 'races_expected': sum(len(rs) for _, _, rs in folders),
            'race_states': dict(sorted(states.items())), 'fresh_verified_math': dict(sorted(maths.items())),
            'sealed_timetable_relation': dict(sorted(sealed_timetable.items())),
            'oldest_timetable_stamp_age_seconds': max(source_ages, default=None),
            'catalogue_timing_estimate': dict(sorted(inventory.items())),
            'missing_or_unsealed_by_window': dict(sorted(outstanding.items())),
            'no_eligible_quote_by_window': dict(sorted(no_quote.items())),
            'diagnostic_only': True}


def failure_context(meetings, *, day, now):
    """Describe a failed worker's current on-disk coverage; never change its status."""
    result = audit(meetings, day=day, now=now)
    waiting = result['no_eligible_quote_by_window']
    outstanding = result['missing_or_unsealed_by_window']
    return {'expected': result['races_expected'], 'unconfirmed': sum(outstanding.values()),
            'no_quote_ahead': waiting.get('ahead_of_catalogue', 0),
            'no_quote_in_window': waiting.get('within_catalogue_window', 0),
            'missing_after_start': outstanding.get('started', 0),
            'unknown_time': outstanding.get('unknown_timetable', 0)}


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--meeting', action='append', required=True)
    parser.add_argument('--day', required=True, help='Sydney YYYY-MM-DD')
    parser.add_argument('--now', required=True, help='aware ISO timestamp')
    args = parser.parse_args(argv)
    try:
        print(json.dumps(audit(args.meeting, day=args.day, now=_time(args.now)), sort_keys=True))
    except (TypeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
