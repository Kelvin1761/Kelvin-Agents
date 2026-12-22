"""Retrospective exploratory analysis, explicitly limited to previously opened dates."""
import collections, json, math, sys
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from scipy.optimize import brentq
R=Path(__file__).resolve().parents[4]; sys.path[:0]=[str(R/'.agents/skills/nba'),str(R/'.agents/scripts')]
from nba_engine import featured as F
from nba_engine.legs import MARKET
from nba_engine.featured_strategy_shadow import signed_buffer
from nba_daily_auto import nba_ou_sgm as S
W=Path.home()/'WongChoiData'; stat={v:k for k,v in MARKET.items()}; rows=[]; counts=collections.Counter(); rng=np.random.default_rng(20261222)
for led in sorted((W/'NBA_Market_Eval/ledger').glob('2026-*.jsonl')):
 day=led.stem
 if not '2026-11-05' <= day <= '2026-12-21': continue
 act={}; statuses=collections.defaultdict(set); paths=set()
 for l in led.open():
  r=json.loads(l)
  if r.get('row_type')!='settlement': continue
  counts['settlement_'+str(r.get('outcome'))]+=1
  statuses[(r.get('game_tag'),r.get('player'),r.get('market'))].add(str(r.get('outcome'))+':'+str(r.get('void_reason')))
  if r.get('results_path'): paths.add(r['results_path'])
  if r.get('outcome') in ('hit','miss') and isinstance(r.get('actual'),(int,float)): act[(r['game_tag'],r['player'],r['market'])]=r
 root=W/'Wong Choi NBA Analysis'/f'{day} NBA Analysis'; result={}
 for path in paths:
  p=root/Path(path).name
  if not p.exists(): continue
  for g in json.loads(p.read_text()).get('games',[]):
   tag=g['away']['team']+'_'+g['home']['team']; result[tag]=g
 snaps=[]
 for m in (root/'_prediction_snapshots').glob('*/manifest.json'):
  j=json.loads(m.read_text())
  if j.get('snapshot_role')=='production': snaps.append((j['created_at'],m.parent,j))
 if not snaps or not act: counts['missing_snapshot_or_results']+=1; continue
 _,d,j=min(snaps,key=lambda x:x[0])
 for tag in j.get('game_tags') or []:
  try: side=json.loads((d/f'Game_{tag}_Full_Analysis.md.market_legs.json').read_text()); odds=json.loads((d/f'Sportsbet_Odds_{tag}.json').read_text())
  except OSError: counts['missing_files']+=1; continue
  legs=side['legs']; indexed=collections.defaultdict(list)
  for x in legs: indexed[(x.get('player'),x.get('market'),x.get('line'))].append(x)
  model=[SimpleNamespace(player=x['player'],stat=stat[x['market']],line=x['line'],team=x.get('team'),p_final=x.get('p_final'),availability=x.get('availability')) for x in legs if x.get('market') in stat and len(indexed[(x.get('player'),x.get('market'),x.get('line'))])==1 and isinstance(x.get('p_final'),(int,float)) and 0<=x['p_final']<=1]
  eligible={(x['player'],x['market'],x['ou_line']) for x in S.legs_for_arm(odds,side,S.BUFFER) if x['side']=='over'}
  for c in F.candidates(odds,model):
   if c['side']!='over' or abs(c['ou_line']%1-.5)>1e-8: continue
   counts['eligible_two_way_before_settlement']+=1
   a=act.get((tag,c['player'],c['market']))
   if not a:
    counts['no_valid_settlement']+=1
    counts['missing_cause_'+','.join(sorted(statuses.get((tag,c['player'],c['market']),{'no_ledger_row'})))]+=1
    continue
   x=indexed[(c['player'],c['market'],c['milestone_line'])][0]; e=(x.get('explain') or {}).get('expect') or {}; buf=signed_buffer(c,legs,require_ratio=True)
   ratio=(x.get('minutes_ratio_m3') if str(x.get('probability_model_id','')).startswith('nba_engine:ms2m3:') else x.get('minutes_ratio_m2') if str(x.get('probability_model_id','')).startswith('nba_engine:ms2m2:') else x.get('minutes_ratio'))
   minute=a.get('minutes'); minute=(float(minute.split(':')[0])+float(minute.split(':')[1])/60 if isinstance(minute,str) and ':' in minute else None)
   g=result.get(tag); status=(g or {}).get('scoreboard_status_text'); ot=('OT' in status.upper()) if status else None
   rows.append(dict(**c,day=day,tag=tag,y=int(a['actual']>c['ou_line']),actual=a['actual'],mu=e.get('mu'),predmin=e.get('minutes'),ratio=ratio,minute=minute,home=c.get('team')==tag.split('_')[-1 if True else 0],ot=ot,buffer=buf,eligible=(c['player'],c['market'],c['ou_line']) in eligible))
print('COUNTS',dict(counts),'rows',len(rows),'days',len(set(r['day'] for r in rows)),'games',len(set((r['day'],r['tag']) for r in rows)))
print('date range',min(r['day'] for r in rows),max(r['day'] for r in rows),'duplicates',len(rows)-len(set((r['day'],r['tag'],r['player'],r['market'],r['ou_line']) for r in rows)))
days=sorted(set(r['day'] for r in rows)); mid=days[len(days)//2]; print('split',mid,'day counts',len(days)//2,len(days)-len(days)//2)
def ci(rs,vals):
 if not rs: return 'NA'
 d,idx=np.unique([r['day'] for r in rs],return_inverse=True); v=np.asarray(vals); sums=np.bincount(idx,weights=v); n=np.bincount(idx); picks=rng.integers(0,len(d),(5000,len(d))); b=sums[picks].sum(1)/n[picks].sum(1)
 return f'{v.mean():+.4f} [{np.quantile(b,.025):+.4f},{np.quantile(b,.975):+.4f}]'
def cal(label,rs):
 if not rs:return
 y=np.array([r['y'] for r in rs]); p=np.array([r['p_model'] for r in rs]); q=np.array([r['p_fair'] for r in rs]); print(label,'n',len(rs),'days',len(set(r['day'] for r in rs)),f'y {y.mean():.4f} model {p.mean():.4f} market {q.mean():.4f}','y-model',ci(rs,y-p),'y-market',ci(rs,y-q))
for m in ['pts','reb','ast','fg3m']:
 rs=[r for r in rows if r['market']==m]; cal('CAL '+m,rs)
 good=[r for r in rs if isinstance(r['mu'],(int,float)) and r['mu']>0 and isinstance(r['ratio'],(int,float)) and r['ratio']>0]; print('MU',m,'valid',len(good),'missing',len(rs)-len(good))
 if not good: continue
 cuts=np.quantile([r['mu']*r['ratio'] for r in good],[1/3,2/3]); rcuts=np.quantile([r['ratio'] for r in good],[1/3,2/3]); print('cut mu_effective',cuts,'ratio',rcuts)
 groups={'all':good,'first':[r for r in good if r['day']<mid],'last':[r for r in good if r['day']>=mid], 'home':[r for r in good if r['home']], 'away':[r for r in good if not r['home']]}
 for name,key,cs in [('mu','effective',cuts),('ratio','ratio',rcuts)]:
  for i in range(3): groups[f'{name}_tertile_{i+1}']=[r for r in good if np.searchsorted(cs,r['mu']*r['ratio'] if key=='effective' else r['ratio'],side='right')==i]
 for label,g in groups.items():
  if not g: continue
  err=np.array([r['actual']-r['mu']*r['ratio'] for r in g]); raw=np.array([r['actual']-r['mu'] for r in g]); print('ERR',m,label,'n',len(g),'effective_mean',round(err.mean(),4),'effective_median',round(float(np.median(err)),4),'raw_mu_mean',round(raw.mean(),4),'raw_mu_median',round(float(np.median(raw)),4))
 for label,g in [('all',good),('no_ot',[r for r in good if r['ot'] is False]),('ot',[r for r in good if r['ot'] is True])]:
  g=[r for r in g if r['minute'] is not None and r['minute']>0 and isinstance(r['predmin'],(int,float)) and r['predmin']>0]
  if not g: continue
  ar=np.array([r['actual']/(r['mu']*r['ratio']) for r in g]); mr=np.array([r['minute']/(r['predmin']*r['ratio']) for r in g]); rate=ar/mr
  print('DECOMP',m,label,'n',len(g),'actual/effective_mu',round(ar.mean(),4),'minutes_ratio',round(mr.mean(),4),'rate_ratio',round(rate.mean(),4),'product_mean',round(np.mean(mr*rate),4),'missing_ot_status',sum(r['ot'] is None for r in good))
 for label,rs2 in [('under_half_predmin',[r for r in good if r['minute'] is not None and r['predmin'] and r['minute']<.5*r['predmin']*r['ratio']]),('others',[r for r in good if r['minute'] is not None and r['predmin'] and r['minute']>=.5*r['predmin']*r['ratio']])]: cal('EARLY '+m+' '+label,rs2)
# Intercept fit by market; chronological 2-way cross evaluation, no selection using tested half.
def logit(p): p=np.clip(p,1e-6,1-1e-6); return np.log(p/(1-p))
def sigmoid(x): return 1/(1+np.exp(-x))
for m in ['pts','reb','ast','fg3m']:
 for trainfirst in [True,False]:
  train=[r for r in rows if r['market']==m and (r['day']<mid)==trainfirst]; test=[r for r in rows if r['market']==m and (r['day']<mid)!=trainfirst]
  if not train or not test: continue
  y=np.array([r['y'] for r in train]); l=logit(np.array([r['p_model'] for r in train])); b=brentq(lambda z: np.sum(sigmoid(l+z)-y),-20,20)
  yy=np.array([r['y'] for r in test]); p=np.clip(np.array([r['p_model'] for r in test]),1e-6,1-1e-6); q=np.clip(np.array([r['p_fair'] for r in test]),1e-6,1-1e-6); pc=sigmoid(logit(p)+b)
  ll=lambda z: -(yy*np.log(z)+(1-yy)*np.log(1-z))
  print('CROSS',m,'train', 'first' if trainfirst else 'last','train_n',len(train),'test_n',len(test),'intercept',round(b,5),'ll current',round(ll(p).mean(),5),'cal',round(ll(pc).mean(),5),'market',round(ll(q).mean(),5),'cal-current',ci(test,ll(pc)-ll(p)),'cal-market',ci(test,ll(pc)-ll(q)))
print('BUFFER existing eligible over',sum(r['eligible'] for r in rows),'known buffer',sum(r['buffer'] is not None for r in rows),'logit-only change to buffer eligibility 0: neither mu nor NB median changes')
