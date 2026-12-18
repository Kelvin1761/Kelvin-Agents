#!/usr/bin/env python3
"""Read-only dev replay; all paths are date allowlisted before reading."""
import csv, json, math, random, statistics
from collections import defaultdict, Counter
from datetime import date, datetime, timedelta
from itertools import combinations
from pathlib import Path
from zoneinfo import ZoneInfo

START, END = date(2026,10,25), date(2026,12,7)
DATA = Path.home()/'WongChoiData'
CACHE = Path.home()/'.cache/wongchoi/espn_box'
CSV = Path(__file__).resolve().parents[3]/'audits/patches/nba_sgm_audit/legs.csv'

def read(p):
    return json.loads(p.read_text())
def dt(s):
    return datetime.fromisoformat(s.replace('Z','+00:00'))
def norm(s):
    return ''.join(c for c in s.casefold() if c.isalnum())
def key(x):
    return (norm(x['player']),str(x['market']).lower(),float(x['line']))
def box_for(start, tag):
    usday = start.astimezone(ZoneInfo('America/New_York')).date()
    if not START-timedelta(days=1) <= usday <= END: return None
    path = CACHE/'scoreboard'/f'{usday}.json'
    if not path.exists(): return None
    matches=[]
    for ev in read(path):
        p=CACHE/'games'/f"{ev['id']}.json"
        if ev.get('final') and p.exists():
            box=read(p)
            if box.get('date')==str(usday) and set(box.get('teams',{}))==set(tag.split('_')): matches.append(box)
    return matches[0] if len(matches)==1 else None

def main():
    baseline=defaultdict(list)
    with CSV.open(newline='') as f:
        for row in csv.DictReader(f):
            if not str(START)<=row['date']<=str(END): continue
            baseline[(row['date'],row['record_id'])].append(row)
    hist=defaultdict(lambda: [0, 0]); pairs=defaultdict(lambda: [0, 0.0]); new=[]; counters=Counter(); days=[]
    d=START
    while d<=END:
        day=str(d); days.append(day)
        root=DATA/'Wong Choi NBA Analysis'/f'{day} NBA Analysis'/'_prediction_snapshots'
        ms=[]
        for p in root.glob('*/manifest.json'):
            m=read(p)
            if m.get('snapshot_role')=='production' and m.get('target_date')==day:
                t=dt(m['created_at']).astimezone(ZoneInfo('Australia/Sydney'))
                if t.date()==d-timedelta(days=1) and t.hour==21: ms.append((m['created_at'],p,m))
        if not ms: counters['missing_snapshot_days']+=1; d+=timedelta(days=1); continue
        _,path,m=min(ms); snap=dt(m['created_at']); led=DATA/'NBA_Market_Eval/ledger'/f'{day}.jsonl'; settled={}
        if led.exists():
            for line in led.read_text().splitlines():
                x=json.loads(line)
                if x.get('row_type')!='settlement' or x.get('target_date')!=day or x.get('y') not in (0,1) or not x.get('settled_at'): continue
                k=(x['game_tag'],key(x)); settled.setdefault(k,[]).append(x)
        else: counters['missing_ledger_days']+=1
        additions=[]
        for tag in m.get('game_tags',[]):
            side=path.parent/f'Game_{tag}_Full_Analysis.md.market_legs.json'; package=path.parent/f'nba_game_data_{tag}.json'
            if not side.exists() or not package.exists(): counters['missing_game_inputs']+=1; continue
            s=read(side); pkg=read(package)
            try: start=dt(s['event_start_time'])
            except (ValueError,KeyError,TypeError): counters['missing_start']+=1; continue
            if start<=snap: counters['already_started']+=1; continue
            box=box_for(start,tag)
            if not box: counters['missing_box']+=1
            players={norm(p['name']):p for team in pkg.get('players',{}).values() for p in team}
            injuries=pkg.get('injuries'); av=(pkg.get('meta') or {}).get('availability') or {}
            if not isinstance(injuries,dict) or av.get('status')!='verified' or not av.get('captured_at') or dt(av['captured_at'])>snap: counters['unverified_availability_games']+=1; continue
            unknown_injury={norm(name) for team in injuries.values() if isinstance(team,dict) for name in team}
            historical=[(k,v) for k,v in hist.items() if k[0]<snap]
            priorpairs=[v for t,v in pairs.items() if t<snap]
            pair_count=sum(v[0] for v in priorpairs)
            correction=sum(v[1] for v in priorpairs)/(100+pair_count)
            bins=defaultdict(lambda: [0,0])
            for (_,b), (n,h) in historical:
                bucket=bins[b]; bucket[0]+=n; bucket[1]+=h
            def cal(p):
                n,h=bins[min(int(p*20),19)]
                return (h+20*p)/(n+20)
            eligible=[]; train=[]; seen=set()
            for leg in s.get('legs',[]):
                try:
                    k=key(leg); p=float(leg['p_final']); market=k[1]
                    if k in seen or market not in ('pts','reb','ast','fg3m') or leg.get('side')!='over' or not 0<=p<=1: continue
                    seen.add(k)
                except (KeyError,ValueError,TypeError): counters['invalid_leg']+=1; continue
                y=None; at=None
                ls=settled.get((tag,k),[])
                outcomes={(x['y'],x['settled_at']) for x in ls}
                bp=[v for v in (box or {}).get('players',[]) if norm(v.get('name',''))==k[0] and v.get('team')==leg.get('team')]
                if len(outcomes)==1 and len(bp)==1 and market.upper() in bp[0]:
                    y,ts=next(iter(outcomes)); at=dt(ts)
                    if int(float(bp[0][market.upper()])>=k[2])!=y: counters['box_ledger_disagree']+=1; y=None
                    if at<=start: counters['invalid_settlement_time']+=1; y=None
                if y is not None: train.append({'p':p,'y':y,'settled_at':at,'player':k[0],'pred':cal(p)})
                player=players.get(k[0]); mins=(player or {}).get('gamelog',{}).get('MIN') or []
                dates=(player or {}).get('gamelog',{}).get('l10_dates') or []
                if k[0] in unknown_injury: counters['injury_excluded']+=1; continue
                if not player or len(mins)<10 or len(dates)<10: counters['insufficient_history']+=1; continue
                try:
                    md=[datetime.strptime(v,'%b %d, %Y').date() for v in dates[:10]]
                    if max(md)>=start.astimezone(ZoneInfo('America/New_York')).date(): counters['invalid_history_date']+=1; continue
                    v=[float(x) for x in mins[:10]]
                    if min(v)<0 or statistics.mean(v)<=0 or statistics.pstdev(v)/statistics.mean(v)>.20: counters['minutes_excluded']+=1; continue
                except (ValueError,TypeError): counters['bad_minutes']+=1; continue
                if p>=.75: eligible.append((leg,p,cal(p),y))
            choices=[]
            for a,b in combinations(eligible,2):
                if norm(a[0]['player'])==norm(b[0]['player']): continue
                q=max(0,a[2]+b[2]-1,min(a[2],b[2],a[2]*b[2]+correction))
                tie=tuple(sorted((key(a[0]),key(b[0])))); choices.append((q,tie,a,b))
            if choices:
                q,tie,a,b=sorted(choices,key=lambda x:(-x[0],x[1]))[0]
                if q>=.55: new.append({'day':day,'tag':tag,'p':q,'hit':int(a[3] and b[3]) if a[3] is not None and b[3] is not None else None,'legs':[(a[2],a[3]),(b[2],b[3])], 'training':sum(v[0] for _,v in historical),'pairs':pair_count,'correction':correction})
            additions.append(train)
        for group in additions:
            count=0; residual=0.; by_player=defaultdict(lambda: [0,0.])
            for row in sorted(group,key=lambda x:x['settled_at']):
                bucket=hist[(row['settled_at'],min(int(row['p']*20),19))]; bucket[0]+=1; bucket[1]+=row['y']
                r=row['y']-row['pred']; own=by_player[row['player']]
                acc=pairs[row['settled_at']]; acc[0]+=count-own[0]; acc[1]+=r*(residual-own[1])
                count+=1; residual+=r; own[0]+=1; own[1]+=r
        d+=timedelta(days=1)
    old=[]
    for (day,rid),rows in baseline.items():
        states={r['sgm_hit'] for r in rows}
        if len(states)!=1: raise ValueError('inconsistent baseline')
        state=next(iter(states)); old.append({'day':day,'hit':int(state) if state in ('0','1') else None,'legs':[(float(r['p_final']) if r['p_final'] else None,int(r['hit']) if r['hit'] in ('0','1') else None) for r in rows], 'source':rows[0]['source_kind']})
    def summary(rows):
        ok=[x for x in rows if x['hit'] is not None]; legs=[(p,y) for x in rows for p,y in x['legs'] if y is not None]; calibrated=[(p,y) for p,y in legs if p is not None]
        return {'slips':len(rows),'settled':len(ok),'hit':sum(x['hit'] for x in ok),'rate':sum(x['hit'] for x in ok)/len(ok) if ok else None,'leg_n':len(legs),'leg_hit':sum(y for p,y in legs)/len(legs) if legs else None,'leg_mean_p':sum(p for p,y in calibrated)/len(calibrated) if calibrated else None,'leg_brier':sum((p-y)**2 for p,y in calibrated)/len(calibrated) if calibrated else None,'slip_mean_p':sum(x['p'] for x in ok)/len(ok) if ok and all('p' in x for x in ok) else None,'slip_brier':sum((x['p']-x['hit'])**2 for x in ok)/len(ok) if ok and all('p' in x for x in ok) else None}
    paired=[day for day in days if any(x['day']==day and x['hit'] is not None for x in new) and any(x['day']==day and x['hit'] is not None for x in old)]
    def diff(ds):
        a=[x['hit'] for d in ds for x in new if x['day']==d and x['hit'] is not None]; b=[x['hit'] for d in ds for x in old if x['day']==d and x['hit'] is not None]
        return sum(a)/len(a)-sum(b)/len(b)
    rng=random.Random(20261218); draws=sorted(diff(rng.choices(paired,k=len(paired))) for _ in range(2000)) if paired else []
    out={'days':len(days),'paired_days':len(paired),'new':summary(new),'old':summary(old),'difference':diff(paired) if paired else None,'ci95':[draws[49],draws[1949]] if draws else None,'paired_new':summary([x for x in new if x['day'] in paired]),'paired_old':summary([x for x in old if x['day'] in paired]),'counters':counters,'baseline_sources':Counter(x['source'] for x in old),'training_max':max((x['training'] for x in new),default=0),'pairs_max':max((x['pairs'] for x in new),default=0),'daily':[{'day':day,'new':summary([x for x in new if x['day']==day]),'old':summary([x for x in old if x['day']==day])} for day in days]}
    print(json.dumps(out,indent=2,ensure_ascii=False))
if __name__=='__main__': main()
