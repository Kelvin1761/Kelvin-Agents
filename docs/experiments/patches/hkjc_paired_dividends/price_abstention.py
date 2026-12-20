"""Pure, descriptive, preselected three-race price abstention comparison.

The external verifier must attest the scoring files, race times and unique
quote were independently verified; this function cannot establish provenance
from a caller's assertion. It validates the complete in-memory payload and
rebinds both quote and model rosters to the verifier's supplied digests.
There is no threshold recommendation, settlement, selection or I/O.
"""
import hashlib
import json
import math
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_daily_auto'))
import hkjc_benter_stage2 as stage


def roster_digest(rosters):
    """Digest the exact scored roster and precommitted selected runner input."""
    raw = json.dumps(rosters, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def _fields(obj, keys):
    if not isinstance(obj, dict) or set(obj) != set(keys):
        raise ValueError('invalid_or_outcome_bearing_input')


def _number(value):
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]*', value):
        raise ValueError('invalid_runner_number')
    return value


def _name(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('missing_runner_name')
    name = stage.normalize_horse_name(value)
    if not name:
        raise ValueError('missing_runner_name')
    return name


def policy_digest(*, day, venue, bounds, cutoff, registered_at, max_age_seconds):
    """Commit the full comparison *before* price observation; no cash settlement."""
    return roster_digest(dict(version='three-qualifier-coverage-v2', day=day, venue=venue,
                              bounds=bounds, cutoff=cutoff, registered_at=registered_at,
                              max_age_seconds=max_age_seconds, eligibility='both_inclusive',
                              replacement='none', allocation='coverage_only_no_stake',
                              policies=['all_three_or_abstain', 'qualifiers_only']))


def _check_policy(day, venue, bounds, cutoff, evidence, selection_time, quote_time, observed):
    age = evidence['max_age_seconds']
    if type(age) not in (float, int) or not 0 < age <= 86400 or not math.isfinite(age):
        raise ValueError('invalid_pool_age_limit')
    registered = stage.timestamp(evidence['policy_registered_at'])
    if registered > selection_time or registered >= quote_time:
        raise ValueError('late_policy_registration')
    if (evidence['policy_verified'] is not True
            or evidence['policy_sha256'] != policy_digest(
                day=day, venue=venue, bounds=bounds, cutoff=cutoff,
                registered_at=evidence['policy_registered_at'], max_age_seconds=age)):
        raise ValueError('unverified_or_changed_policy')
    if (observed - quote_time).total_seconds() > age:
        raise ValueError('stale_common_quote')


def compare(*, day, venue, rosters, quote, starts, scoring_at, selection_at, meeting_first_start, as_of, cutoff, bounds, evidence):
    """Return both precommitted policies, or raise if any verification is unknown.

    rosters: {'1': {'selected':'2', 'runners': {'1':'Name', ...}}, ...}
    quote: one HKJC snapshot {'captured_at': ISO, 'races': {race: pool, ...}}.
    Evidence includes an independently timestamped policy digest, fixed
    before selection and quotation. Applies only to coverage, no payout or stake.
    starts: exactly those three races; bounds: explicit inclusive ranges for
    both WIN and PLA. Evidence is an attestation from the *external* verifier,
    not independently validated by this pure function.
    """
    _fields(evidence, ('scoring_verified', 'selection_verified', 'schedule_verified', 'history_verified', 'unique_common_quote',
                       'date', 'venue', 'roster_sha256', 'quote_sha256', 'scoring_at',
                       'selection_at', 'meeting_first_start', 'starts_sha256',
                       'policy_registered_at', 'policy_verified', 'policy_sha256', 'max_age_seconds'))
    if any(evidence[x] is not True for x in ('scoring_verified', 'selection_verified', 'schedule_verified', 'history_verified', 'unique_common_quote')):
        raise ValueError('provenance_not_verified')
    if not isinstance(day, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', day):
        raise ValueError('invalid_day')
    date.fromisoformat(day)
    if not isinstance(venue, str) or not venue.strip() or evidence['date'] != day or evidence['venue'] != venue:
        raise ValueError('meeting_mismatch')
    if not isinstance(rosters, dict) or len(rosters) != 3 or not isinstance(starts, dict) or set(starts) != set(rosters):
        raise ValueError('three_distinct_races_required')
    if any(not isinstance(n, str) or not re.fullmatch(r'[1-9][0-9]*', n) for n in rosters):
        raise ValueError('invalid_race_number')
    _fields(quote, ('captured_at', 'races'))
    if not isinstance(quote['races'], dict) or not set(rosters) <= set(quote['races']):
        raise ValueError('missing_quote_races')
    if (evidence['roster_sha256'] != roster_digest(rosters) or evidence['quote_sha256'] != stage.quote_digest(quote)
            or evidence['starts_sha256'] != roster_digest(starts) or evidence['scoring_at'] != scoring_at
            or evidence['selection_at'] != selection_at or evidence['meeting_first_start'] != meeting_first_start):
        raise ValueError('source_digest_mismatch')
    # Reject result-bearing fields anywhere in a full-meeting quote.
    for pool in quote['races'].values():
        _fields(pool, ('pre_race', 'win_status', 'place_status', 'scratched', 'runners',
                       'win_updated_at', 'place_updated_at'))
        if not isinstance(pool['runners'], dict):
            raise ValueError('invalid_quote_field')
        for runner in pool['runners'].values():
            _fields(runner, ('name', 'win', 'place'))
    qt, scored, selected_at, until, observed, first = map(stage.timestamp,
        (quote['captured_at'], scoring_at, selection_at, cutoff, as_of, meeting_first_start))
    if first > min(stage.timestamp(starts[k]) for k in rosters):
        raise ValueError('invalid_first_start')
    if any(x.astimezone(stage.HK).date().isoformat() != day for x in (qt, scored, selected_at, until, observed, first)):
        raise ValueError('date_mismatch')
    if not scored <= selected_at < qt <= until <= observed < first:
        raise ValueError('invalid_cutoff_order')
    for value in starts.values():
        if stage.timestamp(value).astimezone(stage.HK).date().isoformat() != day:
            raise ValueError('date_mismatch')
    _fields(bounds, ('win_min', 'win_max', 'place_min', 'place_max'))
    for market in ('win', 'place'):
        lo, hi = bounds[market + '_min'], bounds[market + '_max']
        if not stage.valid_price(lo) or not stage.valid_price(hi) or lo > hi:
            raise ValueError('invalid_explicit_bounds')
    _check_policy(day, venue, bounds, cutoff, evidence, selected_at, qt, observed)
    accepted = []
    for race, record in rosters.items():
        _fields(record, ('selected', 'runners'))
        scored_runners = record['runners']
        if not isinstance(scored_runners, dict) or len(scored_runners) < 2:
            raise ValueError('invalid_scoring_field')
        selected = _number(record['selected'])
        names = {_number(n): _name(v) for n,v in scored_runners.items()}
        if len(set(names.values())) != len(names) or selected not in names:
            raise ValueError('ambiguous_model_roster')
        pool = quote['races'][race]
        _fields(pool, ('pre_race', 'win_status', 'place_status', 'scratched', 'runners',
                       'win_updated_at', 'place_updated_at'))
        if pool['pre_race'] is not True or pool['win_status'] != 'START_SELL' or pool['place_status'] != 'START_SELL':
            raise ValueError('pool_not_selling')
        if pool['scratched'] != []:
            raise ValueError('scratches_present_or_unknown')
        for market in ('win', 'place'):
            updated = stage.timestamp(pool[market + '_updated_at'])
            if (updated.astimezone(stage.HK).date().isoformat() != day or updated > qt
                    or (observed - updated).total_seconds() > evidence['max_age_seconds']):
                raise ValueError('invalid_or_stale_pool_time')
        quoted = pool['runners']
        if not isinstance(quoted, dict) or set(quoted) != set(names):
            raise ValueError('runner_number_mismatch')
        qnames = []
        for number, data in quoted.items():
            _fields(data, ('name', 'win', 'place'))
            qname = _name(data['name']); qnames.append(qname)
            if qname != names[number]:
                raise ValueError('runner_name_mismatch')
            if not stage.valid_price(data['win']) or not stage.valid_price(data['place']):
                raise ValueError('missing_or_invalid_prices')
        if len(set(qnames)) != len(qnames):
            raise ValueError('ambiguous_quote_roster')
        target = quoted[selected]
        for market in ('win','place'):
            if any(other != selected and data[market] == target[market] for other, data in quoted.items()):
                raise ValueError('selected_price_tied')
        keep = all(bounds[market+'_min'] <= target[market] <= bounds[market+'_max'] for market in ('win','place'))
        if keep:
            accepted.append({'race': race, 'number': selected})
    return {'denominator_days': 1, 'selected_count': 3, 'qualifying_count': len(accepted),
            'all_three_or_abstain': {'active': len(accepted) == 3, 'runners': accepted if len(accepted) == 3 else []},
            'qualifiers_only': {'active': bool(accepted), 'runners': accepted},
            'limitations': ['caller_attests_source_provenance', 'no_independent_clock_witness',
                            'descriptive_only_not_bet_or_policy', 'no_result_or_reselection']}
