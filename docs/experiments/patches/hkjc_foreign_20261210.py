import sys,json,re,glob,collections,os
import numpy as np
from pathlib import Path
sys.path.insert(0,'.agents/skills/hkjc_racing/hkjc_reflector/scripts')
import hkjc_replay_compare_v5 as v
base=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history')
path=base/'analysis/replay_all/v4/cons/base_live_20261122.jsonl'
rows=[]
with path.open() as f:
 for line in f:
  x=json.loads(line); d=x.get('date','')
  if 'horses' in x and '2020-09-01' <= d <= '2024-07-31': rows.append(x)
params={s:v.fit([x for x in rows if v.season(x['date'])<s and sum(bool(h['pos'] and h['pos']<=3) for h in x['horses'])>=3]) for s in (2021,2022,2023)}
allr=[]; missing=0
for x in rows:
 s=v.season(x['date'])
 if s not in params or sum(bool(h['pos'] and h['pos']<=3) for h in x['horses'])<3: continue
 folder=base/'replay_all'/x['meeting']; files=list(folder.glob(f"* Race {x['race']} 排位表.md"))
 if not files: continue
 txt=files[0].read_text(); blocks=re.split(r'(?m)^馬號:\s*',txt)[1:]; mapping={}
 for b in blocks:
  n=re.match(r'(\d+)',b); brand=re.search(r'(?m)^烙號:\s*([A-Z])(\d{1,3})',b)
  if n and brand: mapping[int(n.group(1))]=int(brand.group(2))>=800
 if not any(mapping.values()): continue
 hs=[h for h in x['horses'] if h['pos']]; mean=np.mean([h['raw'] for h in hs]); a,b,g=params[s]; n=len(hs)
 facts=list(folder.glob(f"* Race {x['race']} Facts.md")); ft=facts[0].read_text() if facts else ''
 for h in hs:
  num=h['n']
  if num not in mapping: missing+=1; continue
  mm=re.search(rf'(?ms)^### 馬號 {num}\s*[—-].*?(?=^### 馬號 |\Z)',ft)
  has=bool(mm and '🌍 **海外賽績 (來自 PDF):**' in mm.group())
  p=1/(1+np.exp(-(a+b*(h['raw']-mean)+g*v.field_logit(n))))
  allr.append(dict(date=x['date'],race=x['race'],n=num,foreign=mapping[num],pdf=has,p=p,hit=int(h['pos']<=3),rank=x['picks'].index(num)+1 if num in x['picks'] else None,pos=h['pos']))
print('rows',len(allr),'missing identity',missing,'race',len(set((r['date'],r['race']) for r in allr)))
rng=np.random.default_rng(42)
for label,select in [('foreign',lambda r:r['foreign']),('local_same_races',lambda r:not r['foreign']),('foreign_pdf',lambda r:r['foreign'] and r['pdf']),('foreign_no_pdf',lambda r:r['foreign'] and not r['pdf'])]:
 arr=[r for r in allr if select(r)]; groups=collections.defaultdict(list)
 for r in arr: groups[r['date']].append(r)
 dates=list(groups); reps=[]
 if not arr: print(label,'n=0');continue
 for _ in range(2000):
  sample=rng.choice(dates,len(dates),replace=True); rs=[r for d in sample for r in groups[d]]; reps.append(np.mean([r['hit']-r['p'] for r in rs])*100)
 print(label,'n',len(arr),'days',len(dates),'races',len(set((r['date'],r['race']) for r in arr)),'pred',round(np.mean([r['p'] for r in arr])*100,2),'actual',round(np.mean([r['hit'] for r in arr])*100,2),'residual',round(np.mean([r['hit']-r['p'] for r in arr])*100,2),'CI',np.round(np.percentile(reps,[2.5,97.5]),2),'top3selected',sum(r['rank'] and r['rank']<=3 for r in arr))
