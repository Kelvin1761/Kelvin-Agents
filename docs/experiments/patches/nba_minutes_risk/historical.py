#!/usr/bin/env python3
"""Historical dev reconstruction: input package dates restricted before file access."""
import json, os, statistics
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
os.environ['OPENBLAS_NUM_THREADS']='1'
os.environ['OMP_NUM_THREADS']='1'
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT=Path(__file__).resolve().parent
DATA=Path.home()/'WongChoiData/Wong Choi NBA Analysis'

def build():
    values=defaultdict(set); counters=Counter(); people=set()
    for folder in sorted(DATA.glob('????-??-?? NBA Analysis')):
        ds=folder.name[:10]
        if not '2026-10-21' <= ds <= '2026-12-07': continue
        for file in folder.glob('nba_game_data_*.json'):
            counters['packages']+=1
            data=json.loads(file.read_text())
            for players in data.get('players',{}).values():
                for player in players:
                    pid=player.get('player_id'); log=(player.get('gamelog') or {}).get('season_log') or {}
                    if not pid: counters['missing_id']+=1; continue
                    people.add(str(pid)); arrays=[log.get(k,[]) for k in ('dates','MIN','season_types')]
                    if len({len(x) for x in arrays})!=1: counters['length_mismatch']+=1; continue
                    for ds2,minute,typ in zip(*arrays):
                        if not isinstance(ds2,str) or not '2025-10-21' <= ds2 <= '2026-04-12' or typ!='Regular Season': continue
                        try: minute=float(minute)
                        except (TypeError,ValueError): counters['invalid_min']+=1; continue
                        if not np.isfinite(minute) or minute<0: counters['invalid_min']+=1; continue
                        values[(str(pid),ds2)].add(minute)
    counters['players']=len(people); counters['unique_player_dates']=len(values)
    histories=defaultdict(list)
    for (pid,day),vals in sorted(values.items(), key=lambda x:x[0][1]):
        if len(vals)!=1: counters['conflict_player_dates']+=1; continue
        minute=next(iter(vals)); counters['zero_minutes' if minute==0 else 'positive_minutes']+=1
        if minute>0: histories[pid].append((day,minute))
    samples=[]
    for pid,games in histories.items():
        hist=[]; labels=[]
        for day,minute in games:
            if hist:
                arr=np.array([x[1] for x in hist]); avg=float(arr.mean()); recent=arr[-10:]; gap=(date.fromisoformat(day)-date.fromisoformat(hist[-1][0])).days
                y=int(minute<.8*avg)
                if len(arr)>=10:
                    slope=float(np.polyfit(np.arange(len(recent)),recent,1)[0]); x=[arr[-3:].mean(),recent.mean(),slope,recent.std()/recent.mean(),len(arr),int(gap==1),gap,int(recent.mean()>=28),avg]
                    samples.append((day,pid,x,y,(sum(labels)+1)/(len(labels)+2),(sum(labels[-10:])+1)/(len(labels[-10:])+2)))
                labels.append(y)
            hist.append((day,minute))
    return sorted(samples),counters

def report(samples):
    days=sorted({s[0] for s in samples}); preds=[]
    # Warmup uses all regular-season game days, including days without eligible samples.
    all_days=sorted({day for _,day in ALL_KEYS})
    warm=set(all_days[:30])
    for day in days:
        if day in warm: continue
        train=[s for s in samples if s[0]<day]; test=[s for s in samples if s[0]==day]
        if len({s[3] for s in train})<2: continue
        model=make_pipeline(StandardScaler(),LogisticRegression(C=1,max_iter=1000))
        model.fit([s[2] for s in train],[s[3] for s in train]); ps=model.predict_proba([s[2] for s in test])[:,1]
        preds.extend((s[0],s[1],s[3],float(p),s[4],s[5]) for s,p in zip(test,ps))
    y=np.array([s[2] for s in preds]); p=np.array([s[3:] for s in preds]); losses=(p-y[:,None])**2
    out={'n':len(y),'days':len(set(s[0] for s in preds)),'events':int(y.sum()),'brier':losses.mean(axis=0).tolist(),'bins':[],'ece':[]}
    for j in range(3):
        bins=[]; ece=0
        for i in range(10):
            m=(p[:,j]>=i/10)&(p[:,j]<(i+1)/10 if i<9 else p[:,j]<=1)
            n=int(m.sum()); pred=float(p[m,j].mean()) if n else None; actual=float(y[m].mean()) if n else None
            if n: ece+=n/len(y)*abs(pred-actual)
            bins.append({'n':n,'pred':pred,'actual':actual})
        out['bins'].append(bins); out['ece'].append(ece)
    daily=defaultdict(list)
    for row,loss in zip(preds,losses): daily[row[0]].append(loss)
    clusters=[np.array(v) for v in daily.values()]; sums=np.array([v.sum(axis=0) for v in clusters]); counts=np.array([len(v) for v in clusters]); rng=np.random.default_rng(20261218); draws=[]
    for _ in range(2000):
        idx=rng.integers(0,len(clusters),len(clusters)); b=sums[idx].sum(axis=0)/counts[idx].sum(); draws.append([b[0]-b[1],b[0]-b[2]])
    out['delta']=[out['brier'][0]-x for x in out['brier'][1:]]; out['ci95']=np.quantile(draws,[.025,.975],axis=0).T.tolist()
    out['statistical_pass']=all(x[1]<0 for x in out['ci95']) and all(out['ece'][0]<=x for x in out['ece'][1:])
    return out

# Game-day warmup is based on all reconstructed dates, not only eligible players.
ALL_KEYS=set()
if __name__=='__main__':
    samples,counts=build()
    # Recover unique dates independently of the ten-game eligibility filter.
    for folder in sorted(DATA.glob('????-??-?? NBA Analysis')):
        if not '2026-10-21'<=folder.name[:10]<='2026-12-07': continue
        for f in folder.glob('nba_game_data_*.json'):
            for team in json.loads(f.read_text()).get('players',{}).values():
                for player in team:
                    log=(player.get('gamelog') or {}).get('season_log') or {}
                    for d,t in zip(log.get('dates',[]),log.get('season_types',[])):
                        if '2025-10-21'<=d<='2026-04-12' and t=='Regular Season': ALL_KEYS.add((0,d))
    result={'coverage':dict(counts),'warmup_days':sorted({d for _,d in ALL_KEYS})[:30],'result':report(samples)}
    (ROOT/'historical_results.json').write_text(json.dumps(result,indent=2)); print(json.dumps(result,indent=2))
