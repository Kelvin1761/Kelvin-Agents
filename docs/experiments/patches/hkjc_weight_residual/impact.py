#!/usr/bin/env python3
"""Approximate additive PF weight impact using dev-only result rows and saved scores."""
import collections,json,sys
from pathlib import Path
import numpy as np
S=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch'); W=S/'hkjc-1213-fix-20261216/colab/work'
sys.path[:0]=[str(W/'repo/.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'),str(W/'repo')]
from hkjc_racing_engine import performance_figure as pf
R=pf.load_results(W/'data_root/Wong Choi Horse Race Analysis/HK_Racing')
assert (R.date <= '2024-07-31').all()
# Race effect exists only when a finite, within-3s finishing row entered its fit.
valid=set(R[R.beaten<=3].race.unique())
byhorse={code:g for code,g in R.groupby('code',sort=False)}
features=collections.defaultdict(dict)
for l in (S/'hkjc-weight-1218/features.jsonl').open():
 r=json.loads(l); features[(r['date'],r['meeting'],r['race'])][str(r['n'])]=r
sd=[]; xx=[]; yy=[]; centered=[]; top1=top3=covered=0
for l in (S/'hkjc-1213-fix-20261216/colab/results/base.jsonl').open():
 r=json.loads(l); assert '2020-09-01'<=r['date']<='2024-07-31'; k=(r['date'],r['meeting'],r['race']); fs=features.get(k)
 if not fs or 'horses' not in r: continue
 hs=r['horses']; nums=[str(h['n']) for h in hs]
 if len(set(nums))!=len(nums) or set(nums)!=set(fs): continue
 vals=[]
 for h,n in zip(hs,nums):
  f=fs[n]; g=byhorse.get((f['horse_id'] or '').rsplit('_',1)[-1]); delta=None
  if g is not None:
   recent=g[g.date < r['date']].tail(6).iloc[::-1]
   runs=[(0. if row.race in valid else float('nan'),row.w,row.km) for row in recent.itertuples()]
   delta=pf._wavg(runs,f['current'],2)
  vals.append(delta)
 available=[v for v in vals if v is not None]
 if not available: continue
 mean=np.mean(available); weights=np.array([(v-mean if v is not None else 0)*pf.BETA_FIG for v in vals]); scores=np.array([h['raw'] for h in hs]); sd.append(float(np.std(weights))); xx.extend(weights); yy.extend(scores); centered.extend(scores-scores.mean()); covered+=1
 # Saved raw scores include this contribution, but later live transforms are not replayed.
 order=sorted(range(len(hs)),key=lambda i:(-scores[i],int(nums[i]))); off=sorted(range(len(hs)),key=lambda i:(-(scores[i]-weights[i]),int(nums[i])))
 top1+=order[0]!=off[0];top3+=set(order[:3])!=set(off[:3])
assert covered > 0, 'No matched figures; do not report zeros'
out={'races':covered,'horses':len(xx),'median_field_sd':float(np.median(sd)),'mean_field_sd':float(np.mean(sd)),'correlation_pooled':float(np.corrcoef(xx,yy)[0,1]),'correlation_field_centered':float(np.corrcoef(xx,centered)[0,1]),'top1_approx':top1,'top3_approx':top3}
(S/'hkjc-weight-1218/impact_approx.json').write_text(json.dumps(out,indent=2)+'\n'); print(json.dumps(out))
