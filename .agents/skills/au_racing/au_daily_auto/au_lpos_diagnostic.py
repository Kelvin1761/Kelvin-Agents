"""In-memory, non-scoring Lpos evidence diagnostics.

The caller must establish the provenance and integrity of all supplied inputs.
A recorded status is not proof that a particular page was ingested.
"""
from collections import Counter
from datetime import datetime
import math

from au_lpos_common import valid_prerace_snapshot, venue_key


def diagnose(page, logic, *, expected_event_id, race_day, venue, race_number,
             scored_at, jump_at, sealed_at):
    """Return anonymous code and counts for one caller-supplied race.

    Explicit aware times are required. They are observations, not independent
    clock receipts; no signal, historical performance or ranking is calculated.
    """
    counts = Counter(active=0, status_ok=0, no_history=0, identity_mismatch=0,
                     no_prerace_page=0, unknown_status=0, exact_runner_matches=0)
    def done(code):
        return {'code': code, 'counts': dict(counts)}
    if not isinstance(logic, dict) or not isinstance(logic.get('horses'), dict):
        return done('invalid_logic')
    rows = []
    for horse in logic['horses'].values():
        if not isinstance(horse, dict):
            return done('invalid_logic')
        if horse.get('scratched'):
            continue
        rows.append(horse)
        counts['active'] += 1
        auto = horse.get('python_auto')
        if not isinstance(auto, dict):
            counts['unknown_status'] += 1
            continue
        status = auto.get('lpos_status')
        if status == 'ok':
            value = auto.get('lpos_avg4')
            if type(value) in (int, float) and math.isfinite(value):
                counts['status_ok'] += 1
            else:
                counts['unknown_status'] += 1
        elif status in ('no_history', 'identity_mismatch', 'no_prerace_page'):
            counts[status] += 1
        else:
            counts['unknown_status'] += 1
    if not rows:
        return done('invalid_logic')
    try:
        for value in (scored_at, jump_at, sealed_at):
            if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
                return done('unknown_time')
        if scored_at > jump_at or sealed_at < scored_at or sealed_at >= jump_at:
            return done('invalid_time_order')
        if type(expected_event_id) is not int or expected_event_id < 1:
            return done('unknown_event_id')
        if type(race_number) is not int or race_number < 1 or not isinstance(race_day, str) or not venue_key(venue):
            return done('unknown_race_identity')
        identity = logic['race_analysis']
        context = identity.get('meeting_intelligence') or {}
        if (str(identity['race_number']) != str(race_number)
                or str(context.get('date') or identity.get('date') or '')[:10] != race_day
                or venue_key(context.get('venue') or identity.get('venue') or '') != venue_key(venue)):
            return done('logic_identity_mismatch')
        if page is None:
            return done('missing_page')
        if not isinstance(page, dict):
            return done('invalid_page')
        if (page.get('event_id') != expected_event_id or type(page.get('event_id')) is not int
                or page.get('day') != race_day or str(page.get('race')) != str(race_number)
                or venue_key(page.get('venue') or '') != venue_key(venue)):
            return done('page_identity_mismatch')
        if not valid_prerace_snapshot(page, event_id=expected_event_id, race_day=race_day,
                                      scored_at=scored_at, jump_at=jump_at):
            return done('page_time_or_shape_invalid')
        # Exact names are deliberately conservative: a non-exact match remains
        # unresolved rather than asserting that the production normalizer matched.
        runners = page['runners']
        if any(not isinstance(r, dict) for r in runners):
            return done('invalid_page')
        for horse in rows:
            name, number = horse.get('horse_name'), horse.get('horse_number')
            if not isinstance(name, str) or not name.strip() or number is None:
                continue
            candidates = [r for r in runners if r.get('name') == name and str(r.get('number')) == str(number)]
            if len(candidates) == 1 and sum(h.get('horse_name') == name for h in rows) == 1:
                counts['exact_runner_matches'] += 1
        if counts['unknown_status']:
            return done('status_unverified')
        if counts['exact_runner_matches'] != counts['active']:
            return done('runner_match_unverified')
        return done('observed_status_only')
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
        return done('invalid_evidence')
