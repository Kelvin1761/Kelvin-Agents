#!/usr/bin/env python3
"""Preregistered dev-only replay. Run once; never opens dated results after Dec 7."""
import csv, json, math, random, statistics, sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'nba_sgm_two_leg'))
import replay as base
ROOT=Path(__file__).resolve().parent
START=date(2026,10,25); SPLIT=date(2026,11,15); END=date(2026,12,7)
FAMILIES=('pts','reb','ast','fg3m')
def days(a,b):
 while a<=b:
  yield a; a+=timedelta(days=1)
def collect(a,b):
 games=[]; pairs=defaultdict(list); counts=Counter()
 for day in days(a,b):
  ds=str(day); root=base.DATA/'Wong Choi NBA Analysis'/f'{ds} NBA Analysis'/'_prediction_snapshots'; manifests=[]
  for path in root.glob('*/manifest.json'):
   m=base.read(path)
   if m.get('snapshot_role')=='production' and m.get('target_date')==ds:
    t=base.dt(m['created_at']).astimezone(ZoneInfo('Australia/Sydney'))
    if t.date()==day-timedelta(days=1) and t.hour==21: manifests.append((m['created_at'],path,m))
  if not manifests: counts['missing_snapshot_days']+=1; continue
  _,path,m=min(manifests); snap=base.dt(m['created_at']); settlements=defaultdict(list)
  ledger=base.DATA/'NBA_Market_Eval/ledger'/f'{ds}.jsonl'
  if ledger.exists():
   for line in ledger.read_text().splitlines():
    x=json.loads(line)
    if x.get('row_type')=='settlement' and x.get('target_date')==ds and x.get('y') in (0,1) and x.get('settled_at'):
     settlements[(x['game_tag'],base.key(x))].append(x)
  else: counts['missing_ledger_days']+=1
  for tag in m.get('game_tags',[]):
   sp=path.parent/f'Game_{tag}_Full_Analysis.md.market_legs.json'; pp=path.parent/f'nba_game_data_{tag}.json'
   if not sp.exists() or not pp.exists(): counts['missing_game_inputs']+=1; continue
   s=base.read(sp); pkg=base.read(pp)
   try: start=base.dt(s['event_start_time'])
   except (KeyError,ValueError,TypeError): counts['missing_start']+=1; continue
   if start<=snap: counts['already_started']+=1; continue
   tw=defaultdict(dict)
   for x in s.get('two_way_legs',[]):
    try:
     family=x['market'].lower(); odds=float(x['price']); side=x['side'].lower(); k=(base.norm(x['player']),x['team'],family,float(x['line']))
     if family in FAMILIES and side in ('over','under') and odds>1: tw[k][side]=odds
    except (KeyError,TypeError,ValueError): continue
   for k,v in tw.items():
    if len(v)==2: pairs[k[2]].append(1/v['over']+1/v['under'])
   injuries=pkg.get('injuries'); av=(pkg.get('meta') or {}).get('availability') or {}
   if not isinstance(injuries,dict) or av.get('status')!='verified' or not av.get('captured_at') or base.dt(av['captured_at'])>snap:
    counts['unverified_availability_games']+=1; continue
   excluded={base.norm(name) for team in injuries.values() if isinstance(team,dict) for name in team}
   players={base.norm(p['name']):p for team in pkg.get('players',{}).values() for p in team}; box=base.box_for(start,tag)
   if not box: counts['missing_box']+=1
   legs=[]; seen=set()
   for leg in s.get('legs',[]):
    try:
     k=base.key(leg); p=float(leg['p_final']); odds=float(leg['price']); market=k[1]
     if k in seen or market not in FAMILIES or leg.get('side')!='over' or not 0<=p<=1 or not math.isfinite(odds) or odds<=1: continue
     seen.add(k)
    except (KeyError,TypeError,ValueError): counts['invalid_leg']+=1; continue
    if k[0] in excluded: counts['injury_excluded']+=1; continue
    player=players.get(k[0]); mins=(player or {}).get('gamelog',{}).get('MIN') or []; dates=(player or {}).get('gamelog',{}).get('l10_dates') or []
    if not player or len(mins)<10 or len(dates)<10: counts['insufficient_history']+=1; continue
    try:
     if max(datetime.strptime(v,'%b %d, %Y').date() for v in dates[:10])>=start.astimezone(ZoneInfo('America/New_York')).date(): counts['invalid_history_date']+=1; continue
     v=[float(x) for x in mins[:10]]; mean=statistics.mean(v)
     if min(v)<0 or mean<=0 or not all(math.isfinite(x) for x in v) or statistics.pstdev(v)/mean>.2: counts['minutes_excluded']+=1; continue
    except (ValueError,TypeError): counts['bad_minutes']+=1; continue
    y=None; ls=settlements.get((tag,k),[]); outcomes={(x['y'],x['settled_at']) for x in ls}; bp=[v for v in (box or {}).get('players',[]) if base.norm(v.get('name',''))==k[0] and v.get('team')==leg.get('team')]
    if len(outcomes)==1 and len(bp)==1 and market.upper() in bp[0]:
     result,ts=next(iter(outcomes))
     if base.dt(ts)>start and int(float(bp[0][market.upper()])>=k[2])==result: y=result
     else: counts['settlement_disagree_or_time']+=1
    legs.append({'key':k,'p':p,'odds':odds,'y':y,'role':mean<32,'family':market})
   games.append({'day':ds,'tag':tag,'legs':legs})
 return games,pairs,counts

def select(games,water,T):
 slips=[]; edges=[]; raw=[]
 for g in games:
  candidates=[]
  for leg in g['legs']:
   x=dict(leg); x['fair']=min(1,(1/x['odds'])/water[x['family']]); x['edge']=x['p']-x['fair']; edges.append(x['edge']); raw.append(x['p']-1/x['odds'])
   if x['edge']>=T: candidates.append(x)
  chosen=[]; players=set(); roles=0
  for x in sorted(candidates,key=lambda x:(-x['edge'],x['key'])):
   if x['key'][0] in players or (x['role'] and roles): continue
   chosen.append(x); players.add(x['key'][0]); roles+=x['role']
   if len(chosen)==3: break
  if len(chosen)>=2:
   hit=int(all(x['y'] for x in chosen)) if all(x['y'] is not None for x in chosen) else None
   slips.append({'day':g['day'],'tag':g['tag'],'legs':chosen,'hit':hit,'odds':math.prod(x['odds'] for x in chosen)})
 return slips,edges,raw

def quantile(a,q):
 if not a: return None
 a=sorted(a); n=(len(a)-1)*q; i=int(n); return a[i]+(a[min(i+1,len(a)-1)]-a[i])*(n-i)
def summary(slips,all_days):
 ok=[x for x in slips if x['hit'] is not None]; legs=[l for x in slips for l in x['legs'] if l['y'] is not None]; star3=[l for l in legs if not l['role'] and l['family']=='fg3m']; by=defaultdict(list)
 for x in ok: by[x['day']].append(x)
 def roi(rows,f=1): return sum(x['hit']*x['odds']*f-1 for x in rows)/len(rows) if rows else None
 rng=random.Random(20261218); draws=[]
 for _ in range(2000):
  sample=[x for d in rng.choices(all_days,k=len(all_days)) for x in by[d]]
  if sample: draws.append(roi(sample))
 def mean(k): return statistics.mean(l[k] for l in legs) if legs else None
 return {'slips':len(slips),'settled':len(ok),'unsettled':len(slips)-len(ok),'hits':sum(x['hit'] for x in ok),'hit_rate':statistics.mean(x['hit'] for x in ok) if ok else None,'roi_product':roi(ok),'ci95':[quantile(draws,.025),quantile(draws,.975)],'roi_x09':roi(ok,.9),'roi_x08':roi(ok,.8),'legs':len(legs),'leg_hit':mean('y'),'leg_p':mean('p'),'leg_market':statistics.mean(1/l['odds'] for l in legs) if legs else None,'leg_fair':mean('fair'),'star_3':{'n':len(star3),'hits':sum(l['y'] for l in star3),'mean_p':statistics.mean(l['p'] for l in star3) if star3 else None},'daily':{d:sum(x['day']==d for x in slips) for d in all_days}}
def distribution(xs): return {'n':len(xs),**{str(q):quantile(xs,q) for q in (0,.1,.25,.5,.75,.9,1)}}
def baseline(a,b):
 groups=defaultdict(list)
 with base.CSV.open(newline='') as f:
  for row in csv.DictReader(f):
   if str(a)<=row['date']<=str(b): groups[(row['date'],row['record_id'])].append(row)
 rows=[]
 for (day,_),rs in groups.items():
  r=rs[0]
  if r['sgm_hit'] in ('0','1'):
   try: rows.append((day,int(r['sgm_hit']),float(r['sgm_odds'])))
   except ValueError: pass
 return {'settled':len(rows),'hits':sum(x[1] for x in rows),'roi':statistics.mean(y*o-1 for _,y,o in rows) if rows else None}
def main():
 pre,pairs,c1=collect(START,SPLIT)
 water={f:statistics.mean(pairs[f]) if pairs[f] else 1.05 for f in FAMILIES}; pre_days=[str(d) for d in days(START,SPLIT)]
 attempts={}; eligible=[]
 for t in (0,.03,.05,.08):
  slips,edges,raw=select(pre,water,t); s=summary(slips,pre_days); attempts[str(t)]=s
  if s['roi_product'] is not None: eligible.append((s['roi_product'],t))
 if not eligible: raise SystemExit('No settled first-half slips; cannot choose T')
 T=max(eligible)[1]
 # Freeze parameters to disk before accessing any second-half performance.
 frozen={'threshold':T,'water':water,'water_pairs':{f:len(pairs[f]) for f in FAMILIES},'first_half':attempts,'first_half_counts':c1,'first_half_games':len(pre)}
 (ROOT/'frozen.json').write_text(json.dumps(frozen,indent=2))
 post,_,c2=collect(SPLIT+timedelta(days=1),END); slips,edge,raw=select(post,water,T); post_days=[str(d) for d in days(SPLIT+timedelta(days=1),END)]
 out={'frozen':frozen,'second_half':summary(slips,post_days),'second_half_games':len(post),'second_half_counts':c2,'edge_fair':distribution(edge),'edge_raw':distribution(raw),'baseline_first':baseline(START,SPLIT),'baseline_second':baseline(SPLIT+timedelta(days=1),END)}
 (ROOT/'results.json').write_text(json.dumps(out,indent=2)); print(json.dumps(out,indent=2))
if __name__=='__main__': main()
