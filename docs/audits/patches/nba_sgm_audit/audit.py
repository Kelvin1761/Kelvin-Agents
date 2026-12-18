"""Descriptive dev-only tracking audit; input allowlist is deliberately hard-coded."""
import json, math, random, sys, tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path[:0] = [str(ROOT / 'Horse_Racing_Dashboard'), str(ROOT / '.agents/skills/nba')]
from backend.services import nba_tracking as t

DAYS = ('2026-10-25', '2026-10-26', '2026-10-27', '2026-10-28')
DATA = Path.home() / 'WongChoiData'

def wilson(k,n):
 if not n: return None
 z=1.959963984540054; p=k/n; a=1+z*z/n; m=(p+z*z/(2*n))/a; h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/a
 return [round(100*(m-h),1),round(100*(m+h),1)]
def group(rows):
 n=len(rows); k=sum(r['hit'] for r in rows); ps=[r['p'] for r in rows if isinstance(r.get('p'),(int,float))]
 return {'n':n,'hit':k,'rate_pct':round(100*k/n,1) if n else None,'wilson95_pct':wilson(k,n),'p_n':len(ps),'p_mean_pct':round(100*sum(ps)/len(ps),1) if ps else None}

def main():
 with tempfile.TemporaryDirectory() as tmp:
  tmp=Path(tmp); source=tmp/'analysis'; source.mkdir(); lr=tmp/'market'; (lr/'ledger').mkdir(parents=True)
  for day in DAYS:
   folder=DATA/'Wong Choi NBA Analysis'/f'{day} NBA Analysis'; ledger=DATA/'NBA_Market_Eval/ledger'/f'{day}.jsonl'
   if folder.exists(): (source/folder.name).symlink_to(folder, target_is_directory=True)
   if ledger.exists(): (lr/'ledger'/ledger.name).symlink_to(ledger)
  # These unrelated summaries read live state; exclude them from a dev-only audit.
  t._featured_forward_counts=lambda: {}; t._featured_v2=lambda *a: {}; t._recal_forward=lambda *a: {}; t._bet_return_days=lambda *a: []
  out=t.build_tracking([source],lr,t._firewall(),cache_dir=tmp/'cache',clv_cache_dir=tmp/'cache')
  slips=[]; legs=[]; states=defaultdict(int)
  for row in out['records']:
   states[row.get('state')]+=1
   if row.get('state') not in ('won','lost'): continue
   slip={'day':row['day'],'hit':row['state']=='won','p':row.get('model_probability'),'profit':row.get('profit'),'odds':row.get('odds')}; slips.append(slip)
   sc=source/f"{row['day']} NBA Analysis"/'_prediction_snapshots'/row['snapshot_id']/f"Game_{row['game_tag']}_Full_Analysis.md.market_legs.json"
   try: side=json.loads(sc.read_text()); priced={t._key(row['game_tag'],x):x for x in side.get('legs',[]) if isinstance(x,dict)}
   except (OSError,ValueError): priced={}
   for leg in row['legs']:
    if leg.get('state') not in ('won','lost'): continue
    orig=priced.get(t._key(row['game_tag'],leg),{}); p=orig.get('p_final')
    legs.append({'hit':leg['state']=='won','p':p,'family':leg.get('market') or leg.get('stat'), 'line':leg.get('line'),'minutes_l10':orig.get('minutes_l10')})
  bins=defaultdict(list); families=defaultdict(list); roles=defaultdict(list); lines=defaultdict(list); sbins=defaultdict(list)
  for x in legs:
   if isinstance(x['p'],(int,float)): bins[f"{int(x['p']*10)*10:02d}-{min(100,int(x['p']*10)*10+10):02d}%"].append(x)
   families[str(x['family'])].append(x)
   m=x['minutes_l10']; roles['L10 >=32 min' if isinstance(m,(float,int)) and m>=32 else 'L10 25-<32 min' if isinstance(m,(float,int)) and m>=25 else 'L10 <25 min' if isinstance(m,(float,int)) else 'unknown'].append(x)
   line=x['line']; lines[f"{x['family']} {line:g}+" if isinstance(line,(float,int)) else f"{x['family']} unknown"].append(x)
  for x in slips:
   p=x['p']
   if isinstance(p,(float,int)) and 0<=p<=1: sbins[f"{int(p*10)*10:02d}-{min(100,int(p*10)*10+10):02d}%"].append(x)
  rng=random.Random(20261218); draws=[]; days=sorted({x['day'] for x in slips})
  for _ in range(10000):
   sample=[x for day in rng.choices(days,k=len(days)) for x in slips if x['day']==day]
   draws.append(100*sum(x['profit'] for x in sample)/len(sample))
  draws.sort()
  print(json.dumps({'roi_day_bootstrap_pct':[round(draws[249],1),round(draws[9749],1)],'sample_days':len(days),'scope':DAYS,'warnings':out['warnings'],'states':states,'slips':group(slips),'slip_profit':sum(x['profit'] for x in slips if isinstance(x['profit'],(int,float))),'legs':group(legs),'leg_bins':{k:group(v) for k,v in sorted(bins.items())},'slip_bins':{k:group(v) for k,v in sorted(sbins.items())},'families':{k:group(v) for k,v in families.items()},'roles_proxy':{k:group(v) for k,v in roles.items()},'lines':{k:group(v) for k,v in sorted(lines.items())}},ensure_ascii=False,indent=2))
if __name__=='__main__': main()
