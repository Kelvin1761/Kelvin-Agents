#!/usr/bin/env python3
"""Offline ESPN hoopR/cache exploratory walk-forward; never accesses holdout."""
from pathlib import Path
import json
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import gammaln
from scipy.stats import nbinom

ROOT = Path('/private/tmp/nba-hist')
OUT = ROOT / 'stage0b_r2'
COLS = {'athlete_display_name':'name','game_date':'date','minutes':'MIN','points':'PTS','field_goals_made':'FGM','field_goals_attempted':'FGA','three_point_field_goals_made':'FG3M','three_point_field_goals_attempted':'FG3A','free_throws_made':'FTM','free_throws_attempted':'FTA','offensive_rebounds':'OREB','defensive_rebounds':'DREB','turnovers':'TOV'}
STATS=['MIN','PTS','FGM','FGA','FG3M','FG3A','FTM','FTA','OREB','DREB','TOV']
KEYS=['season','season_type','game_id','date','team_id','opponent_team_id','home_away','athlete_id','name','starter','did_not_play','reason']

def load():
    ps=[]; ts=[]
    for season in range(2022,2027):
        if season==2026:
            p=pd.read_csv(ROOT/'players_2026.csv.gz'); t=pd.read_csv(ROOT/'teams_2026.csv.gz')
        else:
            p=pd.read_csv(ROOT/f'hoopr/player_box_{season}.csv.gz').rename(columns=COLS)
            t=pd.read_csv(ROOT/f'hoopr/team_box_{season}.csv.gz').rename(columns=COLS|{'team_home_away':'home_away','team_score':'PTS'})
        ps.append(p.reindex(columns=KEYS+STATS)); ts.append(t.reindex(columns=[x for x in KEYS if x not in ['athlete_id','name','starter','did_not_play','reason']]+STATS))
    p=pd.concat(ps,ignore_index=True); t=pd.concat(ts,ignore_index=True)
    for d in (p,t):
        d['date']=pd.to_datetime(d.date); d.drop(d[(~d.season_type.isin([2,3])) | (~d.team_id.between(1,30)) | (~d.opponent_team_id.between(1,30)) | (d.date>'2026-11-29')].index,inplace=True)
    for d in (p,t):
        for c in STATS: d[c]=pd.to_numeric(d[c],errors='coerce')
    p['did_not_play']=p.did_not_play.astype(str).str.lower().isin(['true','1'])
    # Isolate entire games with missing identities, duplicates, missing minutes or player/team totals mismatch.
    invalid=set(p.loc[p.athlete_id.isna() | p.team_id.isna() | p.game_id.isna(),'game_id'].dropna())
    invalid |= set(p.loc[p.duplicated(['game_id','team_id','athlete_id'],keep=False),'game_id'])
    invalid |= set(p.loc[(~p.did_not_play)&p.MIN.isna(),'game_id'])
    sums=p.groupby(['game_id','team_id'],dropna=False).PTS.sum(min_count=1).rename('player_pts').reset_index()
    chk=t[['game_id','team_id','PTS']].merge(sums,on=['game_id','team_id'],how='outer',indicator=True)
    invalid |= set(chk.loc[(chk._merge!='both') | (chk.PTS!=chk.player_pts),'game_id'].dropna())
    p['quarantined']=p.game_id.isin(invalid)|p.game_id.isna(); t['quarantined']=t.game_id.isin(invalid)|t.game_id.isna()
    return p,t

def prior_mean(df, keys, cols, window=10):
    # Aggregate same-date rows before shift: no game on the same date can enter features.
    daily=df.groupby(keys+['date'],dropna=False)[cols].agg(['sum','count'])
    result=[]
    for col in cols:
        v=daily[col]; groups=[daily.index.get_level_values(k) for k in keys]
        ss=v['sum'].groupby(groups,sort=False).transform(lambda x:x.shift().rolling(window,min_periods=1).sum())
        cc=v['count'].groupby(groups,sort=False).transform(lambda x:x.shift().rolling(window,min_periods=1).sum())
        result.append((ss/cc).rename('pre_'+col))
    return pd.concat(result,axis=1).reset_index()

def features(p,t):
    p=p[~p.quarantined].copy(); t=t[~t.quarantined].copy()
    played=p[(~p.did_not_play)&(p.MIN>0)].copy()
    for c in ['FGM','FGA','FG3M','FG3A','FTM','FTA']:
        played[c]=played[c].clip(lower=0)
    played['2PA']=played.FGA-played.FG3A; played['2PM']=played.FGM-played.FG3M
    if ((played['2PA']<0)|(played['2PM']<0)|(played['2PM']>played['2PA'])|(played.FG3M>played.FG3A)|(played.FTM>played.FTA)).any(): raise ValueError('invalid shooting box')
    for c in ['2PA','FG3A','FTA']: played[c+'_rate']=played[c]/played.MIN
    pc=['MIN','PTS','2PA_rate','FG3A_rate','FTA_rate','2PM','2PA','FG3M','FG3A','FTM','FTA']
    hist=prior_mean(played,['athlete_id'],pc)
    p=p.merge(hist,on=['athlete_id','date'],how='left')
    # DNPs lack a played date in hist: calculate their prior via a union of played and target dates.
    # merge_asof is strictly earlier, by player; histories below use preceding game-day snapshots.
    dates=p[['athlete_id','date']].drop_duplicates().sort_values('date')
    daily=played.groupby(['athlete_id','date'])[pc].mean().reset_index().sort_values('date')
    rolling=daily.copy()
    rolling[pc]=daily.groupby('athlete_id',sort=False)[pc].transform(lambda x:x.rolling(10,min_periods=1).mean())
    for col in ['2PM','2PA','FG3M','FG3A','FTM','FTA']:
        rolling[col]=daily.groupby('athlete_id',sort=False)[col].transform(lambda x:x.rolling(10,min_periods=1).sum())
    rolling=rolling.rename(columns={c:'pre_'+c for c in pc})
    prior=pd.merge_asof(dates,rolling.sort_values('date'),on='date',by='athlete_id',allow_exact_matches=False,direction='backward')
    p=p.drop(columns=['pre_'+c for c in pc]).merge(prior,on=['athlete_id','date'],how='left')
    last=pd.merge_asof(dates,daily[['athlete_id','date']].rename(columns={'date':'last_date'}).sort_values('last_date'),left_on='date',right_on='last_date',by='athlete_id',allow_exact_matches=False,direction='backward')
    last['pre_rest_days']=(last.date-last.last_date).dt.days-1
    p=p.merge(last[['athlete_id','date','pre_rest_days']],on=['athlete_id','date'],how='left')
    p['oracle_missing_minutes']=p.pre_MIN.where(p.did_not_play,0).fillna(0)
    p['oracle_team_missing_minutes']=p.groupby(['game_id','team_id']).oracle_missing_minutes.transform('sum')
    # Opponent game logs: opponent's scored points and possessions approximation, lagged by date.
    opp=t[['game_id','team_id','PTS','FGA','FTA','OREB','TOV']].rename(columns={'team_id':'opp_id','PTS':'allowed','FGA':'opp_fga','FTA':'opp_fta','OREB':'opp_oreb','TOV':'opp_tov'})
    z=t.merge(opp,left_on=['game_id','opponent_team_id'],right_on=['game_id','opp_id'],how='left')
    z['def_allowed']=z.allowed
    z['pace']=(z.FGA+.44*z.FTA-z.OREB+z.TOV+z.opp_fga+.44*z.opp_fta-z.opp_oreb+z.opp_tov)/2
    th=prior_mean(z,['team_id'],['def_allowed','pace'])
    p=p.merge(th.rename(columns={'team_id':'opponent_team_id'}),on=['opponent_team_id','date'],how='left')
    p['pre_home']=(p.home_away=='home').astype(int)
    for made,attempt,alpha,beta in [('2PM','2PA',52,48),('FG3M','FG3A',36,64),('FTM','FTA',78,22)]:
        p['pre_'+made+'_pct']=(p['pre_'+made]+alpha)/(p['pre_'+attempt]+alpha+beta)
    p['structural']=p.pre_MIN*(2*p.pre_2PA_rate*p.pre_2PM_pct+3*p.pre_FG3A_rate*p.pre_FG3M_pct+p.pre_FTA_rate*p.pre_FTM_pct)
    return p

def nll(y,mu,disp):
    mu=np.maximum(mu,0.05); r=np.exp(disp); return -(gammaln(y+r)-gammaln(r)-gammaln(y+1)+r*np.log(r/(r+mu))+y*np.log(mu/(r+mu)))

def design(d,variant):
    base=np.maximum(d.pre_PTS.to_numpy() if variant=='A' else d.structural.to_numpy(),.1)
    # Only C sees oracle information. Other as-of context is included in B/C.
    if variant=='A': x=np.ones((len(d),1))
    else:
        x=np.column_stack([np.ones(len(d)),d.pre_home-.5, (d.pre_rest_days.clip(0,14).fillna(3)-3)/10,(d.pre_def_allowed.fillna(110)-110)/20,(d.pre_pace.fillna(100)-100)/20])
        if variant=='C': x=np.column_stack([x,d.oracle_team_missing_minutes.clip(0,200)/100])
    return base,x

def fit(train,variant):
    base,x=design(train,variant); y=train.PTS.to_numpy(); k=x.shape[1]
    def obj(par): return nll(y,base*np.exp(np.clip(x@par[:k],-3,3)),par[-1]).mean()+.001*np.sum(par[1:k]**2)
    res=minimize(obj,np.r_[np.zeros(k),2.5],method='L-BFGS-B',bounds=[(-3,3)]*k+[(-3,8)])
    if not res.success: raise RuntimeError(str(res.message))
    return res.x

def predict(d,variant,par):
    base,x=design(d,variant); mu=base*np.exp(np.clip(x@par[:-1],-3,3)); r=np.exp(par[-1]); y=d.PTS.to_numpy()
    v={'predicted_mean':mu,'nll':nll(y,mu,par[-1]),'mae':abs(y-mu)}
    for line in [10.5,15.5,20.5,25.5]:
        prob=np.clip(nbinom.sf(int(line),r,r/(r+mu)),1e-12,1-1e-12); obs=(y>line).astype(float)
        v[f'prob_{line}']=prob; v[f'obs_{line}']=obs; v[f'logloss_{line}']=-(obs*np.log(prob)+(1-obs)*np.log1p(-prob))
    return pd.DataFrame(v,index=d.index)

def main():
    OUT.mkdir(exist_ok=True,parents=True); p,t=load(); p.to_csv(OUT/'player_games.csv.gz',index=False,compression='gzip'); f=features(p,t); f.to_csv(OUT/'features.csv.gz',index=False,compression='gzip')
    valid=(~f.did_not_play)&(f.MIN>0)&f.PTS.notna()&f.pre_PTS.notna()&f.structural.notna()
    f=f[valid].copy(); preds=[]; fits={}
    # One completed training season -> immediately following season. 2026 is supplementary only.
    for test in range(2023,2027):
        tr=f[f.season==test-1]; te=f[f.season==test]
        for variant in 'ABC':
            par=fit(tr,variant); fits[f'{test}_{variant}']=par.tolist(); q=predict(te,variant,par); q['date']=te.date; q['game_id']=te.game_id; q['team_id']=te.team_id; q['athlete_id']=te.athlete_id; q['actual_pts']=te.PTS; q['season']=test; q['variant']=variant; preds.append(q)
    pr=pd.concat(preds,ignore_index=True); pr.to_csv(OUT/'predictions.csv.gz',index=False,compression='gzip')
    metrics=[]; calibration=[]; rng=np.random.default_rng(20261208)
    for (season,variant),g in pr.groupby(['season','variant']):
        names=['nll','mae']+[f'logloss_{x}' for x in [10.5,15.5,20.5,25.5]]
        day=g.groupby('date')[names].agg(['sum','count']); n=len(day); idx=rng.integers(0,n,size=(1000,n))
        for name in names:
            sums=day[(name,'sum')].to_numpy(); counts=day[(name,'count')].to_numpy(); boot=sums[idx].sum(axis=1)/counts[idx].sum(axis=1)
            metrics.append(dict(season=int(season),variant=variant,metric=name,n=len(g),value=g[name].mean(),ci_low=np.quantile(boot,.025),ci_high=np.quantile(boot,.975)))
        for line in [10.5,15.5,20.5,25.5]:
            prob=g[f'prob_{line}']; bins=np.minimum((prob*10).astype(int),9)
            for b in range(10):
                sub=g[bins==b]; dates=g.date.drop_duplicates(); days=sub.groupby('date')[f'obs_{line}'].agg(['sum','count']).reindex(dates,fill_value=0); ix=rng.integers(0,len(days),size=(1000,len(days))); den=days['count'].to_numpy()[ix].sum(axis=1); num=days['sum'].to_numpy()[ix].sum(axis=1); vals=np.divide(num,den,out=np.full(len(den),np.nan),where=den>0); lo,hi=(np.nanquantile(vals,[.025,.975]) if np.isfinite(vals).any() else (np.nan,np.nan)); calibration.append(dict(season=int(season),variant=variant,line=line,bin=b,n=len(sub),pred=sub[f'prob_{line}'].mean(),observed=sub[f'obs_{line}'].mean(),ci_low=lo,ci_high=hi))
    pd.DataFrame(metrics).to_csv(OUT/'metrics.csv',index=False); pd.DataFrame(calibration).to_csv(OUT/'calibration.csv',index=False)
    inventory={'rows_by_season':p.groupby('season').size().to_dict(),'games_by_season':p.groupby('season').game_id.nunique().to_dict(),'missing_ids_by_season':p[p.athlete_id.isna()].groupby('season').size().to_dict(),'quarantined_games':p[p.quarantined].groupby('season').game_id.nunique().to_dict(),'dnp_rows':p[p.did_not_play].groupby('season').size().to_dict(),'evaluated_rows':f.groupby('season').size().to_dict(),'fit_parameters':fits}
    (OUT/'inventory.json').write_text(json.dumps(inventory,indent=2)); print(json.dumps(inventory,indent=2))
if __name__=='__main__': main()
