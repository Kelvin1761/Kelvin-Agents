import copy
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).parent))
import raw_pool_check as c
import lineup_link


def data():
    day='2026-12-20';stamp=f'{day}T10:00:00+08:00'
    pools=[]
    for n in (1,2,3):
        for kind in ('WIN','PLA'):
            pools.append({'id':f'MTG_20261220_0001{kind}{n}', 'oddsType':kind,
                          'leg':{'number':n,'races':[n]}, 'status':'START_SELL','sellStatus':'START_SELL',
                          'cWinSelections':[], 'oddsLastUpdateTime':f'{day}T09:59:00+08:00',
                          'lastUpdateTime':stamp,
                          'oddsNodes':[{'combString':'01','oddsValue':'2.5'}, {'combString':'02','oddsValue':'3.0'}]})
    payload={'data':{'raceMeetings':[{'pmPools':pools}]}}
    schedule={str(n):f'{day}T{12+n}:00:00+08:00' for n in (1,2,3)}
    return payload,dict(day=day,venue='ShaTin',schedule=schedule,captured_at=stamp,
                        meeting_ref={'day':day,'id':'MTG_20261220_0001','venue':'ShaTin'})


def test_output_matches_lineup_quote_races_contract():
    payload,kw=data();r=c.inspect_pools(payload,**kw)
    assert set(r)=={'1','2','3'}
    assert r['1']['runners']=={'1':{'win':2.5,'place':2.5},'2':{'win':3.,'place':3.}}
    assert set(r['1'])=={'meeting_id','venue','win_updated_at','place_updated_at','win_status','place_status','pre_race','scratched','runners'}


@pytest.mark.parametrize('mode,reason', [('two_meetings','meeting_count'),('error','graphql_error'),
    ('duplicate_pool','duplicate_or_unexpected_pool'),('wrong_date','pool_id_mismatch'),('wrong_market','pool_id_mismatch'),
    ('wrong_race','pool_id_mismatch'),('prefix','meeting_prefix_mismatch'),('leg','invalid_pool_leg'),
    ('status','pool_not_selling'),('sell','pool_not_selling'),('composite','unexpected_composite_selections'),
    ('missing_update','invalid_odds_update_time'),('late_update','invalid_odds_update_time'),
    ('duplicate_node','duplicate_runner'),('bad_combo','invalid_combination'),('zero_combo','invalid_combination'),
    ('missing_price','invalid_price'),('scratch','invalid_price'),('nan','invalid_price'),('invalid_win','invalid_price'),
    ('mismatch','pool_runner_mismatch'),('missing_pool','incomplete_pools'),('after_start','at_or_after_start')])
def test_invalid_response_fails_closed(mode,reason):
    payload,kw=data();pools=payload['data']['raceMeetings'][0]['pmPools']; pool=pools[0]
    if mode=='two_meetings':payload['data']['raceMeetings'].append({'pmPools':[]})
    elif mode=='error':payload['errors']=[{'message':'error'}]
    elif mode=='duplicate_pool':pools.append(copy.deepcopy(pool))
    elif mode=='wrong_date':pool['id']='MTG_20261219_0001WIN1'
    elif mode=='wrong_market':pool['id']='MTG_20261220_0001PLA1'
    elif mode=='wrong_race':pool['id']='MTG_20261220_0001WIN2'
    elif mode=='prefix':pools[1]['id']='MTG_20261220_0002PLA1'
    elif mode=='leg':pool['leg']['number']=2
    elif mode=='status':pool['status']='STOP_SELL'
    elif mode=='sell':pool['sellStatus']=None
    elif mode=='composite':pool['cWinSelections']=[{'name':'x'}]
    elif mode=='missing_update':pool['oddsLastUpdateTime']=None
    elif mode=='late_update':pool['oddsLastUpdateTime']='2026-12-20T10:00:01+08:00'
    elif mode=='duplicate_node':pool['oddsNodes'].append(copy.deepcopy(pool['oddsNodes'][0]))
    elif mode=='bad_combo':pool['oddsNodes'][0]['combString']='1'
    elif mode=='zero_combo':pool['oddsNodes'][0]['combString']='00'
    elif mode=='missing_price':pool['oddsNodes'][0]['oddsValue']=None
    elif mode=='scratch':pool['oddsNodes'][0]['oddsValue']='SCR'
    elif mode=='nan':pool['oddsNodes'][0]['oddsValue']=float('nan')
    elif mode=='invalid_win':pool['oddsNodes'][0]['oddsValue']=1
    elif mode=='mismatch':pool['oddsNodes'].append({'combString':'03','oddsValue':'5'})
    elif mode=='missing_pool':pools.pop()
    elif mode=='after_start':kw['captured_at']='2026-12-20T13:00:00+08:00'
    with pytest.raises(ValueError,match=reason):c.inspect_pools(payload,**kw)


def test_no_backfill_from_last_update_or_nonaware_time():
    payload,kw=data();pool=payload['data']['raceMeetings'][0]['pmPools'][0]
    del pool['oddsLastUpdateTime']
    with pytest.raises(ValueError,match='invalid_odds_update_time'):c.inspect_pools(payload,**kw)
    pool['oddsLastUpdateTime']='2026-12-20T09:59:00'
    with pytest.raises(ValueError,match='timezone'):c.inspect_pools(payload,**kw)


def test_mapping_connects_to_lineup_link_on_synthetic_inputs():
    import test_lineup_link
    payload,kw=data()
    case=test_lineup_link.sample()
    case['quote']['races']=c.inspect_pools(payload,**kw)
    out=lineup_link.diagnose(**case)
    assert out['status']=='consistent_conditional_on_caller_sources' and out['race_count']==3


def test_race_ten_suffix_and_leg_number():
    payload,kw=data()
    for n in range(4,11):
        kw['schedule'][str(n)]=f'2026-12-20T{20}:00:00+08:00'
        for kind in ('WIN','PLA'):
            template=copy.deepcopy(payload['data']['raceMeetings'][0]['pmPools'][0])
            template.update(id=f'MTG_20261220_0001{kind}{n}',oddsType=kind,leg={'number':n,'races':[n]})
            payload['data']['raceMeetings'][0]['pmPools'].append(template)
    assert '10' in c.inspect_pools(payload,**kw)


def test_all_pools_replaced_by_another_meeting_same_day():
    payload,kw=data()
    for row in payload['data']['raceMeetings'][0]['pmPools']:
        row['id'] = row['id'].replace('_0001', '_9999')
    with pytest.raises(ValueError, match='meeting_id_mismatch'):
        c.inspect_pools(payload, **kw)


@pytest.mark.parametrize('field,value', [('venue','HappyValley'),('day','2026-12-19'),
                                           ('id','MTG_20261219_0001'),('id',None)])
def test_pool_requires_independent_same_day_venue_ref(field,value):
    payload,kw=data()
    kw['meeting_ref'][field]=value
    with pytest.raises(ValueError, match='invalid_meeting_ref'):
        c.inspect_pools(payload, **kw)


def unbound():
    payload, kw = data()
    for k in ('meeting_ref', 'venue'):
        kw.pop(k)
    kw.update(observed_before={n:'2026-12-20T09:59:00+08:00' for n in kw['schedule']},
              observed_after={n:'2026-12-20T10:00:01+08:00' for n in kw['schedule']},
              numbers={n:['1','2'] for n in kw['schedule']}, max_age_seconds=60)
    return payload, kw


def test_number_only_counts_do_not_confer_identity_or_expose_prices():
    payload, kw = unbound()
    result = c.observation_counts(payload, **kw)
    assert result == dict(status='unbound_number_only', races=3, runners=6, pools=6,
                          updated_since_first_card=6, within_age_at_receipt=6,
                          both_pools_in_window=3, min_age_seconds=60, max_age_seconds=60)
    kw['observed_before']['1'] = '2026-12-20T09:59:59+08:00'
    payload['data']['raceMeetings'][0]['pmPools'][3]['oddsLastUpdateTime'] = '2026-12-20T09:58:59+08:00'
    result = c.observation_counts(payload, **kw)
    assert (result['updated_since_first_card'], result['within_age_at_receipt'],
            result['both_pools_in_window']) == (3,5,1)
    _, strict = data()
    strict['meeting_ref'] = None
    with pytest.raises(ValueError, match='invalid_meeting_ref'):
        c.inspect_pools(payload, **strict)


@pytest.mark.parametrize('bad', ['missing','late','early','first','number','duplicate','age','prefix','price','leg'])
def test_number_only_scope_stays_strict(bad):
    payload, kw = unbound()
    pools = payload['data']['raceMeetings'][0]['pmPools']
    if bad == 'missing': kw['observed_before'].pop('1')
    if bad == 'late': kw['observed_before']['1'] = kw['captured_at']
    if bad == 'early': kw['observed_after']['1'] = kw['captured_at']
    if bad == 'first': kw['observed_after']['3'] = kw['schedule']['1']
    if bad == 'number': kw['numbers']['1'] = ['1','3']
    if bad == 'duplicate': kw['numbers']['1'].append('1')
    if bad == 'age': kw['max_age_seconds'] = True
    if bad == 'prefix': pools[1]['id'] = 'MTG_20261220_0002PLA1'
    if bad == 'price': pools[-1]['oddsNodes'][0]['oddsValue'] = 'SCR'
    if bad == 'leg': pools[2]['leg']['races'] = [4]
    with pytest.raises(ValueError):
        c.observation_counts(payload, **kw)
