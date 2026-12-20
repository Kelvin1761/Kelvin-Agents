import copy
import sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).parent))
import lineup_link as m


def sample():
    day='2026-12-20'; venue='ShaTin'
    lists={str(n):[{'number':'1','name':f'Alpha {n}', 'status':'active'},
                   {'number':'2','name':f'Beta {n}', 'status':'active'}] for n in range(1,4)}
    for n, entries in lists.items():
        for runner, code in zip(entries, ('A00' + n, 'B00' + n)):
            runner.update(horse_code=code,hkjc_horse_id='HK_2023_'+code)
    def src(time):return {'day':day,'venue':venue,'races':{k:{'captured_at':time,'runners':copy.deepcopy(v)} for k,v in lists.items()}}
    time=lambda h,m=0:f'{day}T{h:02}:{m:02}:00+08:00'
    model={'day':day,'venue':venue,'sealed_at':time(8),'races':copy.deepcopy(lists)}
    quote={'day':day,'venue':venue,'captured_at':time(10), 'races':{k:{'meeting_id':'MTG_20261220_0001','venue':venue,'win_updated_at':time(9,59),'place_updated_at':time(9,59),'pre_race':True,'win_status':'START_SELL','place_status':'START_SELL','scratched':[],'runners':{'1':{'win':2.5,'place':1.5},'2':{'win':3.,'place':1.6}}} for k in lists}}
    return dict(day=day,venue=venue,meeting_ref={'day':day,'id':'MTG_20261220_0001','venue':venue},schedule={str(n):time(12+n) for n in range(1,4)},model=model,
                before=src(time(9)),quote=quote,after=src(time(10,1)),as_of=time(10,2),max_pool_age_seconds=90,
                provenance={k:True for k in ('meeting_ref_checked','model_seal_checked','schedule_checked','before_source_checked','after_source_checked','quote_source_checked','unique_quote_time')})


def test_number_only_prices_and_anonymous_result():
    result=m.diagnose(**sample())
    assert result['status']=='consistent_conditional_on_caller_sources'
    assert result['race_count']==3 and result['runner_count']==6 and result['number_only_quote'] is True
    assert 'Alpha' not in str(result) and 'Beta' not in str(result)


@pytest.mark.parametrize('mode,reason', [
    ('replaced','roster_changed'), ('nameswap','roster_changed'), ('withdrawn','withdrawal_reserve_or_unknown'),
    ('reserve','withdrawal_reserve_or_unknown'), ('added','roster_changed'), ('dupnum','duplicate_identity'),
    ('dupname','duplicate_identity'), ('crossrace','duplicate_meeting_identity'), ('partial','quote_roster_mismatch'),
    ('missing_price','missing_or_invalid_prices'), ('closed','pool_not_selling'), ('unknownscratch','withdrawal_reserve_or_unknown'),
    ('futurepool','pool_time_invalid_or_stale'), ('stalepool','pool_time_invalid_or_stale'),
    ('latebefore','lineups_do_not_bracket_quote'),('earlyafter','lineups_do_not_bracket_quote'),
    ('missing_race','race_inventory_mismatch'),('naive','timezone'),('terminal','invalid_schema_or_unexpected_data'),
    ('notattested','unverified_provenance'),('late_model','invalid_common_timing')])
def test_ambiguity_blocks_all(mode,reason):
    c=sample();r=c['after']['races']['1']['runners'];q=c['quote']['races']['1']
    if mode=='replaced':r[0]['name']='New Horse'
    elif mode=='nameswap':r[0]['name'],r[1]['name']=r[1]['name'],r[0]['name']
    elif mode=='withdrawn':r[0]['status']='withdrawn'
    elif mode=='reserve':r.append({'number':'3','name':'Reserve','status':'reserve'})
    elif mode=='added':r.append({'number':'3','name':'New','status':'active','horse_code':'D023','hkjc_horse_id':'HK_2025_D023'})
    elif mode=='dupnum':r[1]['number']='1'
    elif mode=='dupname':r[1]['name']=r[0]['name']
    elif mode=='crossrace':
        for s in (c['model']['races']['2'],c['before']['races']['2']['runners'],c['after']['races']['2']['runners']):s[0]['name']='Alpha 1'
    elif mode=='partial':del q['runners']['2']
    elif mode=='missing_price':q['runners']['1']['place']=None
    elif mode=='closed':q['win_status']='CLOSED'
    elif mode=='unknownscratch':q['scratched']=None
    elif mode=='futurepool':q['place_updated_at']='2026-12-20T10:00:01+08:00'
    elif mode=='stalepool':q['win_updated_at']='2026-12-20T09:58:00+08:00'
    elif mode=='latebefore':c['before']['races']['1']['captured_at']=c['quote']['captured_at']
    elif mode=='earlyafter':c['after']['races']['1']['captured_at']=c['quote']['captured_at']
    elif mode=='missing_race':del c['before']['races']['3']
    elif mode=='naive':q['place_updated_at']='2026-12-20T09:59:00'
    elif mode=='terminal':q['runners']['1']['finish']=1
    elif mode=='notattested':c['provenance']['quote_source_checked']=False
    elif mode=='late_model':c['model']['sealed_at']='2026-12-20T10:01:00+08:00'
    with pytest.raises(ValueError,match=reason):m.diagnose(**c)


@pytest.mark.parametrize('variant,reason', [
    ('changed_id','roster_changed'), ('changed_brand','roster_changed'),
    ('conflicting_label','conflicting_printed_code'),('missing_brand','invalid_official_identity'),
    ('missing_id','invalid_official_identity'), ('missing_ref_check','unverified_provenance'),
    ('mixed_venue','pool_meeting_mismatch'), ('other_pool','pool_meeting_mismatch'),
    ('same_brand_different_name','duplicate_identity'), ('reused_brand','duplicate_meeting_identity')])
def test_strict_horse_and_meeting_binding(variant,reason):
    c=sample()
    r=c['after']['races']['1']['runners']
    pool=c['quote']['races']['1']
    if variant=='changed_id':
        r[0]['hkjc_horse_id']='HK_2024_A001'
    elif variant=='changed_brand':
        r[0].update(horse_code='D123',hkjc_horse_id='HK_2024_D123')
    elif variant=='conflicting_label':
        r[0]['name']+=' (B999)'
    elif variant=='missing_brand':
        r[0]['horse_code']=None
    elif variant=='missing_id':
        r[0]['hkjc_horse_id']=''
    elif variant=='missing_ref_check':
        c['provenance']['meeting_ref_checked']=False
    elif variant=='mixed_venue':
        pool['venue']='HappyValley'
    elif variant=='other_pool':
        pool['meeting_id']='MTG_20261220_0002'
    elif variant=='same_brand_different_name':
        r[1].update(horse_code='A001',hkjc_horse_id='HK_2023_A001')
    elif variant=='reused_brand':
        for lst in (c['model']['races']['2'], c['before']['races']['2']['runners'], c['after']['races']['2']['runners']):
            lst[0].update(horse_code='A001',hkjc_horse_id='HK_2023_A001')
    with pytest.raises(ValueError,match=reason):
        m.diagnose(**c)
