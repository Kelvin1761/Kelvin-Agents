#!/usr/bin/env python3
"""Exploratory cached-score screen; never a full-engine replay."""
import collections, copy, json, sys, os
from pathlib import Path
import numpy as np
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/'.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
import hkjc_replay_compare_v5 as v
S=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
OUT=S/'hkjc-wall-rank-20261218/screen'; OUT.mkdir(parents=True,exist_ok=True)
BASE=S/'hkjc-guest-measure-20261209/base_dev.jsonl'
FEATURES=S/'hkjc-rating-manage-20261218-features.jsonl'

def load():
 b=v.load(BASE); features={}
 for line in FEATURES.open():
  x=json.loads(line); key=(x['date'],x['meeting'],int(x['race']),int(x['n']))
  if key in features: raise ValueError(('duplicate feature',key))
  features[key]=x['arms']
 assert all('2020-09-01'<=r['date']<='2024-07-31' for r in b.values())
 return b,features

def apply(b,features,j,f):
 out=copy.deepcopy(b); matched=0
 for r in out.values():
  for h in r['horses']:
   x=features.get((r['date'],r['meeting'],int(r['race']),int(h['n'])))
   if x is not None:
    matched+=1; h['raw']+=j*(x['j'] is True)+f*(x['f'] if x['f'] is not None else 0)
  # Preserve original tie-break order.
  old={n:i for i,n in enumerate(r['picks'])}
  r['picks']=[h['n'] for h in sorted(r['horses'],key=lambda h:(-h['raw'],old.get(h['n'],999)))]
 return out,matched

def aggregate(rows):
 days=collections.defaultdict(lambda:np.zeros(2))
 for date,d,n in rows: days[date]+=np.array([d,n])
 a=np.array([days[k] for k in sorted(days)]); rng=np.random.default_rng(0)
 z=np.array([a[rng.integers(0,len(a),len(a))].sum(axis=0) for _ in range(2000)])
 return {'delta':float(a[:,0].sum()/a[:,1].sum()),'ci':np.percentile(z[:,0]/z[:,1],[2.5,97.5]).tolist(),'races':len(rows),'days':len(a)}

def main():
 if os.environ.get('WALL_REGENERATE_FEATURES') == '1':
  import coverage  # original EXP-20261218-04 computation; writes FEATURES
 b,features=load(); train=[k for k in b if v.season(b[k]['date'])==2020]; pb=v.fit([b[k] for k in train]); selected={}; tuning={}
 for arm,choices in [('J',[-.25,-.5,-1.]),('F',[.5,1.,2.])]:
  vals=[]
  for x in choices:
   c,_=apply(b,features,x if arm=='J' else 0,x if arm=='F' else 0); pc=v.fit([c[k] for k in train]); delta=sum(v.ll(c[k],pc)[0]-v.ll(b[k],pb)[0] for k in train)/sum(v.ll(b[k],pb)[1] for k in train); vals.append((delta,abs(x),x))
  selected[arm]=min(vals)[2]; tuning[arm]=vals
 result={'source':str(BASE),'features':str(FEATURES),'selection_in_sample':tuning,'selected':selected,'arms':{}}
 for arm,j,f in [('J',selected['J'],0),('F',0,selected['F']),('JF',selected['J'],selected['F'])]:
  c,matched=apply(b,features,j,f); rows=[]; seasons={}; changes=0
  for season in (2021,2022,2023):
   tr=[k for k in b if v.season(b[k]['date'])<season]; pb=v.fit([b[k] for k in tr]); pc=v.fit([c[k] for k in tr]); part=[]
   for k in v.dev_scored_keys(b,sorted(b)):
    if v.season(b[k]['date'])!=season: continue
    lb,n=v.ll(b[k],pb); lc,_=v.ll(c[k],pc); part.append((b[k]['date'],lc-lb,n)); changes+=b[k]['picks'][0]!=c[k]['picks'][0]
   seasons[str(season)]=aggregate(part); rows.extend(part)
  result['arms'][arm]={'j':j,'f':f,'matched':matched,'runners':sum(len(r['horses']) for r in b.values()),'overall':aggregate(rows),'seasons':seasons,'top1_changed':changes}
  with (OUT/f'{arm}.jsonl').open('w') as fp:
   for r in c.values(): fp.write(json.dumps(r,ensure_ascii=False)+'\n')
 (OUT/'result.json').write_text(json.dumps(result,indent=2)); print(json.dumps(result,indent=2))
if __name__=='__main__': main()
