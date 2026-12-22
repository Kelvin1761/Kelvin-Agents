"""Pure diagnostics for the existing NBA featured tracking projection.

The projection's covered_dates proves only that a folder was found. It cannot
prove a zero-pick day or that all games were read. Optional proof is a set of
facts supplied by a caller which has independently verified the dated official
schedule, all corresponding published cards, and the final featured selection.
This module neither obtains nor authenticates that proof and performs no I/O.
"""
from datetime import date
import math
import re

_TAG = re.compile(r'^[A-Z]{2,4}_[A-Z]{2,4}$')
_STATES = {'pending', 'won', 'lost', 'void'}


def _day(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def _tags(value):
    if not isinstance(value, list) or any(not isinstance(x, str) or not _TAG.fullmatch(x) for x in value):
        return None
    result = set(value)
    return result if len(result) == len(value) else None


def diagnose(tracking, day, *, proof=None):
    """Return redacted status/counts; never treat missing evidence as zero.

    proof, when available, is an independently verified *same-day* mapping:
      {day, schedule_verified: True, publications_verified: True,
       expected_tags: [...], verified_tags: [...], selected_tags: [...]}.
    The caller must prove the complete schedule and earliest eligible published
    card for every game, including valid explicit empty featured selections,
    and apply the actual daily cap before supplying selected_tags. Do not derive
    this proof from tracking.covered_dates or from a missing file. With no proof,
    an observed pick is reported as partial; an empty projection stays unknown.
    """
    def result(status, reason, count=0, coverage='unverified'):
        return {'status': status, 'reason': reason, 'observed': count, 'coverage': coverage}

    if not _day(day) or not isinstance(tracking, dict):
        return result('unknown', 'invalid_input')
    scoped = tracking.get('target_date')
    if scoped is not None and (not _day(scoped) or scoped != day or tracking.get('cards_only') is not True):
        return result('conflict', 'tracking_date_mismatch')
    covered, rows, warnings = (tracking.get(k) for k in ('covered_dates', 'featured_records', 'warnings'))
    if (tracking.get('status') != 'valid' or not isinstance(covered, list)
            or not isinstance(rows, list) or not isinstance(warnings, list)
            or any(not isinstance(x, str) for x in warnings)):
        return result('unknown', 'tracking_unavailable')
    if any(not _day(x) for x in covered) or len(set(covered)) != len(covered):
        return result('conflict', 'invalid_covered_dates')
    if day not in covered:
        return result('unknown', 'day_not_covered')
    if any(w.split(':', 1)[0] in {'publication_unavailable', 'settlement_unavailable'}
           and (':' not in w or w.split(':')[1] == day) for w in warnings):
        return result('unknown', 'tracking_source_unavailable')

    seen = set()
    for row in rows:
        if not isinstance(row, dict) or not _day(row.get('day')):
            return result('unknown', 'invalid_record')
        if row['day'] != day:
            if scoped is not None:
                return result('conflict', 'tracking_date_mismatch')
            continue
        tag = row.get('game_tag')
        if (not isinstance(tag, str) or not _TAG.fullmatch(tag) or row.get('tracking_kind') not in ('featured', 'featured_backfill')
                or row.get('id') != f'nba:{day}:{tag}:featured' + ('-backfill' if row['tracking_kind'] == 'featured_backfill' else '') or row.get('state') not in _STATES
                or not isinstance(row.get('legs'), list) or len(row['legs']) != 1
                or not isinstance(row['legs'][0], dict)):
            return result('unknown', 'invalid_record')
        leg = row['legs'][0]
        line = leg.get('ou_line')
        if (not isinstance(leg.get('player'), str) or not leg['player'].strip()
                or leg.get('market') not in {'pts', 'reb', 'ast', 'fg3m'}
                or leg.get('side') not in {'over', 'under'}
                or type(line) not in (int, float) or not math.isfinite(line)):
            return result('unknown', 'invalid_record')
        if tag in seen:
            return result('conflict', 'duplicate_record')
        seen.add(tag)

    if proof is None:
        return result('observed' if seen else 'unknown', 'picks_seen' if seen else 'empty_unproven', len(seen))
    if not isinstance(proof, dict) or proof.get('day') != day:
        return result('conflict', 'proof_date_mismatch', len(seen))
    if proof.get('schedule_verified') is not True or proof.get('publications_verified') is not True:
        return result('unknown', 'proof_incomplete', len(seen))
    expected, verified, selected = (_tags(proof.get(k)) for k in ('expected_tags', 'verified_tags', 'selected_tags'))
    if expected is None or verified is None or selected is None:
        return result('unknown', 'invalid_proof', len(seen))
    if not verified <= expected or not selected <= expected or selected != seen:
        return result('conflict', 'proof_disagrees', len(seen))
    if verified != expected:
        return result('unknown', 'publication_coverage_incomplete', len(seen))
    if seen:
        return result('observed', 'picks_seen', len(seen), 'verified')
    return result('zero_verified', 'no_selections' if expected else 'no_games', 0, 'verified')
