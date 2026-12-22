"""Dev-only expanding historical score research. Read the source SQLite read-only."""
import bisect, json, math, random, sqlite3, sys
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path
import numpy as np
from scipy.optimize import minimize_scalar
from coverage import complete, stamp, old, serve_return_profile, CUTOFF

DB=sys.argv[1]
c=sqlite3.connect(Path(DB).resolve().as_uri()+'?mode=ro',uri=True); c.row_factory=sqlite3.Row
c.execute('PRAGMA query_only=ON'); c.execute('PRAGMA trusted_schema=OFF')
vs=defaultdict(list)
sql='''SELECT m.match_date,m.player_a_id a,m.player_b_id b,m.fixture_status,r.winner_player_id winner,r.score_json,NULL observed_at,NULL observation_kind FROM matches m JOIN match_results r ON r.match_id=m.id WHERE m.match_date < '2026-12-01' AND r.score_json IS NOT NULL UNION ALL SELECT m.match_date,m.player_a_id,m.player_b_id,m.fixture_status,r.winner_player_id,r.score_json,r.observed_at,r.observation_kind FROM matches m JOIN result_observations r ON r.match_id=m.id WHERE m.match_date < '2026-12-01' AND r.score_json IS NOT NULL AND (r.player_a_id IS NULL OR r.player_a_id=m.player_a_id) AND (r.player_b_id IS NULL OR r.player_b_id=m.player_b_id)'''
for r in c.execute(sql):
 if r['a']==r['b'] or r['fixture_status'] in ('DISPUTED','QUARANTINED','SUPERSEDED'): continue
 sets=complete(r['score_json'],r['winner'],r['a'],r['b'])
 if not sets: continue
 a,b=sorted((r['a'],r['b'])); sets=sets if a==r['a'] else tuple((y,x) for x,y in sets)
 vs[(r['match_date'],a,b)].append((r['winner'],sets,stamp(r['observed_at']) if r['observation_kind']=='OBSERVED' else None))
history=[]; lookup={}
for (day,a,b),vv in sorted(vs.items()):
 if len({(v[0],v[1]) for v in vv})!=1: continue
 winner,sets,_=vv[0]; times=[v[2] for v in vv if v[2]]; obs=min(times) if times else None
 ga=sum(x for x,y in sets); gb=sum(y for x,y in sets)
 row={'day':day,'a':a,'b':b,'y':int(winner==a),'share':ga/(ga+gb),'obs':obs}
 history.append(row); lookup[(day,a,b)]=row
ratings=defaultdict(list)
for r in c.execute("SELECT player_id,as_of_date,rating FROM player_elo_history WHERE surface='' AND as_of_date < '2026-12-01' ORDER BY player_id,as_of_date"):
 ratings[r[0]].append((r[1],r[2]))
def elo(pid,day):
 v=ratings[pid]; i=bisect.bisect_left(v,(day,-float('inf')))-1
 return v[i][1] if i>=0 else None
for r in history:
 a,b=elo(r['a'],r['day']),elo(r['b'],r['day'])
 r['pelo']=1/(1+10**((b-a)/400)) if a is not None and b is not None else None
# A model for share given Elo and realized winner, estimated on earlier months only.
months=sorted(set(r['day'][:7] for r in history)); histories={}
for mode in ('main','observed'):
 hist_by_player=defaultdict(list)
 for month in months:
  boundary=date.fromisoformat(month+'-01'); cutoff=(boundary-timedelta(days=2)).isoformat(); time=stamp(month+'-01T00:00:00Z')
  train=[r for r in history if r['day'][:7]<month and r['day']<=cutoff and r['pelo'] is not None and (mode=='main' or r['obs'] is not None and r['obs']<time)]
  if len(train)<30: continue
  X=np.array([[1,r['pelo']-.5,r['y']-.5] for r in train]); y=np.array([r['share'] for r in train])
  beta=np.linalg.lstsq(X,y,rcond=None)[0]
  for r in history:
   if r['day'][:7]!=month or r['pelo'] is None: continue
   residual=r['share']-float(np.dot([1,r['pelo']-.5,r['y']-.5],beta))
   hist_by_player[r['a']].append((r['day'],r['obs'],residual))
   hist_by_player[r['b']].append((r['day'],r['obs'],-residual))
 histories[mode]=hist_by_player
print('residual matches', {k:sum(len(x) for x in v.values())//2 for k,v in histories.items()},flush=True)
q='''SELECT m.id,m.match_date,m.player_a_id a,m.player_b_id b,m.start_time_utc start,t.name,
 p.selection_player_id,p.model_probability,p.created_at prediction,
 (SELECT o.player_a_odds FROM odds_snapshots o WHERE o.match_id=m.id AND o.player_a_odds>1 AND o.player_b_odds>1 AND o.fetched_at<m.start_time_utc AND o.created_at<m.start_time_utc AND o.market='match_winner' ORDER BY o.id LIMIT 1) oa,
 (SELECT o.player_b_odds FROM odds_snapshots o WHERE o.match_id=m.id AND o.player_a_odds>1 AND o.player_b_odds>1 AND o.fetched_at<m.start_time_utc AND o.created_at<m.start_time_utc AND o.market='match_winner' ORDER BY o.id LIMIT 1) ob
 FROM matches m JOIN tournaments t ON t.id=m.tournament_id JOIN predictions p ON p.id=(SELECT p2.id FROM predictions p2 WHERE p2.match_id=m.id AND p2.created_at<m.start_time_utc AND p2.model_probability>0 AND p2.model_probability<1 AND p2.selection_player_id IN (m.player_a_id,m.player_b_id) ORDER BY p2.id LIMIT 1)
 WHERE m.source_provider='sportsbet' AND m.match_date<'2026-12-01' AND m.created_at<m.start_time_utc AND m.created_at<? AND m.start_time_utc<? AND m.fixture_status='ACTIVE' '''
targets=[]
for r in c.execute(q,(CUTOFF,CUTOFF)):
 lv=old.level(r['name'] or '')
 if lv not in ('ITF','UTR') or not stamp(r['start']): continue
 a,b=sorted((r['a'],r['b'])); result=lookup.get((r['match_date'],a,b))
 if result is None: continue
 y=int(result['y'] if r['a']==a else not result['y'])
 p=r['model_probability'] if r['selection_player_id']==r['a'] else 1-r['model_probability']
 both=all(serve_return_profile(c,pid,r['match_date'],start_time=r['prediction']).is_usable for pid in (r['a'],r['b']))
 target={'day':r['match_date'],'lv':lv,'group':'complete' if both else 'missing','p':p,'y':y,'market':(1/r['oa'])/(1/r['oa']+1/r['ob']) if r['oa'] and r['ob'] else None,'obs':result['obs']}
 for mode in ('main','observed'):
  limit=(date.fromisoformat(r['match_date'])-timedelta(days=2)).isoformat(); st=stamp(r['prediction']); vals=[]
  for pid in (r['a'],r['b']):
   vals.append([v for day,obs,v in histories[mode][pid] if day<=limit and (mode=='main' or obs is not None and obs<st)])
  target[mode]=(sum(vals[0])/(len(vals[0])+5)-sum(vals[1])/(len(vals[1])+5),min(map(len,vals)))
 targets.append(target)
print('eligible targets',len(targets),flush=True)
def sig(z): return 1/(1+math.exp(-max(-30,min(30,z))))
def ll(p,y): return -math.log(max(1e-12,p if y else 1-p))
def evaluate(mode):
 rows=[]
 for month in sorted({r['day'][:7] for r in targets}):
  cutoff=(date.fromisoformat(month+'-01')-timedelta(days=2)).isoformat(); time=stamp(month+'-01T00:00:00Z')
  train=[r for r in targets if r['day'][:7]<month and r['day']<=cutoff and (mode=='main' or r['obs'] is not None and r['obs']<time)]
  if len(train)<30: continue
  def loss(b):
   return sum(ll(sig(math.log(r['p']/(1-r['p']))+b*r[mode][0]),r['y']) for r in train)
  coef=minimize_scalar(loss,bounds=(-20,20),method='bounded').x
  for r in targets:
   if r['day'][:7]!=month: continue
   p1=sig(math.log(r['p']/(1-r['p']))+coef*r[mode][0]); rows.append({**r,'delta':ll(p1,r['y'])-ll(r['p'],r['y']),'coef':coef,'p1':p1})
 def summary(rs):
  if not rs: return None
  by=defaultdict(list)
  for r in rs: by[r['day']].append(r['delta'])
  days=list(by); rng=random.Random(20261222); samples=[]
  for _ in range(2000):
   picked=[rng.choice(days) for d in days]; samples.append(sum(sum(by[d]) for d in picked)/sum(len(by[d]) for d in picked))
  samples.sort(); return {'n':len(rs),'days':len(days),'delta':sum(r['delta'] for r in rs)/len(rs),'ci':[samples[49],samples[1949]],'gap_before':sum(ll(r['p'],r['y'])-ll(r['market'],r['y']) for r in rs)/len(rs) if all(r['market'] is not None for r in rs) else None,'gap_after':sum(ll(r['p1'],r['y'])-ll(r['market'],r['y']) for r in rs)/len(rs) if all(r['market'] is not None for r in rs) else None,'monthly':{m:sum(r['delta'] for r in rs if r['day'][:7]==m)/sum(r['day'][:7]==m for r in rs) for m in sorted({r['day'][:7] for r in rs})}}
 return {k:summary([r for r in rows if pred(r)]) for k,pred in {'all':lambda r:True,'missing':lambda r:r['group']=='missing','complete':lambda r:r['group']=='complete','ITF':lambda r:r['lv']=='ITF','UTR':lambda r:r['lv']=='UTR','market':lambda r:r['market'] is not None}.items()}
print(json.dumps({mode:evaluate(mode) for mode in ('main','observed')},indent=2))
