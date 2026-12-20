import copy
import json

import pytest
import linked_availability as subject
import lineup_link
import price_abstention as policy
from test_lineup_link import sample


def fixture():
    lineup = sample()
    lineup['max_pool_age_seconds'] = 180
    for race, (win, place) in {'1': (2.5, 1.5), '2': (4.1, 1.5), '3': (2.5, 1.9)}.items():
        book = lineup['quote']['races'][race]['runners']
        book['1'] = {'win': win, 'place': place}
        book['2'] = {'win': 7., 'place': 2.5}
    selected = {str(i): '1' for i in (1, 2, 3)}
    bounds = {'win_min': 2., 'win_max': 4., 'place_min': 1.1, 'place_max': 1.8}
    cutoff = '2026-12-20T10:01:30+08:00'
    selection = '2026-12-20T09:30:00+08:00'
    rosters, race_quotes = {}, {}
    for race, number in selected.items():
        names = {r['number']: r['name'] for r in lineup['model']['races'][race]}
        rosters[race] = {'selected': number, 'runners': names}
        pool = lineup['quote']['races'][race]
        projected = {k: pool[k] for k in ('pre_race', 'win_status', 'place_status', 'scratched',
                                           'win_updated_at', 'place_updated_at')}
        projected['runners'] = {n: {'name': names[n], **v} for n,v in pool['runners'].items()}
        race_quotes[race] = projected
    quote = {'captured_at': lineup['quote']['captured_at'], 'races': race_quotes}
    starts = {r: lineup['schedule'][r] for r in selected}
    first = min(lineup['schedule'].values(), key=policy.stage.timestamp)
    evidence = {'scoring_verified': True, 'selection_verified': True, 'schedule_verified': True,
                'history_verified': True, 'unique_common_quote': True, 'date': lineup['day'],
                'venue': lineup['venue'], 'roster_sha256': policy.roster_digest(rosters),
                'quote_sha256': policy.stage.quote_digest(quote), 'starts_sha256': policy.roster_digest(starts),
                'scoring_at': lineup['model']['sealed_at'], 'selection_at': selection,
                'meeting_first_start': first, 'policy_registered_at': '2026-12-20T07:30:00+08:00',
                'policy_verified': True, 'max_age_seconds': 180}
    evidence['policy_sha256'] = policy.policy_digest(day=lineup['day'], venue=lineup['venue'],
        bounds=bounds, cutoff=cutoff, registered_at=evidence['policy_registered_at'], max_age_seconds=180)
    hashes = {key: policy.roster_digest(lineup[key]) for key in subject.SOURCE_KEYS}
    return dict(lineup=lineup, selected=selected, selection_at=selection, cutoff=cutoff,
                bounds=bounds, evidence=evidence, source_hashes=hashes, source_hashes_verified=True)


def test_anonymous_independent_win_place_and_combined_counts():
    c = fixture()
    out = subject.check(**c)
    assert out['denominator_days'] == 1 and out['selected_count'] == 3
    assert out['markets']['win'] == {'qualifying_count': 2, 'all_three_or_abstain': False, 'qualifiers_only_count': 2}
    assert out['markets']['place']['qualifying_count'] == 2
    assert out['markets']['both']['qualifying_count'] == 1
    assert not out['markets']['both']['all_three_or_abstain']
    assert 'Alpha' not in json.dumps(out) and '2.5' not in json.dumps(out)


def bind_sources(c):
    c['source_hashes'] = {key: policy.roster_digest(c['lineup'][key]) for key in subject.SOURCE_KEYS}


@pytest.mark.parametrize('mode', ['lineup_change', 'horse_id_changed', 'duplicate', 'closed',
                                'stale_pool', 'missing_market', 'scratch', 'no_source', 'no_selection',
                                'no_policy', 'changed_quote', 'wrong_hash', 'old_policy'])
def test_any_uncertainty_or_source_tampering_blocks(mode):
    c = fixture()
    if mode == 'lineup_change':
        c['lineup']['after']['races']['1']['runners'][0]['name'] = 'Other'
    elif mode == 'horse_id_changed':
        r = c['lineup']['after']['races']['1']['runners'][0]
        r['horse_code'], r['hkjc_horse_id'] = 'Z999', 'HK_2023_Z999'
    elif mode == 'duplicate':
        c['lineup']['before']['races']['1']['runners'][1]['number'] = '1'
    elif mode == 'closed':
        c['lineup']['quote']['races']['3']['place_status'] = 'STOP_SELL'
    elif mode == 'stale_pool':
        c['lineup']['quote']['races']['2']['win_updated_at'] = '2026-12-20T09:00:00+08:00'
    elif mode == 'missing_market':
        del c['lineup']['quote']['races']['2']['runners']['1']['place']
    elif mode == 'scratch':
        c['lineup']['quote']['races']['1']['scratched'] = None
    elif mode == 'no_source':
        c['source_hashes_verified'] = False
    elif mode == 'no_selection':
        c['evidence']['selection_verified'] = False
    elif mode == 'no_policy':
        c['evidence']['policy_verified'] = False
    elif mode == 'changed_quote':
        c['lineup']['quote']['races']['1']['runners']['1']['win'] = 3.
    elif mode == 'wrong_hash':
        c['source_hashes']['quote'] = '0' * 64
    elif mode == 'old_policy':
        c['bounds']['win_max'] = 5.
    if mode not in ('wrong_hash',):
        bind_sources(c)
    with pytest.raises((ValueError, KeyError)):
        subject.check(**c)


def test_full_day_failure_blocks_even_unselected_race():
    c = fixture()
    # Restrict the three picks, but corrupt an independently checked fourth race.
    # The pre-existing full-day helper must reject any such discrepancy.
    fourth = copy.deepcopy(c['lineup']['model']['races']['3'])
    for j, runner in enumerate(fourth):
        runner['name'] = f'Unique {j}'
        runner['horse_code'] = f'Z00{j+1}'
        runner['hkjc_horse_id'] = 'HK_2023_' + runner['horse_code']
    c['lineup']['schedule']['4'] = '2026-12-20T17:00:00+08:00'
    c['lineup']['model']['races']['4'] = fourth
    for key in ('before', 'after'):
        c['lineup'][key]['races']['4'] = {'captured_at': c['lineup'][key]['races']['3']['captured_at'],
                                          'runners': copy.deepcopy(fourth)}
    c['lineup']['quote']['races']['4'] = copy.deepcopy(c['lineup']['quote']['races']['3'])
    c['lineup']['quote']['races']['4']['place_status'] = 'CLOSED'
    bind_sources(c)
    with pytest.raises(ValueError, match='pool_not_selling'):
        subject.check(**c)


def test_unknown_lineup_attestation_and_selected_identity_block():
    c = fixture()
    c['lineup']['provenance']['quote_source_checked'] = False
    with pytest.raises(ValueError, match='unverified_provenance'):
        subject.check(**c)
    c = fixture()
    c['selected']['1'] = '2'
    with pytest.raises(ValueError, match='source_digest_mismatch'):
        subject.check(**c)


def test_fixed_bounds_are_inclusive():
    c = fixture()
    c['bounds'].update(win_min=2.5, win_max=4.1, place_min=1.5, place_max=1.9)
    c['evidence']['policy_sha256'] = policy.policy_digest(
        day=c['lineup']['day'], venue=c['lineup']['venue'], bounds=c['bounds'], cutoff=c['cutoff'],
        registered_at=c['evidence']['policy_registered_at'], max_age_seconds=180)
    out = subject.check(**c)
    for market in ('win', 'place', 'both'):
        assert out['markets'][market] == {'qualifying_count': 3, 'all_three_or_abstain': True,
                                          'qualifiers_only_count': 3}
