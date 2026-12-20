"""Anonymous availability only; no source authentication, return or bet.

Caller-supplied attestations and content digests must be independently verified;
this module never manufactures a verified flag or signs a claim.
"""
import copy

import lineup_link
import price_abstention

SOURCE_KEYS = ('meeting_ref', 'schedule', 'model', 'before', 'quote', 'after')


def _hash_sources(lineup):
    return {k: price_abstention.roster_digest(lineup[k]) for k in SOURCE_KEYS}


def check(*, lineup, selected, selection_at, cutoff, bounds, evidence,
          source_hashes, source_hashes_verified):
    """Return only counts after full-day lineup and fixed policy verification.

    `lineup` is the complete keyword payload for lineup_link.diagnose; `selected`
    maps three preselected race strings to runner-number strings. `evidence`
    is the caller's independent price_abstention.compare evidence (including
    policy, selection and projected quote/roster digests). `source_hashes`
    binds the six complete original input objects; the caller must have
    independently authenticated those digests and pass an explicit attestation.
    All source bytes/timestamps and pre-registration remain caller obligations.
    """
    if source_hashes_verified is not True:
        raise ValueError('source_hashes_unverified')
    if (not isinstance(lineup, dict) or not isinstance(evidence, dict)
            or not isinstance(source_hashes, dict) or set(source_hashes) != set(SOURCE_KEYS)):
        raise ValueError('missing_source_bindings')
    # Work from an immutable-in-practice local snapshot and recheck the caller's
    # payload at the end so a concurrent change cannot silently mix versions.
    original_hashes = _hash_sources(lineup)
    if original_hashes != source_hashes:
        raise ValueError('source_digest_mismatch')
    locked = copy.deepcopy(lineup)
    selected, bounds, evidence = map(copy.deepcopy, (selected, bounds, evidence))
    availability = lineup_link.diagnose(**locked)
    if availability.get('status') != 'consistent_conditional_on_caller_sources':
        raise ValueError('lineup_not_verified')
    if evidence.get('max_age_seconds') != locked['max_pool_age_seconds']:
        raise ValueError('inconsistent_pool_age_policy')
    if not isinstance(selected, dict) or len(selected) != 3 or not set(selected) <= set(locked['schedule']):
        raise ValueError('three_distinct_races_required')
    rosters, races = {}, {}
    for race in selected:
        model = locked['model']['races'][race]
        names = {runner['number']: runner['name'] for runner in model}
        rosters[race] = {'selected': selected[race], 'runners': names}
        original = locked['quote']['races'][race]
        pool = {k: original[k] for k in ('pre_race', 'win_status', 'place_status',
                                         'scratched', 'win_updated_at', 'place_updated_at')}
        pool['runners'] = {n: {'name': names[n], 'win': values['win'], 'place': values['place']}
                           for n, values in original['runners'].items()}
        races[race] = pool
    quote = {'captured_at': locked['quote']['captured_at'], 'races': races}
    starts = {race: locked['schedule'][race] for race in selected}
    first = min(locked['schedule'].values(), key=price_abstention.stage.timestamp)
    compared = price_abstention.compare(
        day=locked['day'], venue=locked['venue'], rosters=rosters, quote=quote,
        starts=starts, scoring_at=locked['model']['sealed_at'], selection_at=selection_at,
        meeting_first_start=first, as_of=locked['as_of'], cutoff=cutoff,
        bounds=bounds, evidence=evidence)
    n = {}
    for market in ('win', 'place'):
        count = sum(bounds[market + '_min'] <= races[race]['runners'][number][market]
                    <= bounds[market + '_max'] for race, number in selected.items())
        n[market] = {'qualifying_count': count, 'all_three_or_abstain': count == 3,
                     'qualifiers_only_count': count}
    both = compared['qualifying_count']
    n['both'] = {'qualifying_count': both, 'all_three_or_abstain': both == 3,
                 'qualifiers_only_count': both}
    if _hash_sources(lineup) != original_hashes:
        raise ValueError('source_changed_during_check')
    return {'status': 'availability_conditional_on_caller_evidence',
            'denominator_days': compared['denominator_days'], 'selected_count': 3,
            'full_day_races': availability['race_count'],
            'full_day_runner_count': availability['runner_count'], 'markets': n,
            'limitations': ['caller_authenticates_source_digests_and_independent_attestations',
                            'no_independent_clock_witness', 'no_proof_of_no_intermittent_lineup_change',
                            'both_bounds_are_precommitted; separate market counts are descriptive',
                            'no_settlement_stake_profit_bet_or_promotion']}
