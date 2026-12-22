import datetime as dt
import json
import math
from pathlib import Path
import pytest
from forward import evaluate, score

MODEL={'columns':['a','b'],'mean_centered':[0,0],'sd':[1,2],'weights':[1,2],'calibration_inverse_temperature':1}
NOW=dt.datetime.fromisoformat('2026-12-24T12:00:00+00:00')

def seal():
    return {'schema':'au-tabicl-seal/v1','race_id':'r1','date':'2026-12-23','start_utc':'2026-12-23T03:00:00+00:00','sealed_at':'2026-12-23T02:00:00+00:00','horses':{str(i):{'horse_name':f'h{i}','engine_p':1/3,'features':{'a':4-i,'b':0}} for i in range(1,4)}}

def files(tmp_path,s=None):
    a=tmp_path/'seals'; b=tmp_path/'results'; a.mkdir(); b.mkdir(); s=s or seal()
    (a/'r.json').write_text(json.dumps(s))
    (b/'r.json').write_text(json.dumps({'schema':'au-linear-result/v1','race_id':'r1','horses':{str(i):{'horse_name':f'h{i}','placing':i} for i in range(1,4)}}))
    return a,b

def test_threshold_hides_all_scores(tmp_path):
    a,b=files(tmp_path); result=evaluate(a,b,MODEL,now=NOW)
    assert result['races']==1 and not result['ready'] and 'results' not in result
    assert not any('delta' in k or 'hit' in k for k in result)

def test_eligible_synthetic_calculation(tmp_path):
    a,b=files(tmp_path); result=evaluate(a,b,MODEL,now=NOW,target_days=1,target_races=1,bootstrap=30)
    assert result['ready'] and result['results']['delta_ll_mean']==pytest.approx(math.log(3*math.exp(2)/(math.exp(2)+math.exp(1)+1)))
    assert result['results']['linear_top2_hit']==1

def test_future_seal_rejected(tmp_path):
    s=seal(); s['sealed_at']='2026-12-25T00:00:00+00:00'; s['start_utc']='2026-12-25T03:00:00+00:00'; s['date']='2026-12-25'
    a,b=files(tmp_path,s); out=evaluate(a,b,MODEL,now=NOW)
    assert out['races']==0 and out['excluded'][0]['reason']=='future_seal'

def test_missing_columns_excludes_whole_race(tmp_path):
    s=seal(); del s['horses']['1']['features']['b']; a,b=files(tmp_path,s)
    out=evaluate(a,b,MODEL,now=NOW)
    assert out['races']==0 and out['excluded'][0]['missing']=={'1':['b']}

def test_old_results_never_opened(tmp_path):
    s=seal(); s['date']='2026-11-23'; a,b=files(tmp_path,s)
    (b/'r.json').unlink(); (b/'r.json').mkdir()
    out=evaluate(a,b,MODEL,now=NOW)
    assert out['excluded'][0]['reason']=='pre_forward_date'

def test_late_seal_rejected(tmp_path):
    s=seal(); s['sealed_at']=s['start_utc']; a,b=files(tmp_path,s)
    assert evaluate(a,b,MODEL,now=NOW)['excluded'][0]['reason']=='sealed_after_start'

def test_nested_seal_directory(tmp_path):
    a,b=files(tmp_path)
    (a/'2026-12-23').mkdir(); (b/'2026-12-23').mkdir()
    (a/'r.json').rename(a/'2026-12-23'/'r.json')
    (b/'r.json').rename(b/'2026-12-23'/'r.json')
    assert evaluate(a,b,MODEL,now=NOW)['races']==1
