#!/usr/bin/env python3
"""Rebuild c using dev-only race conditions and pre-race card ratings."""
import collections, json, re
from pathlib import Path
S = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
DATA = S/'hkjc-1213-fix-20261216/colab/work/data/replay_dev'
RESULTS = Path.home()/'WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/_research_old_season_results'
SOURCE = S/'hkjc-rating-manage-20261218-features.jsonl'
OUT = S/'hkjc-rating-manage-20261218-c-features.jsonl'
pattern = re.compile(r'[（(]\s*(\d{1,3})\s*[-–－]\s*(\d{1,3})\s*[）)]')
rows = [json.loads(s) for s in SOURCE.open()]
keys = sorted({(r['date'],r['meeting'],r['race']) for r in rows})
stats = collections.defaultdict(collections.Counter); bands = {}; cards = {}; reasons=collections.Counter()
for d,meeting,race in keys:
 assert '2020-09-01' <= d <= '2024-07-31'
 year=int(d[:4])-(int(d[5:7])<9); season=f'{year}/{str(year+1)[-2:]}'
 st=stats[season]; st['races']+=1
 p=RESULTS/f'{d}.json'
 if not p.exists(): reasons['no_result_file']+=1; continue
 obj=json.loads(p.read_text()); rr=obj.get(str(race))
 if not rr: reasons['no_result_race']+=1; continue
 venue={'ShaTin':'沙田','HappyValley':'跑馬地'}.get(meeting.split('_')[-1])
 if rr.get('racedate')!=d or not venue or rr.get('venue')!=venue or str(rr.get('race_no'))!=str(race): reasons['identity_mismatch']+=1; continue
 # Only the race-condition rows, not horse results or times.
 strings=[]
 for field in ('sectional_times','cumulative_times'):
  for line in rr.get(field,[]):
   if line and isinstance(line[0],str): strings.append(line[0])
 found={(int(m.group(1)),int(m.group(2))) for s in strings for m in pattern.finditer(s) if '米' in s}
 if len(found)!=1: reasons['absent_or_conflicting_band']+=1; continue
 upper,lower=next(iter(found))
 if upper<lower: reasons['invalid_band']+=1; continue
 bands[(d,meeting,race)]=(upper,lower); st['band']+=1
for r in rows:
 key=(r['date'],r['meeting'],r['race']); st=stats[f"{int(r['date'][:4])-(int(r['date'][5:7])<9)}/{str(int(r['date'][:4])-(int(r['date'][5:7])<9)+1)[-2:]}"]
 if key not in cards:
  files=list((DATA/key[1]).glob(f'* Race {key[2]} 排位表.md')); entries={}
  if len(files)==1:
   for block in re.split(r'(?m)^馬號:\s*',files[0].read_text())[1:]:
    n=re.match(r'(\d+)',block); rating=re.search(r'(?m)^評分:\s*(.*)$',block)
    if n and rating:
     try: entries[n.group(1)]=float(rating.group(1).strip())
     except ValueError: pass
  cards[key]=entries
 rat=cards[key].get(str(r['n'])); band=bands.get(key)
 r['arms']['c'] = 0<=rat-band[1]<=2 if rat is not None and band is not None else None
 st['runners']+=1; st['known']+=r['arms']['c'] is not None; st['positive']+=r['arms']['c'] is True
with OUT.open('w') as f:
 for row in rows: f.write(json.dumps(row,ensure_ascii=False)+'\n')
print(json.dumps({'seasons':stats,'reasons':reasons,'features':str(OUT)},ensure_ascii=False,indent=2))
