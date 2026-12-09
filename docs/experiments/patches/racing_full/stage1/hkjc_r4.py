#!/usr/bin/env python3
"""HKJC residual experiment. Strictly bounded to the existing dev extracts."""
import json, re
from collections import defaultdict, deque
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import logsumexp
from hkjc_r3 import ROOT, read_input, transform, train_cl, ptop3
from asof_rates import add_asof_rates

OUT = Path(__file__).with_name('hkjc_r4_results.json')
CUTOFF = '2024-08-01'
L2 = 100.0

def enrich(d):
    """Read only source paths named by authorised rows; update form after each day."""
    ids, odds, positions = {}, {}, {}
    for source in d.raw__source.dropna().unique():
        path = Path(source)
        source_rows = d[d.raw__source == source]
        if not (source_rows.date == path.parent.name[:10]).all():
            raise ValueError(f'source date mismatch: {path}')
        # A path must belong to a development row and match its dated parent.
        match = re.fullmatch(r'(\d{4}-\d{2}-\d{2})_(ShaTin|HappyValley)', path.parent.name)
        if not match or not ('2019-08-01' <= match[1] < CUTOFF):
            raise ValueError(f'out of range source path: {path}')
        text = path.read_text(encoding='utf-8')
        race = int(re.search(r'Race (\d+)', path.name)[1]); key = path.parent.name+'|'+str(race)
        for block in re.split(r'(?m)^馬號:\s*', text)[1:]:
            number = re.match(r'(\d+)', block)
            ident = re.search(r'(?m)^烙號:\s*([^\s]+)', block)
            if number and ident: ids[(key,int(number[1]))] = ident[1]
        result_path = path.parent / (path.parent.name+'_全日賽果.json')
        if result_path not in positions:
            positions[result_path] = json.loads(result_path.read_text(encoding='utf-8')) if result_path.exists() else {}
        for row in positions[result_path].get(str(race), {}).get('results', []):
            try:
                k=(key,int(row['horse_no'])); odds[k]=float(row['win_odds'])
                running = str(row.get('running_positions','')).split()
                if len(running)>=2 and running[0].isdigit(): positions[k]=int(running[0])
            except (ValueError, KeyError, TypeError): pass
    history=defaultdict(lambda: deque(maxlen=3)); counts=defaultdict(int)
    style=np.full(len(d),np.nan); low=np.full(len(d),np.nan)
    for _, g in d.groupby('date',sort=True):
        for i,row in g.iterrows():
            k=(row.race_key,int(row.horse_number)); h=ids.get(k)
            if h and history[h]: style[i]=np.mean(history[h])
            if pd.notna(row.raw__jockey) and str(row.raw__jockey).strip(): low[i]=float(counts[str(row.raw__jockey)]<20)
        for _,row in g.iterrows():
            k=(row.race_key,int(row.horse_number)); h=ids.get(k)
            if h and k in positions: history[h].append(positions[k])
            if pd.notna(row.raw__jockey) and str(row.raw__jockey).strip(): counts[str(row.raw__jockey)]+=1
    d['early_position']=style; d['jockey_low_experience']=low
    d['market_odds']=[odds.get((r,int(n)),np.nan) for r,n in zip(d.race_key,d.horse_number)]
    return d, {'horse_id_rows':sum((r,int(n)) in ids for r,n in zip(d.race_key,d.horse_number)), 'early_position_rows':int(np.isfinite(style).sum()),'odds_rows':int(d.market_odds.notna().sum())}

def fit_offset(x, frame, offset, l2=L2):
    keys=frame.race_key.to_numpy(); starts=np.r_[0,np.flatnonzero(keys[1:]!=keys[:-1])+1]; sizes=np.diff(np.r_[starts,len(keys)])
    winners=np.flatnonzero(frame.finish_pos.to_numpy()==1)
    def objective(beta):
        s=offset+x@beta; mx=np.maximum.reduceat(s,starts); ex=np.exp(s-np.repeat(mx,sizes)); totals=np.add.reduceat(ex,starts); p=ex/np.repeat(totals,sizes)
        return (np.sum(mx+np.log(totals))-s[winners].sum()+l2*(beta@beta)/2)/len(starts), (x.T@p-x[winners].sum(axis=0)+l2*beta)/len(starts)
    fit=minimize(objective,np.zeros(x.shape[1]),jac=True,method='L-BFGS-B',options={'maxiter':400,'ftol':1e-10})
    if not fit.success: raise RuntimeError(str(fit.message))
    return fit.x

def main():
    left=read_input(ROOT/'t4-gbm/hkjc_dev.csv.gz'); right=read_input(ROOT/'racing-full/racing-stage1-hkjc-raw.csv.gz')
    keys=['race_key','horse_number']; rawcols=[c for c in right if c.startswith('raw__')]
    d=left.merge(right[keys+rawcols],on=keys,validate='one_to_one',how='left')
    d['finish_pos']=pd.to_numeric(d.finish_pos,errors='coerce')
    def valid(g):
        return len(g)>=4 and g.finish_pos.notna().all() and np.array_equal(np.sort(g.finish_pos.to_numpy()),np.arange(1,len(g)+1)) and np.isfinite(g.engine_score).all()
    ok=d.groupby('race_key',sort=False).apply(valid,include_groups=False)
    d=d[d.race_key.isin(ok.index[ok])].sort_values(['date','race_key','horse_number']).reset_index(drop=True)
    d,availability=enrich(d)
    d['distance']=pd.to_numeric(d.raw__distance.str.extract(r'(\d+)',expand=False),errors='coerce')
    groups={'jockey_rate':['raw__jockey'],'trainer_rate':['raw__trainer'],'sire_rate':['raw__sire'], 'draw_distance':['raw__draw','distance'],'jockey_distance':['raw__jockey','distance'],'sire_surface':['raw__sire','raw__surface']}
    d=add_asof_rates(d,groups)
    feature_groups={'draw':['raw__draw'], 'weight':['raw__weight'], 'jockey':['jockey_rate','jockey_low_experience'], 'trainer':['trainer_rate'], 'sire':['sire_rate'], 'running_style':['early_position'], 'draw_distance':['draw_distance'], 'jockey_distance':['jockey_distance'], 'sire_surface':['sire_surface']}
    raw=sum([feature_groups[k] for k in ['draw','weight','jockey','trainer','sire','running_style']],[])
    ints=sum([feature_groups[k] for k in ['draw_distance','jockey_distance','sire_surface']],[])
    arms={'E':[], 'R1':raw, 'R2':raw+ints}
    for group,cols in feature_groups.items(): arms['drop-'+group]=[c for c in raw+ints if c not in cols]
    d['season']=pd.to_datetime(d.date).dt.year-(pd.to_datetime(d.date).dt.month<8).astype(int)
    records=[]; folds={}; coefficients={}
    for season in range(2020,2024):
        tr=d.season<season; te=d.season==season
        folds[str(season)]={'train_races':int(d.loc[tr,'race_key'].nunique()),'test_races':int(d.loc[te,'race_key'].nunique())}
        if not tr.any() or not te.any(): continue
        train=d.loc[tr].reset_index(drop=True); test=d.loc[te].reset_index(drop=True)
        temp=float(train_cl(train.engine_score.to_numpy()[:,None],train,l2=0,positive=True)[0]); offsets=train.engine_score.to_numpy()*temp; off_test=test.engine_score.to_numpy()*temp
        scores={'E':off_test}; coefficients[str(season)]={'temperature_inverse':temp}
        for name,cols in arms.items():
            if name=='E': continue
            a,b=transform(train[cols].apply(pd.to_numeric,errors='coerce'),test[cols].apply(pd.to_numeric,errors='coerce'))
            beta=fit_offset(a,train,offsets); scores[name]=off_test+b@beta
            coefficients[str(season)][name]={'max_abs_standardized':float(np.max(np.abs(beta))), 'l2_norm':float(np.linalg.norm(beta)), 'coefficients':dict(zip(cols+[c+'__missing' for c in cols],map(float,beta)))}
        print('season',season,'completed fits',flush=True)
        for _,g in test.groupby('race_key',sort=False):
            idx=g.index.to_numpy(); pos=g.finish_pos.to_numpy(); market=g.market_odds.to_numpy(); market_ok=np.isfinite(market).all() and (market>1).all()
            ss={name:s[idx] for name,s in scores.items()}
            if market_ok: ss['Market']= -np.log(market)
            for name,sc in ss.items():
                p3=ptop3(sc); y=(pos<=3).astype(int); loss=-(y*np.log(p3)+(1-y)*np.log1p(-p3)); order=np.argsort(-sc,kind='stable'); p=np.exp(sc-logsumexp(sc)); first=np.flatnonzero(pos==1)[0]; second=np.flatnonzero(pos==2)[0]
                records.append({'date':g.date.iloc[0], 'race':g.race_key.iloc[0], 'season':season,'arm':name,'market_ok':market_ok,'loss_sum':float(loss.sum()),'n':len(g),'gold':int(np.sum(pos[order[:4]]<=3)==3),'good':int(np.sum(pos[order[:2]]<=3)==2),'pl_top2':float(p[first]*p[second]/(1-p[first]))})
    data=pd.DataFrame(records); dates=sorted(data.date.unique()); rng=np.random.default_rng(20261208); samples=rng.integers(0,len(dates),size=(1000,len(dates)))
    def metrics(q,base):
        paired=q.set_index('race').join(base.set_index('race'),rsuffix='_E'); days=paired.groupby('date')[['loss_sum','loss_sum_E','n','gold','gold_E','good','good_E','pl_top2','pl_top2_E']].sum().reindex(dates,fill_value=0); counts=paired.groupby('date').size().reindex(dates,fill_value=0).to_numpy(); boots=days.to_numpy()[samples].sum(axis=1); ns=counts[samples].sum(axis=1)
        out={'races':len(q),'horses':int(q.n.sum())}
        for m in ['top3_logloss','gold','good','pl_top2']:
            col='loss_sum' if m=='top3_logloss' else m; den=paired.n.sum() if m=='top3_logloss' else len(paired); bden=boots[:,2] if m=='top3_logloss' else ns; ix={'top3_logloss':(0,1),'gold':(3,4),'good':(5,6),'pl_top2':(7,8)}[m]
            out[m]=float(paired[col].sum()/den); out[m+'_delta_E']=float((paired[col]-paired[col+'_E']).sum()/den); out[m+'_delta_E_ci95']=list(map(float,np.quantile((boots[:,ix[0]]-boots[:,ix[1]])/bden,[.025,.975])))
        return out
    result={'cutoff_exclusive':CUTOFF,'l2':L2,'availability':availability,'folds':folds,'coefficients':coefficients,'metrics':{},'season_metrics':{},'market_common_sample':{}}
    base=data[data.arm=='E']
    for arm in arms: result['metrics'][arm]=metrics(data[data.arm==arm],base)
    for season in range(2021,2024):
        result['season_metrics'][str(season)]={}
        for arm in ['E','R1','R2']:
            q=data[(data.arm==arm)&(data.season==season)]; result['season_metrics'][str(season)][arm]=float(q.loss_sum.sum()/q.n.sum())
    for arm in ['E','R2','Market']:
        q=data[(data.arm==arm)&data.market_ok]; result['market_common_sample'][arm]=metrics(q,base[base.market_ok]) if len(q) else None
    OUT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n'); print(json.dumps({k:v for k,v in result.items() if k!='coefficients'},ensure_ascii=False,indent=2))
if __name__=='__main__': main()
