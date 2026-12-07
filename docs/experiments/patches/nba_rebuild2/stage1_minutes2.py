#!/usr/bin/env python3
"""Dev-only pregame minutes experiments; never opens holdout or future data."""
from collections import defaultdict, deque
from pathlib import Path
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, HistGradientBoostingClassifier
import history_0b as h
import stage1 as s

OUT=Path('/private/tmp/nba-hist/stage1_minutes2')
CUTOFF=pd.Timestamp('2026-06-10')
EXTRA=['last_starter','rest','b2b','missing_same','missing_other','position_known','return_game','elo_diff']
GROUPS={'b':['last_starter'],'c':['rest','b2b'],'d':['missing_same','missing_other','position_known'],'e':['return_game'],'f':['elo_diff']}

def build(f, positions=None):
    """All state updates occur after the entire date; caller passes unquarantined rows."""
    f=f.copy(); f['date']=pd.to_datetime(f.date)
    if f.date.max()>CUTOFF: raise ValueError('outside permitted dev data')
    if positions is not None: f=f.merge(positions,on=['game_id','team_id','athlete_id'],how='left',validate='one_to_one')
    else: f['position']=None
    f=f.sort_values(['date','game_id','team_id','athlete_id']).reset_index(drop=True)
    ph=defaultdict(lambda:deque(maxlen=10)); season_hist=defaultdict(list); starter={}; pos={}; teamdate={}; prev_missing={}; elo=defaultdict(lambda:1500.); streak=defaultdict(int); returned=defaultdict(int)
    records=[]
    for date, day in f.groupby('date',sort=True):
        for row in day.itertuples():
            pid=row.athlete_id; team=row.team_id; hist=ph[pid]; vals=np.array(hist,dtype=float)
            recent=np.average(vals,weights=.8**np.arange(len(vals)-1,-1,-1)) if len(vals) else np.nan
            sh=season_hist[(pid,row.season)]; seasonal=np.mean(sh) if sh else recent
            # 5 pseudo-games of prior-ten exponential mean.
            a=(len(sh)*seasonal+5*recent)/(len(sh)+5) if len(vals) else np.nan
            p=pos.get(pid); missing=prev_missing.get(team,[])
            same=sum(m for q,m,pp in missing if q!=pid and p is not None and pp==p)
            other=sum(m for q,m,pp in missing if q!=pid and (p is None or pp!=p))
            r=1 if streak[(team,pid)]>=2 else (returned[(team,pid)]+1 if 0<returned[(team,pid)]<3 else 0)
            records.append((row.Index,a,starter.get(pid,np.nan),min(max(float(row.pre_rest_days),0),30) if pd.notna(row.pre_rest_days) else np.nan,int((date-teamdate[team]).days==1) if team in teamdate else np.nan,same,other,int(p is not None),r,elo[team]-elo[row.opponent_team_id]))
        # Update after generating every same-day feature. Games with same-day duplicates are not sequenced.
        for row in day.itertuples():
            pid=row.athlete_id; key=(row.team_id,pid)
            if row.did_not_play: streak[key]+=1; returned[key]=0
            elif pd.notna(row.MIN) and row.MIN>0:
                if streak[key]>=2: returned[key]=1
                elif returned[key]>0: returned[key]+=1
                streak[key]=0; ph[pid].append(row.MIN); season_hist[(pid,row.season)].append(row.MIN)
                if pd.notna(row.starter): starter[pid]=float(str(row.starter).lower() in ('true','1'))
            if pd.notna(row.position) and str(row.position).strip(): pos[pid]=str(row.position)
        for (team,game),g in day.groupby(['team_id','game_id']):
            teamdate[team]=date
            prev_missing[team]=[(r.athlete_id,float(r.pre_MIN) if pd.notna(r.pre_MIN) else 0.,pos.get(r.athlete_id)) for r in g.itertuples() if r.did_not_play]
        # Team game scores are historical only, updated after every game that date.
        for game,g in day.groupby('game_id'):
            scores=g.groupby('team_id').PTS.sum(min_count=1)
            if len(scores)!=2 or scores.isna().any(): continue
            t1,t2=scores.index; expected=1/(1+10**((elo[t2]-elo[t1])/400)); actual=float(scores[t1]>scores[t2]); delta=20*(actual-expected)
            elo[t1]+=delta; elo[t2]-=delta
    cols=['idx','a']+EXTRA
    return f.join(pd.DataFrame(records,columns=cols).set_index('idx'))

def positions():
    out=[]
    for y in range(2022,2026):
        x=pd.read_csv(h.ROOT/f'hoopr/player_box_{y}.csv.gz',usecols=['game_id','team_id','athlete_id','athlete_position_abbreviation'])
        out.append(x.rename(columns={'athlete_position_abbreviation':'position'}))
    return pd.concat(out).drop_duplicates(['game_id','team_id','athlete_id'],keep=False)

def model(features,loss='absolute_error',quantile=None):
    return HistGradientBoostingRegressor(loss=loss,quantile=quantile,max_iter=100,max_leaf_nodes=15,min_samples_leaf=80,l2_regularization=5,random_state=17)

def predictions(tr,te,features):
    m=model(features);m.fit(tr[features],tr.MIN);return np.clip(m.predict(te[features]),0,53)

def main():
    OUT.mkdir(exist_ok=True,parents=True)
    f=s.build(s.source()); f=build(f,positions()); f=f[(~f.did_not_play)&(f.MIN>0)&f.a.notna()&f.pre_MIN.notna()].copy()
    # Common eligibility for PTS and 3PM to make every comparison paired.
    f=f[f[['PTS','pre_PTS','structural','pre_FG3A_rate','pre_FG3M','pre_FG3A']].notna().all(axis=1)].copy()
    summary=[]; downstream=[]; distribution=[]; allpred=[]
    for season in [2025,2026]:
        tr=f[f.season==season-1].copy();te=f[f.season==season].copy(); earlier=f[f.season==season-2].copy()
        variants={'a':['a']}|{k:['a']+v for k,v in GROUPS.items()}|{'combined':['a']+EXTRA}
        pred={'baseline':te.pre_MIN.to_numpy()}
        for name,features in variants.items(): pred[name]=predictions(tr,te,features)
        z=te[['date']].copy(); z['base_error']=abs(te.MIN-pred['baseline']); z['a_error']=abs(te.MIN-pred['a'])
        for name in variants:
            z[name]=abs(te.MIN-pred[name]);z[name+'_diff']=z[name]-z['a_error'];z[name+'_vs_baseline']=z[name]-z.base_error
        for name in variants:
            vals=s.bootstrap(z,[name,name+'_diff',name+'_vs_baseline'])
            summary.append([season,name,len(te),*vals[name],*vals[name+'_diff'],*vals[name+'_vs_baseline']])
        features=variants['combined']; xtr=tr[features]; xte=te[features]
        clf=HistGradientBoostingClassifier(max_iter=100,max_leaf_nodes=15,min_samples_leaf=80,l2_regularization=5,random_state=17).fit(xtr,(tr.MIN<10).astype(int))
        p=clf.predict_proba(xte)[:,1];distribution.append([season,'P(min<10)',len(te),p.mean(),(te.MIN<10).mean()])
        for q in [.1,.25,.5,.75,.9]:
            qm=model(features,'quantile',q).fit(xtr,tr.MIN); qp=qm.predict(xte);distribution.append([season,f'quantile_{q}',len(te),q,(te.MIN<=qp).mean()])
        # Previous-season out-of-sample minute predictions train each downstream model.
        train_new=predictions(earlier,tr,features);test_new=pred['combined']
        for stat in ['PTS','3PM']:
            def replace(frame,mins):
                frame=frame.copy(); ratio=mins/frame.pre_MIN
                frame['structural']=frame.structural*ratio;frame['pre_MIN']=mins
                return frame
            train_new_f=replace(tr,train_new); test_new_f=replace(te,test_new)
            if stat=='PTS':
                old=h.predict(te,'B',h.fit(tr,'B'));new=h.predict(test_new_f,'B',h.fit(train_new_f,'B'));lines=[10.5,15.5,20.5,25.5];prefix='logloss_'
            else:
                old=s.three_mixture(tr,te);new=s.three_mixture(train_new_f,test_new_f);lines=s.LINES['3PM'];prefix='ll'
            d=te[['date']].copy()
            for line in lines:d[str(line)]=new[prefix+str(line)]-old[prefix+str(line)]
            for line,v in s.bootstrap(d,[str(x) for x in lines]).items():downstream.append([season,stat,line,len(te),*v])
        out=te[['season','date','game_id','team_id','athlete_id','MIN']].copy()
        for name,v in pred.items():out[name]=v
        out['p_under10']=p;allpred.append(out)
    pd.DataFrame(summary,columns=['season','variant','n','mae','mae_low','mae_high','diff_a','diff_a_low','diff_a_high','diff_base','diff_base_low','diff_base_high']).to_csv(OUT/'ablation.csv',index=False)
    pd.DataFrame(distribution,columns=['season','metric','n','predicted_or_nominal','observed']).to_csv(OUT/'distribution.csv',index=False)
    pd.DataFrame(downstream,columns=['season','stat','line','n','diff','low','high']).to_csv(OUT/'downstream.csv',index=False)
    result=pd.concat(allpred); result.to_csv(OUT/'predictions.csv.gz',index=False)
    result['bin']=(result.p_under10*10).astype(int).clip(0,9); result['observed']=(result.MIN<10).astype(int)
    result.groupby(['season','bin']).agg(n=('MIN','size'),pred=('p_under10','mean'),observed=('observed','mean')).reset_index().to_csv(OUT/'under10_calibration.csv',index=False)
    print('output',OUT,flush=True)
if __name__=='__main__':main()
