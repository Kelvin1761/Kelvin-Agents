#!/usr/bin/env python3
"""Count HKJC dev availability only; never read source files on/after cutoff."""
from collections import defaultdict
from pathlib import Path
import bisect, csv, gzip, json, re, sys

ROOT=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive')
CUTOFF='2024-08-01'
sys.path.insert(0, str(Path(__file__).resolve().parents[5]/'.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.barrier_trial import parse_trial_page

sources={}
p=ROOT/'scratch/racing-full/racing-stage1-hkjc-raw.csv.gz'
with gzip.open(p,'rt') as f:
 for row in csv.DictReader(f):
  day=row['date']
  if not ('2019-08-01'<=day<CUTOFF): raise ValueError('out of bounds')
  path=Path(row['raw__source'])
  if path.parent.name[:10]!=day: raise ValueError('date mismatch')
  sources[path]=day
ratings=defaultdict(list); runners=defaultdict(list); meetings={}
for path,day in sorted(sources.items(),key=lambda x:(x[1],str(x[0]))):
 text=path.read_text(encoding='utf-8')
 for b in re.split(r'(?m)^馬號:\s*',text)[1:]:
  h=re.search(r'(?m)^烙號:\s*([A-Z]\d{3})\s*$',b); rating=re.search(r'(?m)^評分:\s*(\d+)\s*$',b)
  if h:
   runners[day].append(h[1])
   if rating: ratings[h[1]].append((day,int(rating[1])))
 meetings[day]=path.parent
trials=defaultdict(list); trialstats=defaultdict(lambda:[0,0,0]); base=ROOT/'hkjc-history/raw/trials'
for path in sorted(base.glob('*.html.gz')):
 day=path.name[:10]
 if not ('2019-08-01'<=day<CUTOFF): continue
 text=gzip.open(path,'rt',encoding='utf-8').read()
 # Verify captured page's video dates, when present; do not accept mismatched dates.
 found=set(re.findall(r'type=brts&(?:amp;)?date=(\d{8})',text))
 if found and found!={day.replace('-','')}: continue
 groups=parse_trial_page(text); season=int(day[:4])-(int(day[5:7])<8)
 if 2020<=season<=2023:
  trialstats[season][0]+=1;trialstats[season][1]+=sum(len(g['rows'])>=2 for g in groups);trialstats[season][2]+=sum(r['time'] is not None for g in groups for r in g['rows'])
 for group in groups:
  codes=[r['code'] for r in group['rows']]
  if len(set(codes))<2: continue
  for code in set(codes): trials[code].append((day,tuple(x for x in codes if x!=code)))
for h in ratings: ratings[h].sort()
for h in trials: trials[h].sort()
out=defaultdict(lambda:defaultdict(int)); features={}
for day in sorted(meetings):
 season=int(day[:4])-(int(day[5:7])<8)
 if season not in range(2020,2024): continue
 o=out[season];o['race_days']+=1;o['runner_rows']+=len(runners[day])
 pdf=list(meetings[day].glob('*全日出賽馬匹資料*.md'))
 if pdf: o['pdf_days']+=1
 ntrial=nrated=0
 for h in runners[day]:
  tt=trials[h]; idx=bisect.bisect_left(tt,(day,))-1
  if idx<0: continue
  ntrial+=1; td,peers=tt[idx]
  values=[]
  for peer in peers:
   j=bisect.bisect_left(ratings[peer],(td,))-1
   if j>=0: values.append(ratings[peer][j][1])
  if values:
   nrated+=1
   features[day+'|'+h]=sum(values)/len(values)
 o['trial_runner_rows']+=ntrial;o['rated_peer_runner_rows']+=nrated
 if ntrial:o['trial_days']+=1
 if nrated:o['rated_peer_days']+=1
for s in range(2020,2024): print(s,dict(out[s]),'trial_page_days/group_count/timed_rows',trialstats[s])

if '--features' in sys.argv:
 Path(__file__).with_name('hkjc_02_features.json').write_text(json.dumps(features,sort_keys=True)+'\n')
