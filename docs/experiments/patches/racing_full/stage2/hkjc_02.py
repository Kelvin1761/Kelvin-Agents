#!/usr/bin/env python3
"""Pre-registered HKJC stage 2 peer-rating residual, development seasons only."""
import json, re, sys
from pathlib import Path
import numpy as np
import pandas as pd

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'stage1'))
from hkjc_r3 import ROOT, read_input, train_cl, transform, ptop3
from hkjc_r4 import fit_offset

def main():
 d=read_input(ROOT/'t4-gbm/hkjc_dev.csv.gz')
 raw=read_input(ROOT/'racing-full/racing-stage1-hkjc-raw.csv.gz')
 d=d.merge(raw[['race_key','horse_number','raw__source']],on=['race_key','horse_number'],validate='one_to_one')
 d['finish_pos']=pd.to_numeric(d.finish_pos,errors='coerce')
 def valid(g):
  return len(g)>=4 and g.finish_pos.notna().all() and np.array_equal(np.sort(g.finish_pos.to_numpy()),np.arange(1,len(g)+1)) and np.isfinite(g.engine_score).all()
 ok=d.groupby('race_key',sort=False).apply(valid,include_groups=False)
 d=d[d.race_key.isin(ok.index[ok])].sort_values(['date','race_key','horse_number']).reset_index(drop=True)
 features=json.loads((HERE/'hkjc_02_features.json').read_text())
 ids={}
 for source in d.raw__source.unique():
  p=Path(source); day=p.parent.name[:10]
  if not ('2019-08-01'<=day<'2024-08-01'): raise ValueError('out of bounds')
  text=p.read_text(encoding='utf-8'); race=int(re.search(r'Race (\d+)',p.name)[1]); key=p.parent.name+'|'+str(race)
  for block in re.split(r'(?m)^馬號:\s*',text)[1:]:
   number=re.match(r'(\d+)',block); horse=re.search(r'(?m)^烙號:\s*([A-Z]\d{3})',block)
   if number and horse: ids[(key,int(number[1]))]=horse[1]
 d['peer_rating']=[features.get(day+'|'+ids.get((race,int(no)),''),np.nan) for day,race,no in zip(d.date,d.race_key,d.horse_number)]
 d['season']=pd.to_datetime(d.date).dt.year-(pd.to_datetime(d.date).dt.month<8).astype(int)
 records=[]; folds={}
 d['quarter']=pd.to_datetime(d.date).dt.to_period('Q')
 quarters=sorted(d.quarter.unique())
 for quarter in quarters[1:]:
  train=d[d.quarter<quarter].reset_index(drop=True); test=d[d.quarter==quarter].reset_index(drop=True)
  t=float(train_cl(train.engine_score.to_numpy()[:,None],train,l2=0,positive=True)[0])
  a,b=transform(train[['peer_rating']],test[['peer_rating']]); beta=fit_offset(a,train,train.engine_score.to_numpy()*t)
  base=test.engine_score.to_numpy()*t; candidate=base+b@beta
  folds[str(quarter)]={'train_races':int(train.race_key.nunique()),'test_races':int(test.race_key.nunique()),'beta_standardized':beta.tolist(),'temperature_inverse':t}
  for race,g in test.groupby('race_key',sort=False):
   i=g.index.to_numpy(); y=(g.finish_pos.to_numpy()<=3).astype(int)
   p=ptop3(base[i]); q=ptop3(candidate[i]); loss=lambda z: -(y*np.log(z)+(1-y)*np.log1p(-z))
   records.append({'date':g.date.iloc[0],'race':race,'n':len(g),'available':int(g.peer_rating.notna().sum()),'loss_e':float(loss(p).sum()),'loss_new':float(loss(q).sum())})
  print('finished',quarter,flush=True)
 df=pd.DataFrame(records); rng=np.random.default_rng(20261208)
 def summarize(frame):
  days=frame.groupby('date')[['loss_e','loss_new','n']].sum(); mat=days.to_numpy(); ix=rng.integers(0,len(mat),size=(1000,len(mat))); boot=mat[ix].sum(axis=1); delta=(boot[:,1]-boot[:,0])/boot[:,2]
  return {'race_days':len(days),'races':len(frame),'runners':int(frame.n.sum()),'feature_runners':int(frame.available.sum()),'E_logloss':float(frame.loss_e.sum()/frame.n.sum()),'candidate_logloss':float(frame.loss_new.sum()/frame.n.sum()),'delta':float((frame.loss_new-frame.loss_e).sum()/frame.n.sum()),'delta_ci95':np.quantile(delta,[.025,.975]).tolist()}
 result={'cutoff_exclusive':'2024-08-01','folds':folds,'all':summarize(df),'trigger_races':summarize(df[df.available>0]),'season':{str(s):summarize(df[df.date.str[:4].astype(int)-(df.date.str[5:7].astype(int)<8)==s]) for s in range(2020,2024)}}
 (HERE/'hkjc_02_results.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n');print(json.dumps(result,indent=2))
if __name__=='__main__': main()
