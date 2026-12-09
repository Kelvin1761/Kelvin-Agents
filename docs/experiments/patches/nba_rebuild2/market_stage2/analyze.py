#!/usr/bin/env python3
"""Preregistered retrospective dev-only PTS market comparison."""
import json, sys, unicodedata, hashlib
from pathlib import Path
from collections import Counter
import numpy as np
import pandas as pd
from scipy.stats import nbinom
from scipy.special import expit, logit
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import history_0b as h
ROOT=Path('/private/tmp/nba-hist'); OUT=Path(__file__).resolve().parent
DATA=Path('/Users/imac/WongChoiData/Wong Choi NBA Analysis')
TEAMS=dict(ATL=1,BOS=2,NOP=3,NO=3,CHI=4,CLE=5,DAL=6,DEN=7,DET=8,GSW=9,GS=9,HOU=10,IND=11,LAC=12,LAL=13,MIA=14,MIL=15,MIN=16,BKN=17,NYK=18,NY=18,ORL=19,PHI=20,PHX=21,POR=22,SAC=23,SAS=24,SA=24,OKC=25,UTA=26,UTAH=26,WAS=27,WSH=27,TOR=28,MEM=29,CHA=30)
def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',str(s)).casefold() if c.isalnum() and not unicodedata.combining(c))
def eligible_boxes(df,game_day,target_date,cutoff):
    end=pd.to_datetime(df.end_utc,utc=True,errors='coerce'); fetch=pd.to_datetime(df.fetched_at,utc=True,errors='coerce')
    return (pd.to_datetime(df.date).dt.date < game_day) & (end.dt.tz_convert('Australia/Sydney').dt.date < pd.Timestamp(target_date).date()) & (end<cutoff) & (fetch<=cutoff)
def load_inputs():
    d=pd.read_csv('/private/tmp/t4-nba-dev.csv');d=d[d.market.eq('pts')].copy()
    assert len(d)==2365 and d.date.between('2026-10-23','2026-11-28').all() and d.side.eq('over').all()
    market=d[d.market_fair.notna()]; assert len(market)==43 and (market.price.gt(1)&market.complement_price.gt(1)).all()
    assert np.allclose(market.market_fair,(1/market.price)/(1/market.price+1/market.complement_price),rtol=0,atol=1e-12)
    f=pd.read_csv(ROOT/'stage0b_r2/features.csv.gz',low_memory=False); train=f[(f.season==2026)&(~f.did_not_play)&(f.MIN>0)&f.PTS.notna()&f.pre_PTS.notna()&f.structural.notna()]
    par=h.fit(train,'B')
    p=pd.read_csv(ROOT/'stage0b_r2/player_games.csv.gz',low_memory=False);p=p[(p.season==2026)&(~p.quarantined)].copy()
    t=pd.read_csv(ROOT/'teams_2026.csv.gz');t=t[t.game_id.isin(p.game_id.unique())].copy()
    p7=pd.read_csv(ROOT/'players_2027_market.csv.gz');t7=pd.read_csv(ROOT/'teams_2027_market.csv.gz')
    return d,train,par,p,t,p7,t7

def predictions(d,par,p,t,p7,t7):
    result=[];groups=d.groupby(['date','snapshot_id','game'],sort=False)
    for (date,snap,game),g in groups:
        path=DATA/(date+' NBA Analysis')/'_prediction_snapshots'/snap
        try:
            manifest=json.loads((path/'manifest.json').read_text()); raw=(path/f'nba_game_data_{game}.json').read_bytes(); pkg=json.loads(raw)
            hashes={v['name']:v['sha256'] for v in manifest['files']}
            assert hashes.get(f'nba_game_data_{game}.json')==hashlib.sha256(raw).hexdigest()
            cutoff=pd.Timestamp(manifest['created_at']); assert cutoff.tzinfo and manifest['target_date']==date and game in manifest['game_tags']
            assert cutoff <= (pd.Timestamp(date,tz='Australia/Sydney')-pd.Timedelta(hours=3))
            ts=game.split('_'); assert len(ts)==2 and all(x in TEAMS for x in ts) and set(pkg['players'])==set(ts)
            tip=pd.Timestamp(pkg['meta']['date']); assert tip.tzinfo and cutoff<tip
            game_day=tip.tz_convert('America/New_York').date()
        except (OSError,ValueError,KeyError,AssertionError,TypeError):
            result.extend(dict(index=i,status='snapshot_or_team_unresolved') for i in g.index);continue
        # Only final games finished on a prior Sydney calendar date and captured by the frozen snapshot.
        pp=pd.concat([p,p7[eligible_boxes(p7,game_day,date,cutoff)]],ignore_index=True);tt=pd.concat([t,t7[eligible_boxes(t7,game_day,date,cutoff)]],ignore_index=True)
        for frame in (pp,tt):
            for col in ['MIN','PTS','FGM','FGA','FG3M','FG3A','FTM','FTA','OREB','TOV']:
                if col in frame: frame[col]=pd.to_numeric(frame[col],errors='coerce')
            frame['date']=pd.to_datetime(frame.date)
        pp=pp[(~pp.did_not_play.astype(str).str.lower().isin(['true','1'])) & pp.MIN.gt(0)].copy()
        pp['norm']=pp['name'].map(norm)
        # Team pace and defense are computed from game-level boxes, without target-game stats.
        opponent=tt[['game_id','team_id','PTS','FGA','FTA','OREB','TOV']].rename(columns={'team_id':'opp_id','PTS':'allowed','FGA':'ofga','FTA':'ofta','OREB':'oreb','TOV':'otov'})
        z=tt.merge(opponent,left_on=['game_id','opponent_team_id'],right_on=['game_id','opp_id'],how='inner')
        z['pace']=(z.FGA+.44*z.FTA-z.OREB+z.TOV+z.ofga+.44*z.ofta-z.oreb+z.otov)/2
        for name,gg in g.groupby('player',sort=False):
            namekey=norm(name); teamhits=[team for team,ls in pkg['players'].items() if sum(norm(x.get('name',''))==namekey for x in ls)==1]
            historical=pp[pp.norm.eq(namekey)]; ids=historical.athlete_id.dropna().unique()
            status='ok'; vals={}
            if len(teamhits)!=1: status='snapshot_name_or_team_ambiguous'
            elif len(ids)!=1: status='historical_identity_missing_or_ambiguous'
            else:
                team=teamhits[0];home=int(g[g.player.eq(name)].home.iloc[0]);
                if g[g.player.eq(name)].home.nunique()!=1 or home not in (0,1) or home!=int(pkg['meta']['home']['abbr']==team): status='home_ambiguous'
                else:
                    opp=next(x for x in ts if x!=team); hist=historical[historical.athlete_id.eq(ids[0])].sort_values(['date','game_id']).tail(10).copy()
                    # Require unique player-days; same-day games must not be ordered arbitrarily.
                    if hist.date.duplicated().any() or hist.empty: status='history_ambiguous'
                    else:
                        hist['2PA']=hist.FGA-hist.FG3A;hist['2PM']=hist.FGM-hist.FG3M
                        if ((hist['2PA']<0)|(hist['2PM']<0)|(hist['2PM']>hist['2PA'])|(hist.FG3M>hist.FG3A)|(hist.FTM>hist.FTA)).any(): status='invalid_historical_shooting'
                        else:
                            structural=hist.MIN.mean()*(2*(hist['2PA']/hist.MIN).mean()*(hist['2PM'].sum()+52)/(hist['2PA'].sum()+100)+3*(hist.FG3A/hist.MIN).mean()*(hist.FG3M.sum()+36)/(hist.FG3A.sum()+100)+(hist.FTA/hist.MIN).mean()*(hist.FTM.sum()+78)/(hist.FTA.sum()+100))
                            zh=z[z.team_id.eq(TEAMS[opp])].sort_values(['date','game_id']).tail(10)
                            rest=(pd.Timestamp(game_day)-hist.date.max()).days-1
                            context=pd.DataFrame([dict(structural=structural,pre_home=home,pre_rest_days=rest,pre_def_allowed=zh.allowed.mean(),pre_pace=zh.pace.mean())]); base,x=h.design(context,'B');mu=base[0]*np.exp(np.clip(x@par[:-1],-3,3))[0]; r=np.exp(par[-1]);
                            vals=dict(mu=mu,r=r,athlete_id=int(ids[0]),team_id=TEAMS[team],opponent_team_id=TEAMS[opp],history_games=len(hist),history_2027=int(hist.season.eq(2027).sum()),opponent_history_games=len(zh),snapshot_cutoff=str(cutoff),game_day=str(game_day))
            for i in g[g.player.eq(name)].index:
                line=d.at[i,'line']; prob=nbinom.sf(int(line)-1,vals['r'],vals['r']/(vals['r']+vals['mu'])) if status=='ok' and line>=1 and line==int(line) else np.nan
                result.append(dict(index=i,status=status,p_B=prob,**vals))
    return d.join(pd.DataFrame(result).set_index('index'))

def mark_quarantine(d):
    """Flag possible missing history, not a claim that it enters the last ten."""
    cache=Path.home()/'.cache/wongchoi/espn_http/responses'
    prefix='https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event='
    games=[]
    for row in pd.read_csv(ROOT/'quarantine_2027_market.csv.gz').itertuples():
        u=prefix+str(row.game_id)
        try:
            e=json.loads((cache/(hashlib.sha256(u.encode()).hexdigest()+'.json')).read_text()); box=e['payload']['boxscore']; comp=e['payload']['header']['competitions'][0]
            end=[p.get('wallclock') for p in e['payload'].get('plays',[]) if p.get('type',{}).get('text')=='End Game' and p.get('wallclock')]
            if not end: continue
            ids={str(a.get('athlete',{}).get('id')) for b in box.get('players',[]) for g in b.get('statistics',[]) for a in g.get('athletes',[]) if a.get('athlete',{}).get('id')}
            teams={str(c['team']['id']) for c in comp['competitors']}
            games.append((row.game_id,str(row.date),pd.Timestamp(end[-1]),pd.Timestamp(e['fetched_at']),ids,teams))
        except (OSError,ValueError,KeyError,IndexError,TypeError): continue
    flags=[]
    for row in d.itertuples():
        found=[]
        if row.status=='ok':
            for gid,day,end,fetch,ids,teams in games:
                if day<row.game_day and end.tz_convert('Australia/Sydney').date()<pd.Timestamp(row.date).date() and end<pd.Timestamp(row.snapshot_cutoff) and fetch<=pd.Timestamp(row.snapshot_cutoff):
                    if str(int(row.athlete_id)) in ids: found.append(str(gid)+':player')
                    if str(int(row.opponent_team_id)) in teams: found.append(str(gid)+':opponent')
        flags.append(';'.join(found))
    d['quarantine_possible_impact']=flags
    # The previous-season export and fitting features do not preserve per-game fetch timestamps.
    d['previous_season_availability']='unverified'
    return d

def metrics(d):
    rows=[];cal=[]; rng=np.random.default_rng(8)
    for subset,df in [('all',d),('two_way',d[d.market_fair.notna()])]:
        df=df[(df.status=='ok') & df.p_B.between(0,1) & df.p_final.between(0,1) & df.label.isin([0,1])].copy()
        if subset=='two_way':
            df=df[df.market_fair.between(0,1)].copy();df['p_market']=df.market_fair;df['p_blend']=expit((logit(df.p_B.clip(1e-10,1-1e-10))+logit(df.p_market.clip(1e-10,1-1e-10)))/2)
        arms=['B','final']+(['market','blend'] if subset=='two_way' else [])
        for arm in arms:
            v=df['p_'+arm].clip(1e-10,1-1e-10);df['loss_'+arm]=-(df.label*np.log(v)+(1-df.label)*np.log1p(-v))
            for b in range(10):
                sel=df[(v>=b/10)&(v<((b+1)/10) if b<9 else v<=1)]
                cal.append(dict(subset=subset,arm=arm,bin=b,n=len(sel),mean_prediction=sel['p_'+arm].mean(),observed=sel.label.mean()))
            rows.append(dict(subset=subset,comparison=arm,n=len(df),days=df.date.nunique(),mean=df['loss_'+arm].mean()))
        for a,b in [('B','final')]+([('B','market')] if subset=='two_way' else []):
            df['diff']=df['loss_'+a]-df['loss_'+b];day=df.groupby('date')['diff'].agg(['sum','count']);ix=rng.integers(0,len(day),size=(10000,len(day))); boot=day['sum'].to_numpy()[ix].sum(axis=1)/day['count'].to_numpy()[ix].sum(axis=1)
            rows.append(dict(subset=subset,comparison=a+'-'+b,n=len(df),days=len(day),mean=df['diff'].mean(),ci_low=np.quantile(boot,.025),ci_high=np.quantile(boot,.975)))
    return pd.DataFrame(rows),pd.DataFrame(cal)
def main():
    d,train,par,p,t,p7,t7=load_inputs();q=mark_quarantine(predictions(d,par,p,t,p7,t7));m,c=metrics(q)
    q.to_csv(OUT/'paired_rows.csv',index=False);m.to_csv(OUT/'metrics.csv',index=False);c.to_csv(OUT/'calibration.csv',index=False)
    print('TRAIN',len(train),'PARAM',par.tolist());print('STATUS',q.status.value_counts().to_dict());print('BY_DATE',q.groupby(['date','status']).size().to_dict());print('TWO_WAY',q[q.market_fair.notna()].status.value_counts().to_dict());print('QUARANTINE_POSSIBLE',int(q.quarantine_possible_impact.ne('').sum()));print(m.to_string(index=False))
if __name__=='__main__':main()
