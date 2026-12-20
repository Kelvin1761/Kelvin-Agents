"""Read-only race-level RA rating diagnosis; never changes the existing alert."""
import math
import re

from ra_fields import horse_key as _normalise


def _number(value):
    if isinstance(value, bool):
        return None
    text = str(value).strip()
    return int(text) if re.fullmatch(r'[1-9]\d*', text) else None


def _ratings(runners):
    if not isinstance(runners, list) or not runners:
        raise ValueError('missing runners')
    identities, names, values = {}, set(), []
    for runner in runners:
        if not isinstance(runner, dict) or 'hcp_rating' not in runner:
            raise ValueError('missing parsed rating')
        # RA appends "e" to reserves even when they ultimately start.
        number = _number(re.sub(r'(?<=\d)[Ee]$', '', str(runner.get('no', ''))))
        name = runner.get('horse')
        if not number or not isinstance(name, str) or not _normalise(name):
            raise ValueError('invalid identity')
        name = _normalise(name)
        if number in identities or name in names:
            raise ValueError('duplicate identity')
        identities[number] = name
        names.add(name)
        rating = runner['hcp_rating']
        if rating is not None and (type(rating) not in (int, float) or not math.isfinite(rating) or rating < 0):
            raise ValueError('invalid rating')
        values.append(rating)
    return identities, values


def _card(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError('missing racecard')
    identities, names, conflicts = {}, set(), False
    current = False
    active = 0
    for line in text.splitlines():
        scratched = line.endswith(' - status:Scratched')
        if scratched:
            line = line.removesuffix(' - status:Scratched')
        match = re.match(r'^\s*(\d+)\.\s*([^\n(|]+?)(?:\s*\([^\n]*|\s*)$', line)
        if match:
            number, name = _number(match[1]), _normalise(match[2])
            if not number or not name or number in identities or name in names:
                raise ValueError('duplicate or invalid card identity')
            identities[number] = name
            names.add(name)
            conflicts |= current
            current = not scratched
        elif '| Rating:' in line:
            if not current or line.count('| Rating:') != 1:
                conflicts = True
                continue
            active += 1
            rating = line.rsplit('Rating:', 1)[1].strip()
            if rating not in ('', '-', 'None'):
                conflicts = True
            current = False
        elif current or scratched or re.match(r'^\s*\d+\.', line):
            conflicts = True
    if not identities:
        raise ValueError('empty racecard')
    return identities, conflicts or current or active == 0, active


def diagnose(acceptances, racecards, allowed_races):
    """Inspect only the supplied single-meeting parsed RA races and card texts.

    Return per-allowed-race status, no scores, writes, I/O, or alert suppression.
    Caller must establish that inputs belong to the same official meeting.
    A missing column, truncated row or non-numeric token is not a verified blank.
    Count scratches for identity matching but not for the active runner denominator.
    """
    if not isinstance(acceptances, dict) or not isinstance(racecards, dict):
        raise ValueError('acceptances and racecards must be mappings')
    if not isinstance(allowed_races, (set, frozenset, list, tuple)) or any(type(n) is not int or n < 1 for n in allowed_races):
        raise ValueError('invalid allowed races')
    output = {}
    for number in sorted(set(allowed_races)):
        result = {'status': 'unverified', 'reason': 'insufficient_data'}
        output[number] = result
        race = acceptances.get(number)
        if not isinstance(race, dict) or number not in racecards:
            continue
        try:
            official, ratings = _ratings(race.get('runners'))
            card, conflict, active = _card(racecards[number])
        except (ValueError, TypeError, OverflowError):
            result['reason'] = 'invalid_or_ambiguous_input'
            continue
        if official != card or conflict:
            result.update(status='mismatch', reason='card_identity_or_rating_conflict')
            continue
        result['runners'] = len(official)
        present = sum(v is not None for v in ratings)
        result['official_ratings'] = present
        if present:
            result.update(status='ratings_present', reason='partial' if present < len(ratings) else 'complete')
            continue
        set_weights = race.get('is_maiden_set_weights') is True
        handicap = race.get('is_maiden_handicap') is True
        if set_weights == handicap:
            result['reason'] = 'maiden_conditions_unverified'
            continue
        if not all(h.get('hcp_rating_blank') is True for h in race['runners']):
            result['reason'] = 'official_blank_unverified'
            continue
        sibling = False
        for other_no, other in acceptances.items():
            if type(other_no) is not int or other_no < 1 or other_no == number or not isinstance(other, dict):
                continue
            try:
                _, values = _ratings(other.get('runners'))
                if any(v is not None and r.get("hcp_rating_column_valid", True) is True
                       for v, r in zip(values, other['runners'])):
                    sibling = True
                    break
            except (ValueError, TypeError, OverflowError):
                continue
        if not sibling:
            result['reason'] = 'same_meeting_rated_sibling_missing'
            continue
        result.update(status='official_no_rating_observed', reason='matched_maiden_set_weights' if set_weights else 'matched_maiden_handicap',
                      active=active, source_blank_verified=True)
    return output
