import ast,collections,csv,hashlib,json,math,re,datetime as dt
from pathlib import Path
OUT=Path('/private/tmp/racing-stage0b');p=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-debut-trainer-20261124/BASE.json'); raw=p.read_bytes();races=json.loads(raw)['races'];dates=sorted({r['date'] for r in races});cut=dates[-math.ceil(len(dates)*.15)-1]
dev=[r for r in races if r['date']<=cut]; del races
keys={(r['date'],r['meeting'],int(r['race'])) for r in dev}; assert len(keys)==len(dev)
clean={(r['date'],r['meeting'],int(r['race'])) for r in dev if r['date']>='2026-08-05' and sum(x['pos']<=3 for x in r['rows'])>=3 and any(x['pos']==1 for x in r['rows'])}
for filename, pool in [('au_base_dev_keys.csv',keys),('au_clean_eligible_base_dev_keys.csv',clean)]:
 with (OUT/filename).open('w',newline='') as f:
  w=csv.writer(f);w.writerow(['date','venue','race','meeting']);
  for date,meeting,num in sorted(pool):
   m=re.fullmatch(r'\d{4}-\d{2}-\d{2} (.+?)(?: Race \d+-\d+)?',meeting)
   if not m:raise ValueError(meeting)
   w.writerow([date,m.group(1),num,meeting])
print(json.dumps({'base_sha256':hashlib.sha256(raw).hexdigest(),'base_dev_last_date':cut,'base_dev_dates':len({r['date'] for r in dev}),'base_dev_races':len(dev),'clean_eligible_dev_races':len(clean),'rule':'base unique date latest ceil(15%) excluded; clean eligible subset only; historical clean not PIT guaranteed'}))
# Reuse original diagnostic token parser without importing/running its hard-coded main.
src=Path('docs/experiments/patches/racing_full/stage0/audit.py').read_text();tree=ast.parse(src)
funcs={n.name:ast.get_source_segment(src,n) for n in tree.body if isinstance(n,ast.FunctionDef)}
AU=Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/AU_Racing/Archive'); files={};rows=[];races=[];exclusions=[];coverage=[];race_coverage=[]
def read(p):return p.read_text(encoding='utf8')
exec(funcs['val']);exec(funcs['yes'])
s=funcs['au'].replace("for p in sorted(AU.glob(date+' *')):", "for p in sorted(list(AU.glob(date+' *')) + list(AU.parent.glob(date+' *'))):").replace("for date in ('2026-09-01','2026-09-02'):","for date in sorted({k[0] for k in keys}):")
s=s.replace("n=int(re.search(r'Race (\\d+)',card.name).group(1)); fp=", "n=int(re.search(r'Race (\\d+)',card.name).group(1));\n                if not re.search(r'Race \d+ Racecard\.md$',card.name) or (date,p.name,n) not in keys: continue\n                fp=")
assert 'not in keys' in s
exec(s); globals()['au']()
found={(x['date'],x['meeting'],x['race']) for x in races}; print(json.dumps({'matched_cards':len(found),'missing_cards':len(keys-found),'runners':len(rows),'missing_formguides':sum(not Path(r['history_source']).exists() for r in races)}))
by_meeting={(x['date'],x['race'],x['card_source']):x['meeting'] for x in races}
# Card paths uniquely identify venue; use source to recover race key.
def key(c):
 path=Path(c['source']);return (c['date'],path.parent.name,c['race'])
def grp(k):return 'clean_eligible_dev' if k in clean else 'older_or_ineligible_dev'
cc=collections.defaultdict(lambda:[0,0]);rc=collections.defaultdict(lambda:[0,0])
for c in coverage:
 k=key(c)
 for g in ('all_base_dev',grp(k)):
  a=cc[(g,c['field'])];a[0]+=c['present'];a[1]+=1
for c in race_coverage:
 k=key(c)
 for g in ('all_base_dev',grp(k)):
  a=rc[(g,c['field'])];a[0]+=c['present'];a[1]+=1
for name,data in [('au_field_coverage.csv',cc),('au_race_coverage.csv',rc)]:
 with (OUT/name).open('w',newline='') as f:
  w=csv.writer(f);w.writerow(['subset','field','present','denominator','percent']);
  for (g,field),(n,d) in sorted(data.items()):w.writerow([g,field,n,d,round(100*n/d,2) if d else ''])
with (OUT/'au_missing_card_keys.csv').open('w',newline='') as f:
 w=csv.writer(f);w.writerow(['date','meeting','race']);w.writerows(sorted(keys-found))
