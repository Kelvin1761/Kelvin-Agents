"""Anonymous, offline diagnostic of the exact historical starts used by Lpos.

The caller authenticates the sealed formguide, scorer time, target roster and
event ID. This function checks ordering and internal consistency, not source
authenticity or an independent clock. It never changes a score or an input.
"""
from collections import Counter
from datetime import date, datetime
import math
from pathlib import Path
import re
import statistics
import sys

SCRIPTS = Path(__file__).resolve().parents[4] / '.agents/skills/au_racing/au_wong_choi_auto/scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from au_lpos_common import (LAST_N, _HDR, _norm, formguide_runs, lpos_avg4,
                            run_lpos, valid_prerace_snapshot, venue_key)
from au_sectional_split_quality import examine
from ft_rerun_b2 import FROM, THROUGH, form_records

TAIL = ('400m', '200m', 'Fnsh')


def diagnose(*, day, page, formguide, scored_at, cutoff, event_id,
             horse_number, horse_name, sealed_lpos):
    """Compare existing Lpos with the exact same contributing starts.

    ``scored_at`` and ``cutoff`` are aware datetimes; cutoff is the target
    start. ``formguide`` is the caller-verified sealed text. Page provenance,
    roster and event identity require independent caller verification. The
    returned aggregate has no horse identity, historical dates or rows.
    """
    if (not isinstance(day, str) or date.fromisoformat(day).isoformat() != day
            or not FROM <= day <= THROUGH):
        raise ValueError('outside fixed development period')
    if (not isinstance(scored_at, datetime) or scored_at.utcoffset() is None
            or not isinstance(cutoff, datetime) or cutoff.utcoffset() is None
            or scored_at >= cutoff or type(event_id) is not int or event_id <= 0
            or type(horse_number) is not int or horse_number <= 0
            or not isinstance(horse_name, str) or not _norm(horse_name)
            or not isinstance(formguide, str)):
        raise ValueError('invalid target evidence')
    if not valid_prerace_snapshot(page, event_id=event_id, race_day=day,
                                   scored_at=scored_at, jump_at=cutoff):
        raise ValueError('unverified page timing or event')
    if sealed_lpos is not None and (type(sealed_lpos) not in (int, float)
                                    or not math.isfinite(sealed_lpos)):
        raise ValueError('invalid sealed lpos')
    names, numbers = Counter(), Counter()
    for row in page['runners']:
        if (not isinstance(row, dict) or type(row.get('number')) is not int
                or row['number'] <= 0 or not isinstance(row.get('name'), str)
                or not _norm(row['name'])):
            raise ValueError('invalid page roster')
        names[_norm(row['name'])] += 1
        numbers[row['number']] += 1
    name = _norm(horse_name)
    if names[name] != 1 or numbers[horse_number] != 1:
        raise ValueError('ambiguous runner')
    selected = [row for row in page['runners']
                if row['number'] == horse_number and _norm(row['name']) == name]
    if len(selected) != 1 or not isinstance(selected[0].get('runs'), list):
        raise ValueError('runner identity or history mismatch')
    runs = selected[0]['runs']
    counts = Counter(history_rows=len(runs))
    for run in runs:
        if not isinstance(run, dict):
            raise ValueError('invalid history row')
        try:
            raw_day = run['date']
            valid_day = date.fromisoformat(raw_day).isoformat() == raw_day
        except (TypeError, ValueError, KeyError):
            raise ValueError('invalid historical date') from None
        if not valid_day:
            raise ValueError('invalid historical date')
        counts['nonprior_rows'] += raw_day >= day
    prior = [run for run in runs if run['date'] < day]
    duplicate_days = Counter(run['date'] for run in prior)
    counts['duplicate_prior_rows'] = sum(n for n in duplicate_days.values() if n > 1)
    legacy = formguide_runs(formguide).get(name, {})
    strict = form_records(formguide).get((name, horse_number), {})
    heads = list(_HDR.finditer(formguide))
    blocks = [(i, h) for i, h in enumerate(heads) if _norm(h[2]) == name]
    if len(blocks) != 1 or int(blocks[0][1][1]) != horse_number:
        raise ValueError('ambiguous formguide runner')
    i, head = blocks[0]
    body = formguide[head.end():heads[i + 1].start() if i + 1 < len(heads) else len(formguide)]
    guide_days = Counter()
    for line in body.splitlines():
        match = re.search(r'\bR\d+\s+(\d{4}-\d{2}-\d{2})\s+\d{3,4}m\s+cond:', line)
        if match and '(TRIAL)' not in line:
            guide_days[match[1]] += 1
    try:
        reference = lpos_avg4(runs, legacy, day)
        sampled = []
        for run in sorted(prior, key=lambda r: r['date'], reverse=True):
            value = run_lpos(run, legacy.get(run['date']))
            if value is not None:
                sampled.append((run, value))
            else:
                counts['reference_missing_inputs'] += 1
            if len(sampled) == LAST_N:
                break
    except (TypeError, KeyError, ValueError, ZeroDivisionError, OverflowError, AttributeError) as exc:
        raise ValueError('reference replay unavailable') from exc
    if reference is not None and not math.isfinite(reference):
        raise ValueError('nonfinite reference')
    if sealed_lpos is None:
        replay_status = 'match' if reference is None else 'mismatch'
    else:
        replay_status = ('match' if reference is not None and
                         math.isclose(reference, sealed_lpos, rel_tol=0, abs_tol=1e-8)
                         else 'mismatch')
    counts['contributing_starts'] = len(sampled)
    counts['prior_not_contributing'] = len(prior) - len(sampled)
    accepted = []
    for run, value in sampled:
        if not math.isfinite(value):
            counts['nonfinite_contributor'] += 1
            continue
        if duplicate_days[run['date']] != 1:
            counts['duplicate_contributor'] += 1
            continue
        if guide_days[run['date']] != 1:
            counts['historical_identity_unverified'] += 1
            continue
        matches = strict.get(run['date'], [])
        if len(matches) != 1:
            counts['historical_identity_unverified'] += 1
            continue
        track, number, distance, pos, starters, _, _, _ = matches[0]
        if (not track or type(run.get('distance')) is not int or run['distance'] != distance
                or type(run.get('starters')) is not int or run['starters'] != starters
                or str(run.get('pos')) != str(pos) or not isinstance(run.get('track'), str)
                or venue_key(run['track']) != track):
            counts['historical_identity_mismatch'] += 1
            continue
        guide = legacy.get(run['date']) or {}
        if (type(guide.get('pos800')) is not int or not 1 <= guide['pos800'] <= starters
                or guide.get('starters') != starters or type(guide.get('race_l600')) not in (float, int)
                or not math.isfinite(guide['race_l600']) or guide['race_l600'] <= 0):
            counts['invalid_formguide_inputs'] += 1
            continue
        if not isinstance(run.get('split'), dict) or not isinstance(run.get('kmh'), dict):
            counts['invalid_sectionals'] += 1
            continue
        quality = examine(run)
        for label in TAIL:
            for reason in ('blank_', 'outside_or_partial_', 'nonpositive_or_invalid_',
                           'invalid_speed_', 'time_speed_mismatch_'):
                counts[reason + label] += quality[reason + label]
        if quality['invalid_distance'] or not all(quality['valid_' + label] for label in TAIL):
            counts['invalid_sectionals'] += 1
            continue
        accepted.append(value)
    counts['quality_accepted'] = len(accepted)
    complete = len(accepted) == len(sampled) and bool(sampled)
    quality_mean = statistics.mean(accepted) if complete else None
    return {'counts': dict(sorted(counts.items())), 'reference_lpos': reference,
            'sealed_replay': replay_status, 'same_sample_quality_lpos': quality_mean,
            'same_sample_complete': complete, 'eligible_for_promotion': False,
            'limitations': ['caller_verifies_formguide_roster_event_and_source_clock',
                            'historical_identity_is_formguide_match_not_independent_official_record',
                            'quality_checks_cover_only_lpos_last_600',
                            'no_reselection_no_scoring_no_outcomes']}
