#!/usr/bin/env python3
"""Exploratory tail scores: same frozen candidate, strictly earlier days; legal dev only."""
import json, math, unicodedata
from collections import defaultdict, Counter
from datetime import date, timedelta, datetime
from pathlib import Path
import numpy as np
from scipy.stats import nbinom
import inventory, screen

SEED=20261222

def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKD',str(s).casefold()) if c.isalnum() and ord(c)<128)

def predict(rows):
    ordered=sorted(rows,key=lambda r:(r['sd20'],r['day'],r['gid'],r['pid']))
    for i,r in enumerate(ordered): r['group']=min(4,i*5//len(ordered))
    xx=xy=0.; out=[]
    for day in sorted({r['day'] for r in rows}):
        batch=[r for r in rows if r['day']==day]
        if xx>0:
            k=max(0.,xy/xx)
            for r in batch:
                s=r['PTS']; mu=s['mu']; var=s['var']; x=s['rate']**2*r['sd20']**2
                r['oldk']=mu**2/(var-mu); r['newk']=mu**2/(var+k*x-mu); out.append(r)
        for r in batch:
            s=r['PTS']; x=s['rate']**2*r['sd20']**2
            xx+=x*x; xy+=x*((s['y']-s['mu'])**2-s['var'])
    return out

def probs(r, threshold):
    mu=r['PTS']['mu']
    return [float(nbinom.sf(threshold-1,k,k/(k+mu))) for k in (r['oldk'],r['newk'])]

def ll(y,p):
    p=np.clip(p,1e-12,1-1e-12)
    return -(y*np.log(p)+(1-y)*np.log1p(-p))

def summary(records):
    if not records: return {'n':0}
    # (day, old loss, new loss, old p, new p, outcome, optional market loss)
    by=defaultdict(list)
    for rec in records: by[rec[0]].append(rec[1:])
    sums=np.array([[len(v),*np.sum(np.asarray(v),axis=0)] for v in by.values()],float)
    rng=np.random.default_rng(SEED); draws=sums[rng.integers(0,len(sums),(2000,len(sums)))].sum(axis=1)
    total=sums.sum(axis=0); avg=total[1:]/total[0]; boots=draws[:,1:]/draws[:,0,None]
    def ci(a): return np.quantile(a,[.025,.975]).tolist()
    result={'n':int(total[0]),'days':len(by),'old_loss':avg[0],'new_loss':avg[1],
            'delta':avg[1]-avg[0],'delta_ci':ci(boots[:,1]-boots[:,0])}
    if len(avg)>2:
        for i,key in enumerate(('old_p','new_p','actual'),2): result[key]=avg[i];result[key+'_ci']=ci(boots[:,i])
    if len(avg)>5:
        result['market_loss']=avg[5];result['new_vs_market']=avg[1]-avg[5];result['new_vs_market_ci']=ci(boots[:,1]-boots[:,5]);result['old_vs_market']=avg[0]-avg[5];result['old_vs_market_ci']=ci(boots[:,0]-boots[:,5])
    return result

def tail_record(r, threshold, market=None):
    old,new=probs(r,threshold); y=int(r['PTS']['y']>=threshold)
    rec=[r['day'],ll(y,old),ll(y,new),old,new,y]
    if market is not None: rec.append(ll(y,market))
    return rec

def groups(rows, make):
    return {key:summary([make(r) for r in rows if pred(r)]) for key,pred in (
        ('all',lambda r:True),('low',lambda r:r['group']==0),('high',lambda r:r['group']==4))}

def market(rows,games):
    # Adapted from nba_ou_buffer_deep/legs.py -> nba_ou_review/one_a_night.py:
    # earliest production snapshot per Sydney day, but filter dates BEFORE opening.
    w=Path.home()/'WongChoiData'; nba=w/'Wong Choi NBA Analysis'; counts=Counter()
    lookup={}
    for day,gid,game in games:
        teams=frozenset(game.get('teams',{}))
        for p in game.get('players',[]):
            key=(gid,norm(p.get('name','')))
            if key in lookup: lookup[key]=None
            else: lookup[key]=p.get('espn_id')
    valid={(r['gid'],str(r['pid'])):r for r in rows}
    by_syd=defaultdict(list)
    for day,gid,game in games:
        for d in (date.fromisoformat(day),date.fromisoformat(day)+timedelta(days=1)):
            if inventory.eligible(d): by_syd[str(d)].append((gid,frozenset(game.get('teams',{}))))
    found=[]; milestones=[]; milestone_all=[]
    for folder in sorted(nba.glob('????-??-?? NBA Analysis')):
        ds=folder.name[:10]; d=date.fromisoformat(ds)
        if d.year!=2026 or d.month<10 or not inventory.eligible(d) or ds not in by_syd: continue
        manifests=[]
        for f in (folder/'_prediction_snapshots').glob('*/manifest.json'):
            j=json.loads(f.read_text())
            if j.get('snapshot_role')=='production': manifests.append((j['created_at'],f.parent,j))
        if not manifests: continue
        _,base,j=min(manifests,key=lambda x:x[0]); counts['snapshot_days']+=1
        for tag in j.get('game_tags') or []:
            matches=[gid for gid,teams in by_syd[ds] if teams==frozenset(tag.split('_'))]
            if len(matches)!=1: counts['ambiguous_game']+=1;continue
            gid=matches[0]; path=base/f'Sportsbet_Odds_{tag}.json'
            if not path.exists(): continue
            odds=json.loads(path.read_text())
            try:
                if datetime.fromisoformat(j['created_at'])>=datetime.fromisoformat(odds['event_start_time']): counts['post_tip']+=1;continue
            except (KeyError,ValueError,TypeError): counts['missing_time']+=1;continue
            tw=(odds.get('player_props_two_way') or {}).get('points') or {}
            one=(odds.get('player_props') or {}).get('points') or {}
            for name, item in one.items():
                pid=lookup.get((gid,norm(name))); r=valid.get((gid,str(pid)))
                if not r: continue
                counts['matched_players']+=1
                for line,price in (item.get('lines') or {}).items():
                    try: v=float(line); price=float(price)
                    except (ValueError,TypeError): continue
                    if v.is_integer() and v>=1 and price>1:
                        counts['milestone_one_sided']+=1
                        milestone_all.append((r,int(v)))
                        for line_text, pair in (tw.get(name) or {}).items():
                            try: lv=float(line_text); a=float(pair['over']); b=float(pair['under'])
                            except (KeyError,TypeError,ValueError): continue
                            if lv == v-.5 and math.isfinite(a+b) and a>1 and b>1:
                                milestones.append((r,int(v),(1/a)/(1/a+1/b)))
                                counts['milestones_with_two_way_equivalent']+=1
            for name,lines in tw.items():
                pid=lookup.get((gid,norm(name))); r=valid.get((gid,str(pid)))
                if not r: continue
                for line,prices in lines.items():
                    try: v=float(line); a=float(prices['over']); b=float(prices['under'])
                    except (KeyError,ValueError,TypeError): continue
                    if not math.isfinite(v+a+b) or v<0 or v%1!=.5 or a<=1 or b<=1: continue
                    fair=(1/a)/(1/a+1/b); threshold=math.ceil(v)
                    found.append((r,threshold,fair)); counts['two_way_lines']+=1
    return found,milestones,milestone_all,dict(counts)

def main():
    games=screen.load_games(); rows=predict(screen.rows_for_games(games))
    results={}
    def nll(r):
        s=r['PTS']; return [r['day'],*[float(-nbinom.logpmf(s['y'],k,k/(k+s['mu']))) for k in (r['oldk'],r['newk'])]]
    results['nll']=groups(rows,nll)
    for factor in (.6,.75,1.25,1.5):
        # round half up, floor at 1 to avoid a certain event.
        results[str(factor)]=groups(rows,lambda r:tail_record(r,math.floor(factor*r['PTS']['mu']+.5)))
    market_rows,milestones,milestone_all,counts=market(rows,games)
    results['market_main']={key:summary([tail_record(r,t,p) for r,t,p in market_rows if pred(r)]) for key,pred in [('all',lambda r:True),('low',lambda r:r['group']==0),('high',lambda r:r['group']==4)]}
    results['milestone_all']={key:summary([tail_record(r,t) for r,t in milestone_all if pred(r)]) for key,pred in [('all',lambda r:True),('low',lambda r:r['group']==0),('high',lambda r:r['group']==4)]}
    results['market_milestone']={key:summary([tail_record(r,t,p) for r,t,p in milestones if pred(r)]) for key,pred in [('all',lambda r:True),('low',lambda r:r['group']==0),('high',lambda r:r['group']==4)]}
    output={'description':'exploratory follow-up; 2000 date cluster bootstrap; delta=new minus baseline','tail_rounding':'nearest integer, half up','group':'global sd20 quintile, stable ties; low=Q1 high=Q5','market_counts':counts,'results':results}
    path=Path(__file__).with_name('tail_results.json');path.write_text(json.dumps(output,indent=2,allow_nan=False)+'\n');print(json.dumps(output,indent=2))
if __name__=='__main__': main()
