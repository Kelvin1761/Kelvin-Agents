#!/usr/bin/env python3
"""Preregistered NBA B2B eastward travel: one coefficient; dev-only."""
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import numpy as np
import pandas as pd
from scipy.optimize import minimize_scalar
from scipy.special import gammaln
from scipy.stats import nbinom

DATA = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-hist-hoopr/stage0b_r2')
OUT = Path(__file__).resolve().parent
ZONES = {1:'America/New_York',2:'America/New_York',3:'America/Chicago',4:'America/Chicago',5:'America/New_York',6:'America/Chicago',7:'America/Denver',8:'America/New_York',9:'America/Los_Angeles',10:'America/Chicago',11:'America/Indiana/Indianapolis',12:'America/Los_Angeles',13:'America/Los_Angeles',14:'America/New_York',15:'America/Chicago',16:'America/Chicago',17:'America/New_York',18:'America/New_York',19:'America/New_York',20:'America/New_York',21:'America/Phoenix',22:'America/Los_Angeles',23:'America/Los_Angeles',24:'America/Chicago',25:'America/Chicago',26:'America/Denver',27:'America/New_York',28:'America/Toronto',29:'America/Chicago',30:'America/New_York'}
LINES = (10.5,15.5,20.5,25.5)
KEY = ['season','date','game_id','team_id','athlete_id']

def schedule(p):
    cols=['season','date','game_id','team_id','opponent_team_id','home_away']
    g=p[cols].drop_duplicates().copy()
    g['date']=pd.to_datetime(g.date)
    # Multiple distinct records for a team game/date are ambiguous, not an arbitrary choice.
    g['bad']=g.duplicated(['team_id','game_id'],keep=False)|g.duplicated(['team_id','date'],keep=False)
    g['valid']=~g.bad & g.team_id.isin(ZONES) & g.opponent_team_id.isin(ZONES) & g.home_away.isin(['home','away'])
    g['venue']=np.where(g.home_away.eq('home'),g.team_id,g.opponent_team_id)
    g=g.sort_values(['team_id','date','game_id']).reset_index(drop=True)
    g['prior_date']=g.groupby('team_id').date.shift()
    g['prior_venue']=g.groupby('team_id').venue.shift()
    g['prior_valid']=g.groupby('team_id').valid.shift().fillna(False).astype(bool)
    g['x']=np.nan
    # A first observed game cannot establish whether the preceding day was missing.
    known=g.valid & g.prior_date.notna() & g.prior_valid
    g.loc[known,'x']=0.
    trigger=known & g.home_away.eq('away') & ((g.date-g.prior_date).dt.days==1)
    def offset(team,date):
        return date.to_pydatetime().replace(hour=12,tzinfo=ZoneInfo(ZONES[int(team)])).utcoffset().total_seconds()/3600
    for i in g.index[trigger]:
        east=offset(g.at[i,'venue'],g.at[i,'date'])-offset(g.at[i,'prior_venue'],g.at[i,'prior_date'])
        if east != int(east) or east > 3: raise ValueError(f'invalid timezone difference {east}')
        g.at[i,'x']=max(0,int(east))
    return g

def nll(y,mu,logr):
    mu=np.maximum(mu,.05); r=np.exp(logr)
    return -(gammaln(y+r)-gammaln(r)-gammaln(y+1)+r*np.log(r/(r+mu))+y*np.log(mu/(r+mu)))

def bootstrap(d,cols,n=10000):
    daily=d.groupby('date')[cols].agg(['sum','count']); rng=np.random.default_rng(8)
    ix=rng.integers(0,len(daily),size=(n,len(daily))); out={}
    for c in cols:
        s=daily[(c,'sum')].to_numpy(); k=daily[(c,'count')].to_numpy()
        v=s[ix].sum(axis=1)/k[ix].sum(axis=1)
        out[c]=(float(d[c].mean()),*np.quantile(v,[.025,.975]))
    return out

def fit(d):
    if not (d.x>0).any(): raise ValueError('no training triggers')
    r=minimize_scalar(lambda b: nll(d.actual_pts,d.predicted_mean*np.exp(b*d.x),d.logr).mean(),bounds=(-1,1),method='bounded',options={'xatol':1e-12})
    if not r.success or abs(r.x)>0.999: raise ValueError('fit failed or hit boundary')
    return float(r.x)

def evaluate(d,b):
    d=d.copy(); mu=d.predicted_mean.to_numpy(); adj=mu*np.exp(b*d.x.to_numpy()); y=d.actual_pts.to_numpy(); r=np.exp(d.logr.to_numpy())
    if not np.allclose(nll(y,mu,d.logr),d.nll,atol=1e-8): raise ValueError('B baseline NLL does not reproduce')
    d['nll_diff']=nll(y,adj,d.logr)-d.nll
    for line in LINES:
        p=np.clip(nbinom.sf(int(line),r,r/(r+adj)),1e-12,1-1e-12); obs=(y>line).astype(float)
        d[f'over_{line}_diff']=-(obs*np.log(p)+(1-obs)*np.log1p(-p))-d[f'logloss_{line}']
    d['minutes_mae_diff']=abs(d.MIN-d.pre_MIN*np.exp(b*d.x))-abs(d.MIN-d.pre_MIN)
    return d

def main():
    p=pd.read_csv(DATA/'player_games.csv.gz',parse_dates=['date'])
    if p.date.max()>pd.Timestamp('2026-11-29'): raise ValueError('source outside allowed date')
    p=p[p.season<=2025]; g=schedule(p)
    pred=pd.read_csv(DATA/'predictions.csv.gz',parse_dates=['date'])
    if pred.date.max()>pd.Timestamp('2026-11-29'): raise ValueError('prediction outside allowed date')
    pred=pred[(pred.season<=2025)&(pred.variant=='B')].copy()
    f=pd.read_csv(DATA/'features.csv.gz',parse_dates=['date'],usecols=KEY+['MIN','pre_MIN','FGM','FGA','FG3M','FG3A','FTM','FTA','pre_2PM_pct','pre_FG3M_pct','pre_FTM_pct'])
    if f.date.max()>pd.Timestamp('2026-11-29'): raise ValueError('features outside allowed date')
    f=f[f.season<=2025]
    # Ambiguous schedule rows cannot multiply observations.
    gg=g.loc[~g.duplicated(['team_id','game_id'],keep=False),['team_id','game_id','x']]
    d=pred.merge(gg,on=['team_id','game_id'],how='left',validate='many_to_one').merge(f,on=KEY,validate='one_to_one')
    pars=json.loads((DATA/'inventory.json').read_text())['fit_parameters']
    d['logr']=d.season.map({s:pars[f'{s}_B'][-1] for s in (2023,2024,2025)})
    rows=[]; shoots=[]; detail=[]; fits={}; coverage=[]
    for s in (2023,2024,2025):
        z=d[d.season.eq(s)]; sg=g[g.season.eq(s)]; coverage.append({'season':s,'player_rows':len(z),'missing_player_rows':int(z.x.isna().sum()),'trigger_player_rows':int(z.x.gt(0).sum()),'team_games':len(sg),'missing_team_games':int(sg.x.isna().sum()),'trigger_team_games':int(sg.x.gt(0).sum()),'all_game_days':int(sg.date.nunique()),'trigger_days':int(sg.loc[sg.x.gt(0),'date'].nunique())})
    for test in (2024,2025):
        tr=d[(d.season==test-1)&d.x.notna()]; te=d[(d.season==test)&d.x.notna()]
        b=fit(tr); fits[str(test)]={'train_season':test-1,'beta':b,'training_rows':len(tr),'training_trigger_rows':int(tr.x.gt(0).sum())}
        q=evaluate(te,b); detail.append(q)
        for name,z in [('all',q),('trigger',q[q.x>0])]:
            cols=['nll_diff']+[f'over_{line}_diff' for line in LINES]+['minutes_mae_diff']
            for metric,(v,lo,hi) in bootstrap(z,cols).items():rows.append({'season':test,'group':name,'metric':metric,'difference':v,'ci_low':lo,'ci_high':hi,'n':len(z),'days':z.date.nunique()})
        z=q[q.x>0].copy()
        for label,made,att,pct in [('2P','FGM','FGA','pre_2PM_pct'),('3P','FG3M','FG3A','pre_FG3M_pct'),('FT','FTM','FTA','pre_FTM_pct')]:
            makes=z[made].to_numpy()-(z.FG3M.to_numpy() if label=='2P' else 0); attempts=z[att].to_numpy()-(z.FG3A.to_numpy() if label=='2P' else 0)
            good=np.isfinite(makes)&np.isfinite(attempts)&np.isfinite(z[pct])&(attempts>=0)&(makes>=0)&(makes<=attempts)
            zz=z.loc[good,['date']].copy(); zz['attempts']=attempts[good]; zz['makes']=makes[good]; zz['expected']=attempts[good]*z.loc[good,pct].to_numpy()
            day=zz.groupby('date')[['attempts','makes','expected']].sum(); a=day.attempts.to_numpy(); m=day.makes.to_numpy(); e=day.expected.to_numpy(); rng=np.random.default_rng(8); ix=rng.integers(0,len(day),size=(10000,len(day))); diff=(m[ix].sum(axis=1)-e[ix].sum(axis=1))/a[ix].sum(axis=1)
            shoots.append({'season':test,'type':label,'attempts':a.sum(),'makes':m.sum(),'observed_rate':m.sum()/a.sum(),'expected_rate':e.sum()/a.sum(),'difference':(m.sum()-e.sum())/a.sum(),'ci_low':np.quantile(diff,.025),'ci_high':np.quantile(diff,.975),'excluded_rows':int((~good).sum())})
    pd.DataFrame(rows).to_csv(OUT/'paired.csv',index=False); pd.DataFrame(shoots).to_csv(OUT/'shooting.csv',index=False); pd.DataFrame(coverage).to_csv(OUT/'coverage.csv',index=False)
    (OUT/'fits.json').write_text(json.dumps(fits,indent=2)+'\n')
    print(pd.DataFrame(coverage).to_string(index=False)); print(json.dumps(fits,indent=2)); print(pd.DataFrame(rows).to_string(index=False)); print(pd.DataFrame(shoots).to_string(index=False))
if __name__=='__main__': main()
