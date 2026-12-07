#!/usr/bin/env python3
"""AU development-only monthly expanding-window residual experiment."""
import json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.special import logsumexp
from asof_rates import add_asof_rates
from hkjc_r3 import transform, train_cl, ptop3
from hkjc_r4 import fit_offset

HERE = Path(__file__).resolve().parent
ROOT = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
OUT = HERE / 'au_r1_results.json'
KEYS = HERE.parent / 'stage0b/au_clean_eligible_base_dev_keys.csv'
L2 = 100.0

def load_data():
    left = pd.read_csv(ROOT/'t4-gbm/au_dev.csv.gz', low_memory=False)
    right = pd.read_csv(ROOT/'racing-full/racing-stage1-au-raw.csv.gz', low_memory=False)
    allow = pd.read_csv(KEYS, dtype={'date':str, 'meeting':str})
    allow['race_key'] = allow.date+'|'+allow.meeting+'|'+allow.race.astype(str)
    if allow.race_key.duplicated().any(): raise ValueError('duplicate whitelist race')
    for frame in (left,right):
        if frame.duplicated(['race_key','horse_number']).any(): raise ValueError('duplicate horse key')
        if (pd.to_datetime(frame.date,errors='raise') > pd.to_datetime(frame.dev_end,errors='raise')).any(): raise ValueError('non-dev record')
    left = left[left.race_key.isin(allow.race_key)].copy()
    right = right[right.race_key.isin(allow.race_key)].copy()
    if not (left.race_key.str.split('|',regex=False).str[0] == left.date).all(): raise ValueError('race/date mismatch')
    rawcols=[c for c in right if c.startswith('raw__')]
    d=left.merge(right[['race_key','horse_number']+rawcols],on=['race_key','horse_number'],how='left',validate='one_to_one',indicator=True)
    summary={'whitelist_races':len(allow),'found_races':int(d.race_key.nunique()),'rows':len(d),'raw_joined_rows':int((d._merge=='both').sum())}
    d['finish_pos']=pd.to_numeric(d.finish_pos,errors='coerce')
    def classify(g):
        p=g.finish_pos.to_numpy(); tied=pd.Series(p).dropna().duplicated().any()
        if tied: return 'tie'
        if len(g)<4 or not np.isfinite(p).all() or not np.array_equal(np.sort(p),np.arange(1,len(g)+1)) or not np.isfinite(g.engine_score).all(): return 'invalid'
        return 'valid'
    status=d.groupby('race_key',sort=False).apply(classify,include_groups=False)
    summary['excluded_tied_races']=int((status=='tie').sum()); summary['excluded_other_races']=int((status=='invalid').sum())
    d=d[d.race_key.isin(status.index[status=='valid'])].sort_values(['date','race_key','horse_number']).reset_index(drop=True)
    d['distance']=pd.to_numeric(d.raw__distance.astype('string').str.extract(r'(\d+)',expand=False),errors='coerce')
    d['weight']=pd.to_numeric(d.raw__weight.astype('string').str.extract(r'(\d+(?:\.\d+)?)',expand=False),errors='coerce')
    d['draw']=pd.to_numeric(d.raw__draw,errors='coerce').where(lambda x:x>0)
    # No positions/running-style history in the permitted extracts.
    d['running_style']=np.nan
    d=add_asof_rates(d,{'jockey_rate':['raw__jockey'],'trainer_rate':['raw__trainer'],'sire_rate':['raw__sire'], 'draw_distance':['draw','distance'],'jockey_distance':['raw__jockey','distance'],'sire_surface':['raw__sire','raw__surface']})
    d['month']=d.date.str[:7]
    d['market_valid']=d.groupby('race_key').sp.transform(lambda x: bool((np.isfinite(x)&(x>1)).all()))
    summary['valid_races']=int(d.race_key.nunique()); summary['valid_rows']=len(d)
    summary['availability']={c:int(d[c].notna().sum()) for c in ['draw','distance','raw__surface','raw__class','weight','raw__jockey','raw__trainer','raw__sire','running_style','sp']}
    summary['market_complete_races']=int(d.loc[d.market_valid,'race_key'].nunique())
    return d,summary

def measure(g,s):
    pos=g.finish_pos.to_numpy(); p3=ptop3(s); y=(pos<=3).astype(int); order=np.argsort(-s,kind='stable'); p=np.exp(s-logsumexp(s)); first=np.flatnonzero(pos==1)[0]; second=np.flatnonzero(pos==2)[0]
    return {'loss_sum':float((-(y*np.log(p3)+(1-y)*np.log1p(-p3))).sum()),'n':len(g),'gold':int((pos[order[:4]]<=3).sum()==3),'good':int((pos[order[:2]]<=3).sum()==2),'pl_top2':float(p[first]*p[second]/(1-p[first]))}

def metrics(data, name, base):
    a=data[data.arm==name].set_index('race'); b=data[data.arm==base].set_index('race'); x=a.join(b,how='inner',rsuffix='_base')
    if not len(x): return None
    fields=['loss_sum','gold','good','pl_top2']; out={'races':len(x),'horses':int(x.n.sum())}
    by=x.groupby('date')[[*fields,*[f+'_base' for f in fields],'n']].sum(); counts=x.groupby('date').size().to_numpy(); arr=by.to_numpy(); rng=np.random.default_rng(20261208); samples=rng.integers(0,len(by),size=(2000,len(by))); boot=arr[samples].sum(axis=1); cnt=counts[samples].sum(axis=1)
    for i,f in enumerate(fields):
        denom=x.n.sum() if f=='loss_sum' else len(x); den=boot[:,-1] if f=='loss_sum' else cnt
        out[f]=float(x[f].sum()/denom); out[f+'_delta']=float((x[f]-x[f+'_base']).sum()/denom); out[f+'_ci95']=list(map(float,np.quantile((boot[:,i]-boot[:,i+4])/den,[.025,.975])))
    return out

def main():
    d,summary=load_data()
    groups={'draw':['draw'],'weight':['weight'],'jockey':['jockey_rate'],'trainer':['trainer_rate'],'sire':['sire_rate'],'running_style':['running_style'],'draw_distance':['draw_distance'],'jockey_distance':['jockey_distance'],'sire_surface':['sire_surface']}
    raw=sum([groups[k] for k in ['draw','weight','jockey','trainer','sire','running_style']],[]); inter=sum([groups[k] for k in ['draw_distance','jockey_distance','sire_surface']],[])
    arms={'R1':raw,'R2':raw+inter}
    for k,cols in groups.items(): arms['drop-'+k]=[c for c in raw+inter if c not in cols]
    records=[]; folds={}
    for month in sorted(d.month.unique()):
        train=d[d.month<month].reset_index(drop=True); test=d[d.month==month].reset_index(drop=True)
        fold={'train_races':int(train.race_key.nunique()),'test_races':int(test.race_key.nunique())}; folds[month]=fold
        if not len(train): continue
        temp=float(train_cl(train.engine_score.to_numpy()[:,None],train,l2=0,positive=True)[0]); offtrain=train.engine_score.to_numpy()*temp; offtest=test.engine_score.to_numpy()*temp
        scores={'E':offtest}; fold['inverse_temperature']=temp
        for name,cols in arms.items():
            a,b=transform(train[cols].astype(float),test[cols].astype(float)); beta=fit_offset(a,train,offtrain); scores[name]=offtest+b@beta
        mt=train[train.market_valid].reset_index(drop=True); mtest=test[test.market_valid].reset_index(drop=True)
        market_scores={}
        if len(mt) and len(mtest):
            cols=['engine_score']+raw+inter
            a,b=transform(mt[cols].astype(float),mtest[cols].astype(float)); beta=fit_offset(a,mt,-np.log(mt.sp.to_numpy())); market_scores={'Market':-np.log(mtest.sp.to_numpy()),'Market+E+raw':-np.log(mtest.sp.to_numpy())+b@beta}
            fold['market_train_races']=int(mt.race_key.nunique()); fold['market_test_races']=int(mtest.race_key.nunique())
        for name,s in scores.items():
            for _,g in test.groupby('race_key',sort=False): records.append({'date':g.date.iloc[0],'race':g.race_key.iloc[0],'month':month,'arm':name,'market_valid':bool(g.market_valid.iloc[0]),**measure(g,s[g.index.to_numpy()])})
        for name,s in market_scores.items():
            for _,g in mtest.groupby('race_key',sort=False): records.append({'date':g.date.iloc[0],'race':g.race_key.iloc[0],'month':month,'arm':name,'market_valid':True,**measure(g,s[g.index.to_numpy()])})
        print(month,fold,flush=True)
    data=pd.DataFrame(records)
    result={'input':summary,'folds':folds,'l2':L2,'bootstrap_replicates':2000,'bootstrap_seed':20261208,'versus_E':{},'market_common_versus_market':{},'market_common_versus_E':{},'drop_versus_R2':{},'monthly':{}}
    for name in ['E']+list(arms): result['versus_E'][name]=metrics(data,name,'E')
    for name in arms:
        if name.startswith('drop-'): result['drop_versus_R2'][name]=metrics(data,name,'R2')
    common=data[data.market_valid]
    for name in ['E','R2','Market','Market+E+raw']: result['market_common_versus_market'][name]=metrics(common,name,'Market')
    for name in ['E','R2','Market','Market+E+raw']: result['market_common_versus_E'][name]=metrics(common,name,'E')
    for (month,name),q in data.groupby(['month','arm']):
        result['monthly'].setdefault(month,{})[name]={'races':len(q),'loss_sum_per_runner':float(q.loss_sum.sum()/q.n.sum())}
    OUT.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps(result['input'],indent=2),flush=True)
if __name__=='__main__': main()
