import json
import numpy as np
import pytest
import model
from features import NAMES

def x(trainer, **flags):
    return {'trainer':trainer,'flags':{n:flags.get(n) for n in NAMES}}

def test_season_boundaries():
    assert model.season('2020-09-01')==2020
    assert model.season('2021-07-31')==2020
    assert model.season('2021-09-01')==2021
    for d in ('2024-08-01','2020-08-31','2021-08-01'):
        with pytest.raises(ValueError): model.season(d)

def test_partial_pooling_and_zero_variance():
    mean, effects, tau=model.shrink({'a':[0.0]*20,'b':[1.0]*20,'c':[0.8]})
    assert tau>0 and mean<effects['c']<0.8
    mean,effects,tau=model.shrink({'a':[1.], 'b':[1.]})
    assert tau==0 and effects['a']==mean
    assert model.shrink({})==(0.,{},0.)

def test_only_prior_positive_actions_and_missing():
    rows=[(x('a',top_jockey=1,gear_first=1),0.5),(x('b',top_jockey=1,gear_removed=1),-0.1), (x(None,top_jockey=None),-0.9)]
    actions=model.fit_actions(rows); cm=model.fit_count(rows,actions)
    assert 'gear_first' in cm[0] and 'gear_removed' not in cm[0]
    race={'horses':[{'_intent':x('a',gear_first=1)}, {'_intent':x('a')}]}
    sc=model.scores(race,actions,cm)
    assert sc[0,1]>sc[1,1] and np.allclose(sc.sum(axis=0),0)
    assert model.fit_count([],model.fit_actions([]))[0]==[]

def test_no_future_outcomes_in_prior_season():
    def race(day, winner):
        hs=[]
        for n in range(1,5):
            hs.append({'n':n,'pos':1 if n==winner else (2 if n==1 else n+2),'raw':float(n), '_intent':x('a',gear_first=int(n==1))})
        return {'date':day,'meeting':day,'race':1,'horses':hs}
    a=[race('2020-09-01',1),race('2021-09-01',2),race('2022-09-01',3)]
    _, da, sa=model.build(a)
    b=[race('2020-09-01',1),race('2021-09-01',2),race('2022-09-01',4)]
    _, db, sb=model.build(b)
    assert da['2022']==db['2022']
    assert all(sa[k]==sb[k] for k in sa if k[0]=='2022-09-01')

def test_join_missing_duplicate_and_top_flag(tmp_path):
    feature=x('t'); feature.update(date='2020-09-01',meeting='m',race=1,n=1)
    fp=tmp_path/'f'; fp.write_text(json.dumps(feature)+'\n')
    bp=tmp_path/'b'; race={'date':'2020-09-01','meeting':'m','race':1,'horses':[{'n':1,'o':{'top_jockey_upgrade':1}}]}; bp.write_text(json.dumps(race)+'\n')
    out=model.load_base(bp,model.load_features(fp))
    assert out[0]['horses'][0]['_intent']['flags']['top_jockey']==1
    bp.write_text(json.dumps(race)+'\n'+json.dumps(race)+'\n')
    with pytest.raises(ValueError): model.load_base(bp,model.load_features(fp))

def test_synthetic_full_fit_and_holm(tmp_path):
    import evaluate
    races=[]
    for s in range(2020,2024):
        for d in range(1,7):
            day=f'{s}-09-{d:02d}'
            hs=[]
            for n in range(1,7):
                hs.append({'n':n,'pos':(7-n if d%3 else (n+1)%6+1),'raw':50.+n+(d%3),
                           '_intent':x('a' if n%2 else 'b',gear_first=(n+d)%2, class_drop=int(n==3))})
            races.append({'date':day,'meeting':day,'race':1,'horses':hs,'picks':list(range(6,0,-1))})
    outputs,fits,scores=model.build(races)
    assert set(fits)=={'2020','2021','2022','2023'}
    assert all(np.isfinite(v) for f in fits.values() for v in f['beta'])
    paths=[]
    for ix,rows in enumerate([races,*outputs]):
        path=tmp_path/(str(ix)+'.jsonl')
        with path.open('w') as f:
            for r in rows: f.write(json.dumps(r)+'\n')
        paths.append(str(path))
    holm=evaluate.holm(paths[0],paths[1:])
    assert len(holm['holm_p'])==2
    assert all(0 < p <= 1 for p in holm['holm_p'])
    assert len(scores)==24*6
    sp=tmp_path/'scores.jsonl'
    sp.write_text(''.join(json.dumps({'key':k,'scores':v})+'\n' for k,v in scores.items()))
    odds={(r['date'],'',r['race'],h['pos']):float(2+h['n']) for r in races for h in r['horses']}
    conditional=evaluate.conditional_market(paths[0],sp,odds)
    assert conditional['T1']['matched_runners']==18*6
    assert conditional['T1']['seasons']['2021']['signal_coefficient_per_unit'] is None
    import subprocess, sys
    ruler=evaluate.ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts/hkjc_replay_compare_v5.py'
    proc=subprocess.run([sys.executable,str(ruler),paths[0],paths[1],'--window','dev','--null','2'],capture_output=True,text=True,check=True)
    assert 'Δlog-loss' in proc.stdout and 'PL' in proc.stdout
