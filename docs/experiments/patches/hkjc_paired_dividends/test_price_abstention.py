import copy
import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import price_abstention as p


def case():
    rosters={str(i):{'selected':'1','runners':{'1':f'Alpha{i}', '2':f'Beta{i}'}} for i in (1,2,3)}
    races={str(i):{'pre_race':True,'win_status':'START_SELL','place_status':'START_SELL', 'scratched':[],
                    'runners':{'1':{'name':f'Alpha{i}','win':float(2+i),'place':1.2+i/10},
                               '2':{'name':f'Beta{i}','win':9.,'place':2.}}} for i in (1,2,3)}
    for pool in races.values():
        pool.update(win_updated_at='2026-12-20T09:59:40+08:00', place_updated_at='2026-12-20T09:59:15+08:00')
    quote={'captured_at':'2026-12-20T10:00:00+08:00','races':races}
    evidence={'scoring_verified':True,'selection_verified':True,'schedule_verified':True,'history_verified':True,'unique_common_quote':True,
              'date':'2026-12-20','venue':'ShaTin','roster_sha256':p.roster_digest(rosters),
              'quote_sha256':p.stage.quote_digest(quote)}
    starts={str(i):f'2026-12-20T{12+i}:00:00+08:00' for i in (1,2,3)}
    evidence.update(scoring_at='2026-12-20T09:30:00+08:00', selection_at='2026-12-20T09:40:00+08:00',
                    meeting_first_start='2026-12-20T12:00:00+08:00', starts_sha256=p.roster_digest(starts))
    evidence.update(policy_registered_at='2026-12-20T09:00:00+08:00',policy_verified=True,max_age_seconds=420)
    c = dict(day='2026-12-20',venue='ShaTin',rosters=rosters,quote=quote,
                starts=starts,
                scoring_at='2026-12-20T09:30:00+08:00',selection_at='2026-12-20T09:40:00+08:00',
                meeting_first_start='2026-12-20T12:00:00+08:00',cutoff='2026-12-20T10:05:00+08:00',
                as_of='2026-12-20T10:06:00+08:00',
                bounds={'win_min':2.,'win_max':4.,'place_min':1.1,'place_max':1.8},evidence=evidence)
    commit_fixture(c)
    return c


def commit_fixture(c):
    e = c['evidence']
    e['policy_sha256'] = p.policy_digest(day=c['day'], venue=c['venue'], bounds=c['bounds'],
                                         cutoff=c['cutoff'], registered_at=e['policy_registered_at'],
                                         max_age_seconds=e['max_age_seconds'])


def rebind(c):
    c['evidence']['quote_sha256']=p.stage.quote_digest(c['quote'])
    c['evidence']['roster_sha256']=p.roster_digest(c['rosters'])
    c['evidence']['starts_sha256']=p.roster_digest(c['starts'])
    for key in ('scoring_at','selection_at','meeting_first_start'): c['evidence'][key]=c[key]


def test_precommitted_policies_keep_day_denominator_and_no_replacement():
    c=case(); out=p.compare(**c)
    assert out['denominator_days']==1 and out['selected_count']==3 and out['qualifying_count']==2
    assert not out['all_three_or_abstain']['active'] and out['all_three_or_abstain']['runners']==[]
    assert out['qualifiers_only']['runners']==[{'race':'1','number':'1'},{'race':'2','number':'1'}]
    c['bounds']['win_max']=6
    with pytest.raises(ValueError, match='unverified_or_changed_policy'):
        p.compare(**c)
    commit_fixture(c)
    out=p.compare(**c)
    assert out['qualifying_count']==3 and out['all_three_or_abstain']['active']
    c['bounds']['win_min']=7
    c['bounds']['win_max']=8
    commit_fixture(c)
    out=p.compare(**c)
    assert out['denominator_days']==1 and not out['qualifiers_only']['active']


@pytest.mark.parametrize('change,reason', [
    ('provenance','provenance_not_verified'),('digest','source_digest_mismatch'),('names','runner_name_mismatch'),
    ('missing','missing_or_invalid_prices'),('equal','selected_price_tied'),('roster','runner_number_mismatch'),
    ('scratch','scratches_present_or_unknown'),('market','pool_not_selling'),('later','invalid_cutoff_order'),
    ('futuremodel','invalid_cutoff_order'),('wrongday','date_mismatch'),('badbounds','invalid_explicit_bounds'),
    ('result','invalid_or_outcome_bearing_input')])
def test_ambiguity_fails_closed(change,reason):
    c=case()
    if change=='provenance':c['evidence']['history_verified']=False
    elif change=='digest':c['evidence']['quote_sha256']='0'*64
    elif change=='names':c['quote']['races']['1']['runners']['1']['name']='Replaced'
    elif change=='missing':c['quote']['races']['1']['runners']['1']['place']=None
    elif change=='equal':c['quote']['races']['1']['runners']['2']['win']=3.
    elif change=='roster':del c['quote']['races']['1']['runners']['2']
    elif change=='scratch':c['quote']['races']['1']['scratched']=None
    elif change=='market':c['quote']['races']['1']['place_status']='CLOSED'
    elif change=='later':c['quote']['captured_at']='2026-12-20T10:10:00+08:00'
    elif change=='futuremodel':c['scoring_at']='2026-12-20T10:01:00+08:00'
    elif change=='wrongday':c['starts']['2']='2026-12-21T14:00:00+08:00'
    elif change=='badbounds':c['bounds']['win_max']=True
    elif change=='result':c['quote']['races']['1']['runners']['1']['finish']=1
    if change not in ('digest','provenance'):rebind(c)
    with pytest.raises(ValueError,match=reason):p.compare(**c)


def test_normalized_duplicate_names_and_invalid_clock():
    c=case();c['rosters']['1']['runners']['2']='Alpha1 (A001)';rebind(c)
    with pytest.raises(ValueError,match='ambiguous_model_roster'):p.compare(**c)
    c=case();c['as_of']='2026-12-20T10:06:00'
    with pytest.raises(ValueError):p.compare(**c)


def test_frozen_selection_must_predate_quote():
    c=case();c['selection_at']='2026-12-20T10:00:01+08:00';rebind(c)
    with pytest.raises(ValueError,match='invalid_cutoff_order'):p.compare(**c)


def test_unbound_or_too_late_first_start_fails():
    c=case();c['starts']['2']='2026-12-20T14:01:00+08:00'
    with pytest.raises(ValueError,match='source_digest_mismatch'):p.compare(**c)
    c=case();c['meeting_first_start']='2026-12-20T14:00:00+08:00';rebind(c)
    with pytest.raises(ValueError,match='invalid_first_start'):p.compare(**c)


def test_unselected_race_cannot_carry_result_fields():
    c=case();c['quote']['races']['4']=copy.deepcopy(c['quote']['races']['1'])
    c['quote']['races']['4']['result']='winner';rebind(c)
    with pytest.raises(ValueError,match='invalid_or_outcome_bearing_input'):p.compare(**c)

@pytest.mark.parametrize('bound', ['win_min', 'win_max', 'place_min', 'place_max'])
def test_even_nonbinding_change_invalidates_registration(bound):
    c = case()
    c['bounds'][bound] += .01
    rebind(c)
    with pytest.raises(ValueError, match='unverified_or_changed_policy'):
        p.compare(**c)


def test_registration_age_or_cutoff_change_and_time_travel():
    c = case()
    c['evidence']['max_age_seconds'] += 1
    with pytest.raises(ValueError, match='unverified_or_changed_policy'):
        p.compare(**c)
    c = case()
    c['cutoff'] = '2026-12-20T10:04:00+08:00'
    with pytest.raises(ValueError, match='unverified_or_changed_policy'):
        p.compare(**c)
    c = case()
    c['evidence']['policy_verified'] = False
    with pytest.raises(ValueError, match='unverified_or_changed_policy'):
        p.compare(**c)
    for t in ('09:40:01', '10:00:00', '10:00:02'):
        c = case()
        c['evidence']['policy_registered_at'] = '2026-12-20T' + t + '+08:00'
        commit_fixture(c)
        with pytest.raises(ValueError, match='late_policy_registration'):
            p.compare(**c)
    c = case()
    c['selection_at'] = c['quote']['captured_at']
    rebind(c)
    with pytest.raises(ValueError, match='invalid_cutoff_order'):
        p.compare(**c)


@pytest.mark.parametrize('age', [True, -1, 0, float('nan'), 86401, '60', None])
def test_invalid_pool_age_budget_rejected(age):
    c = case()
    c['evidence']['max_age_seconds'] = age
    with pytest.raises(ValueError, match='invalid_pool_age_limit'):
        p.compare(**c)


@pytest.mark.parametrize('market', ['win', 'place'])
def test_both_pool_times_bound_to_same_quote_and_decision(market):
    key = market + '_updated_at'
    for time in ('09:58:59', '10:00:01'):
        c = case()
        c['quote']['races']['2'][key] = '2026-12-20T' + time + '+08:00'
        with pytest.raises(ValueError, match='source_digest_mismatch'):
            p.compare(**c)
        rebind(c)
        with pytest.raises(ValueError, match='invalid_or_stale_pool_time'):
            p.compare(**c)
    c = case()
    c['quote']['races']['2'][key] = '2026-12-20T09:59:00+08:00'
    rebind(c)
    assert p.compare(**c)['qualifying_count'] == 2
    del c['quote']['races']['2'][key]
    rebind(c)
    with pytest.raises(ValueError, match='invalid_or_outcome_bearing_input'):
        p.compare(**c)


def test_stale_capture_not_reapproved_by_recent_decision():
    c = case()
    c['as_of'] = '2026-12-20T10:07:01+08:00'
    with pytest.raises(ValueError, match='stale_common_quote'):
        p.compare(**c)
