#!/usr/bin/env python3
"""Offline exploratory stage 1. Inputs must be restricted to the authorised dev period."""
from pathlib import Path
import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import gammaln
from scipy.stats import nbinom, betabinom
import history_0b as h

ROOT=Path('/private/tmp/nba-hist')
DATA=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-hist-hoopr/stage0b_r2')
OUT=ROOT/'stage1'
LINES={'REB':[4.5,6.5,8.5,10.5],'AST':[2.5,4.5,6.5,8.5],'3PM':[0.5,1.5,2.5,3.5],'STL':[0.5,1.5,2.5], 'BLK':[0.5,1.5,2.5]}

def bootstrap(d, cols, n=10000, seed=8):
    daily=d.groupby('date')[cols].agg(['sum','count']); rng=np.random.default_rng(seed)
    ix=rng.integers(0,len(daily),size=(n,len(daily))); out={}
    for col in cols:
        s=daily[(col,'sum')].to_numpy(); c=daily[(col,'count')].to_numpy()
        v=s[ix].sum(axis=1)/c[ix].sum(axis=1)
        out[col]=(float(d[col].mean()),*np.quantile(v,[.025,.975]))
    return out

def source():
    f=pd.read_csv(DATA/'features.csv.gz',parse_dates=['date'])
    if f.date.max()>pd.Timestamp('2026-06-10'): raise ValueError('features outside approved dev window')
    raw=[]
    for year in range(2022,2027):
        if year==2026:
            x=pd.read_csv(ROOT/'players_2026.csv.gz',usecols=['game_id','team_id','athlete_id','AST','STL','BLK','date'],parse_dates=['date'])
            if x.date.max()>pd.Timestamp('2026-06-10'): raise ValueError('2026 source outside approved dev window')
            x=x.drop(columns='date')
        else:
            x=pd.read_csv(ROOT/f'hoopr/player_box_{year}.csv.gz',usecols=['game_id','team_id','athlete_id','assists','steals','blocks']).rename(columns={'assists':'AST','steals':'STL','blocks':'BLK'})
        raw.append(x)
    x=pd.concat(raw,ignore_index=True).drop_duplicates(['game_id','team_id','athlete_id'],keep=False)
    return f.merge(x,on=['game_id','team_id','athlete_id'],how='left',validate='one_to_one')

def build(f):
    f=f.copy(); f['date']=pd.to_datetime(f.date)
    # Prior team game box DNPs, not this game's roster. Earlier dates only.
    tm=f.groupby(['team_id','game_id','date'],as_index=False).agg(missing=('oracle_missing_minutes','sum'))
    tm=tm.sort_values(['team_id','date','game_id']); tm['proxy']=tm.groupby('team_id').missing.shift(1).fillna(0); tm['previous_game']=tm.groupby('team_id').game_id.shift(1)
    # Same-date games cannot use one another.
    same=tm.duplicated(['team_id','date'],keep=False); tm.loc[same,'proxy']=np.nan
    f=f.merge(tm[['team_id','game_id','proxy','previous_game']],on=['team_id','game_id'],validate='many_to_one')
    # Condition on target playing: never count that player's own previous DNP as a missing teammate.
    last=f[['team_id','game_id','athlete_id','oracle_missing_minutes']].rename(columns={'game_id':'previous_game','oracle_missing_minutes':'own_previous_missing'})
    f=f.merge(last,on=['team_id','previous_game','athlete_id'],how='left',validate='many_to_one')
    f['proxy']=(f['proxy']-f['own_previous_missing'].fillna(0)).clip(lower=0)
    played=f[(~f.did_not_play)&(f.MIN>0)].copy()
    stats=['OREB','DREB','AST','STL','BLK','FG3M','FG3A','FGM','FGA','FTA','TOV','MIN']
    totals=played.groupby(['game_id','team_id'])[stats].sum(min_count=1).reset_index()
    opp=totals.rename(columns={c:'opp_'+c for c in stats}).rename(columns={'team_id':'opponent_team_id'})
    tt=totals.merge(f[['game_id','team_id','opponent_team_id','date']].drop_duplicates(),on=['game_id','team_id'],validate='one_to_one').merge(opp,on=['game_id','opponent_team_id'],validate='many_to_one')
    # Observable box-score proxies, not all reboundable misses (e.g. team rebounds/last FT absent).
    tt['oreb_opp']=(tt.FGA-tt.FGM).clip(lower=1)
    tt['dreb_opp']=(tt.opp_FGA-tt.opp_FGM).clip(lower=1)
    tt['ast_opp']=tt.FGM.clip(lower=1)
    tt['stl_opp']=tt.opp_TOV.clip(lower=1)
    tt['blk_opp']=tt.opp_FGA.clip(lower=1)
    op=['oreb_opp','dreb_opp','ast_opp','stl_opp','blk_opp']
    th=h.prior_mean(tt,['team_id'],op)
    played=played.merge(tt[['game_id','team_id']+op],on=['game_id','team_id'],validate='many_to_one')
    played['REB']=played.OREB+played.DREB
    # Use each player's past rate per minute per team opportunity; AST excludes own made shots.
    played['ast_opp']=(played.ast_opp-played.FGM).clip(lower=1)
    for stat,oppcol in [('OREB','oreb_opp'),('DREB','dreb_opp'),('AST','ast_opp'),('STL','stl_opp'),('BLK','blk_opp')]:
        played['rate_'+stat]=played[stat]/played.MIN/played[oppcol]
    played['3PM']=played.FG3M
    for stat in ['REB','AST','STL','BLK','3PM']: played['base_rate_'+stat]=played[stat]/played.MIN
    cols=['base_rate_'+x for x in ['REB','AST','STL','BLK','3PM']]+['rate_'+x for x in ['OREB','DREB','AST','STL','BLK']]
    ph=h.prior_mean(played,['athlete_id'],cols)
    f=f.merge(ph,on=['athlete_id','date'],how='left',validate='many_to_one').merge(th,on=['team_id','date'],how='left',validate='many_to_one')
    f['REB']=f.OREB+f.DREB
    for stat in ['OREB','DREB','AST','STL','BLK']:
        oc={'OREB':'oreb_opp','DREB':'dreb_opp','AST':'ast_opp','STL':'stl_opp','BLK':'blk_opp'}[stat]
        # Approximate teammate made shots using pre-player made FG derived from shooting histories.
        opportunity=f['pre_'+oc]
        if stat=='AST': opportunity=(opportunity-(f.pre_2PM+f.pre_FG3M)/10).clip(lower=1)
        f['struct_'+stat]=f.pre_MIN*f['pre_rate_'+stat]*opportunity
    f['struct_REB']=f.struct_OREB+f.struct_DREB
    # 3PA from prior attempts/minute and 3P% beta posterior already computed in stage 0b.
    f['struct_3PM']=f.pre_MIN*f.pre_FG3A_rate*f.pre_FG3M_pct
    f['3PM']=f.FG3M
    for stat in ['REB','AST','STL','BLK','3PM']: f['pre_'+stat]=f.pre_MIN*f['pre_base_rate_'+stat]
    return f

def three_mixture(tr,te):
    # NB attempts, then beta-binomial makes conditional on attempts; no realised attempts in prediction.
    base=np.maximum(tr.pre_MIN.to_numpy()*tr.pre_FG3A_rate.to_numpy(),.01)
    res=minimize(lambda p: np.mean(h.nll(tr.FG3A.to_numpy(),base*np.exp(p[0]),p[1])),[0,2],method='L-BFGS-B',bounds=[(-3,3),(-3,8)])
    if not res.success: raise RuntimeError(res.message)
    lam=np.maximum(te.pre_MIN.to_numpy()*te.pre_FG3A_rate.to_numpy(),.01)*np.exp(res.x[0]); r=np.exp(res.x[1]); y=te['3PM'].to_numpy().astype(int)
    alpha=te.pre_FG3M.to_numpy()+36; beta=te.pre_FG3A.to_numpy()-te.pre_FG3M.to_numpy()+64
    if (beta<=0).any(): raise ValueError('invalid beta posterior')
    # n=0..100; fail rather than silently ignore material attempt mass.
    if np.max(nbinom.sf(100,r,r/(r+lam)))>1e-6: raise ValueError('attempt truncation too small')
    mass=np.zeros(len(te)); tails={line:np.zeros(len(te)) for line in LINES['3PM']}
    for n in range(101):
        w=nbinom.pmf(n,r,r/(r+lam))
        mass+=w*betabinom.pmf(y,n,alpha,beta)
        cdf=np.zeros(len(te))
        for k in range(4):
            if k<=n: cdf+=betabinom.pmf(k,n,alpha,beta)
            tails[k+.5]+=w*np.maximum(0.,1.-cdf)
    mean=lam*alpha/(alpha+beta); out={'mu':mean,'nll':-np.log(np.maximum(mass,1e-12)),'mae':abs(y-mean)}
    for line,prob in tails.items():
        prob=np.clip(prob,1e-10,1-1e-10); obs=(y>line).astype(float)
        out[f'p{line}']=prob;out[f'o{line}']=obs;out[f'll{line}']=-(obs*np.log(prob)+(1-obs)*np.log1p(-prob))
    return pd.DataFrame(out,index=te.index)

def fit_predict(tr,te,stat,variant):
    if stat=='3PM' and variant=='B': return three_mixture(tr,te)
    basecol=('pre_' if variant=='A' else 'struct_')+stat
    base=np.maximum(tr[basecol].to_numpy(),.01); y=tr[stat].to_numpy()
    def obj(p): return np.mean(h.nll(y,base*np.exp(p[0]),p[1]))
    res=minimize(obj,[0,2],method='L-BFGS-B',bounds=[(-3,3),(-3,8)])
    if not res.success: raise RuntimeError(res.message)
    mu=np.maximum(te[basecol].to_numpy(),.01)*np.exp(res.x[0]); y=te[stat].to_numpy(); r=np.exp(res.x[1]); out={'mu':mu,'nll':h.nll(y,mu,res.x[1]),'mae':abs(y-mu)}
    for line in LINES[stat]:
        prob=np.clip(nbinom.sf(int(line),r,r/(r+mu)),1e-10,1-1e-10); obs=(y>line).astype(float)
        out[f'p{line}']=prob; out[f'o{line}']=obs; out[f'll{line}']=-(obs*np.log(prob)+(1-obs)*np.log1p(-prob))
    return pd.DataFrame(out,index=te.index)

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    pts=pd.read_csv(DATA/'predictions.csv.gz',parse_dates=['date']); result=[]
    if pts.date.max()>pd.Timestamp('2026-06-10'): raise ValueError('predictions outside approved dev window')
    key=['season','date','game_id','team_id','athlete_id']
    for (season,variant),g in pts.groupby(['season','variant']):
        if season not in [2025,2026] or variant not in ['B','C']: continue
        a=pts[(pts.season==season)&(pts.variant==('A' if variant=='B' else 'B'))]
        z=g.merge(a,on=key,suffixes=('','_base'),validate='one_to_one')
        names=['nll','mae']+[f'logloss_{x}' for x in [10.5,15.5,20.5,25.5]]
        for c in names:z[c+'_diff']=z[c]-z[c+'_base']
        for c,v in bootstrap(z,[c+'_diff' for c in names]).items():result.append([season,'PTS',variant+'-base',c,*v,len(z)])
    f=build(source()); f=f[(~f.did_not_play)&(f.MIN>0)].copy()
    # Fit oracle and previous-game proxy separately on exactly the same train/test rows.
    proxy_predictions=[]
    for season in [2025,2026]:
        good=f[['PTS','pre_PTS','structural','proxy','oracle_team_missing_minutes']].notna().all(axis=1)
        tr=f[(f.season==season-1)&good].copy(); te=f[(f.season==season)&good].copy()
        par_o=h.fit(tr,'C'); qo=h.predict(te,'C',par_o)
        tr['oracle_team_missing_minutes']=tr['proxy']; tp=te.copy(); tp['oracle_team_missing_minutes']=tp['proxy']
        par_p=h.fit(tr,'C'); qp=h.predict(tp,'C',par_p)
        qb=h.predict(te,'B',h.fit(tr,'B'))
        for model,q in [('B',qb),('proxy',qp),('oracle',qo)]:
            v=te[['date','game_id','team_id','athlete_id','PTS']].copy(); v['season']=season; v['model']=model
            for c in q: v[c]=q[c]
            proxy_predictions.append(v)
        for label,left,right in [('proxy-B',qp,qb),('oracle-proxy',qo,qp)]:
            z=te[['date']].copy(); names=['nll','mae']+[f'logloss_{x}' for x in [10.5,15.5,20.5,25.5]]
            for c in names:z[c]=left[c]-right[c]
            for c,v in bootstrap(z,names).items():result.append([season,'PTS',label,c,*v,len(z)])
    pd.concat(proxy_predictions).to_csv(OUT/'proxy_predictions.csv.gz',index=False)
    predictions=[]
    for season in [2025,2026]:
        for stat in LINES:
            cols=[stat,'pre_'+stat,'struct_'+stat]
            eligible=f[cols].notna().all(axis=1)&(f[cols]>=0).all(axis=1)
            tr=f[(f.season==season-1)&eligible]; te=f[(f.season==season)&eligible]
            if len(tr)==0 or len(te)==0: continue
            a=fit_predict(tr,te,stat,'A'); b=fit_predict(tr,te,stat,'B')
            z=te[['date','game_id','team_id','athlete_id']].copy()
            for c in ['nll','mae']+[f'll{x}' for x in LINES[stat]]:z[c+'_diff']=b[c]-a[c]
            for c,v in bootstrap(z,[c+'_diff' for c in ['nll','mae']+[f'll{x}' for x in LINES[stat]]]).items():result.append([season,stat,'B-A',c,*v,len(z)])
            for label,q in [('A',a),('B',b)]:
                p=te[['date','game_id','team_id','athlete_id']].copy(); p['season']=season;p['stat']=stat;p['model']=label;p['actual']=te[stat];
                for c in q:p[c]=q[c]
                predictions.append(p)
    pd.DataFrame(result,columns=['season','stat','comparison','metric','difference','low','high','n']).to_csv(OUT/'paired.csv',index=False)
    pred=pd.concat(predictions); pred.to_csv(OUT/'predictions.csv.gz',index=False)
    pred.groupby(['season','stat','model']).agg(n=('nll','size'),nll=('nll','mean'),mae=('mae','mean')).to_csv(OUT/'metrics.csv')
    cal=[]
    for (season,stat,model),g in pred.groupby(['season','stat','model']):
        for line in LINES[stat]:
            z=g[[f'p{line}',f'o{line}']].dropna(); bins=np.minimum((z[f'p{line}']*10).astype(int),9)
            for b in range(10):
                q=z[bins==b]; cal.append([season,stat,model,line,b,len(q),q[f'p{line}'].mean(),q[f'o{line}'].mean()])
    pd.DataFrame(cal,columns=['season','stat','model','line','bin','n','predicted','observed']).to_csv(OUT/'calibration.csv',index=False)
    # Minutes: labels are postgame strata, not pregame inputs; player rest is not team B2B.
    m=f[(f.season.isin([2025,2026]))&f.pre_MIN.notna()].copy(); m['error']=(m.MIN-m.pre_MIN).abs()
    m['starter_label']=m.starter.astype(str).str.lower().isin(['true','1'])
    # B2B from prior team game date, strictly earlier.
    dates=f[['team_id','game_id','date']].drop_duplicates().sort_values(['team_id','date','game_id']); dates['last']=dates.groupby('team_id').date.shift(); dates['b2b']=(dates.date-dates['last']).dt.days.eq(1)
    m=m.merge(dates[['team_id','game_id','b2b']],on=['team_id','game_id'],validate='many_to_one')
    scores=f.groupby(['game_id','team_id'],as_index=False).PTS.sum().rename(columns={'PTS':'score'}); scores['margin']=scores.groupby('game_id').score.transform(lambda x:abs(x-x.sum()/2)*2)
    m=m.merge(scores[['game_id','team_id','margin']],on=['game_id','team_id'],validate='many_to_one');m['blowout']=m.margin>=20
    rows=[]
    for season,g in m.groupby('season'):
        for field in ['starter_label','b2b','blowout']:
            for value,z in g.groupby(field):rows.append([season,field,value,len(z),z.error.mean(),*bootstrap(z,['error'])['error'][1:]])
    pd.DataFrame(rows,columns=['season','stratum','value','n','mae','low','high']).to_csv(OUT/'minutes.csv',index=False)
    print('output',OUT)
if __name__=='__main__':main()
