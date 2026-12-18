#!/usr/bin/env python3
"""Dev-only exploratory coverage; no outcomes after the specified dev window."""
import collections, datetime as dt, gzip, json, re, sys, statistics
from pathlib import Path
ENGINE = Path(__file__).resolve().parents[4] / ".agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts"
sys.path.insert(0, str(ENGINE))
from hkjc_racing_engine.margins import to_lengths
S=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
DATA=S/'hkjc-1213-fix-20261216/colab/work/data'
LO,HI='2020-09-01','2024-07-31'
def num(x):
 try: return float(x)
 except (ValueError,TypeError): return None
def day(s):
 try: return dt.datetime.strptime(s,'%d/%m/%Y').date().isoformat()
 except (ValueError,TypeError): return None
profiles={}; trainers=collections.defaultdict(list)
with gzip.open(DATA/'horses_dev.jsonl.gz','rt') as f:
 for line in f:
  p=json.loads(line); hist=[]
  for r in p.get('runs',[]):
   d=day(r.get('date'))
   if not d or d>HI: continue
   hist.append((d,num(r.get('rating')),to_lengths(r.get('lbw'), many=8.0),r.get('trainer'),num(r.get('pos'))))
  hist.sort(key=lambda x:x[0],reverse=True); profiles[p['horse_id']]=hist
  for i,(d,rat,lbw,tr,pos) in enumerate(hist):
   old=next((x for x in hist[i+1:] if x[0]<d),None)
   if old and rat is not None and old[1] is not None and tr and pos is not None and rat<old[1]: trainers[tr].append((d,pos==1))
counts=collections.Counter(); cardcache={}; output=[]
with (S/'hkjc-weight-1218/features.jsonl').open() as f:
 for line in f:
  x=json.loads(line); d=x['date']; assert LO<=d<=HI
  key=(x['meeting'],x['race'])
  if key not in cardcache:
   files=list((DATA/'replay_dev'/key[0]).glob(f'* Race {key[1]} 排位表.md')); entries={}
   if len(files)==1:
    text=files[0].read_text(); m=re.search(r'(?m)^班次:\s*(.*)$',text); cls=m.group(1).strip() if m else ''
    for block in re.split(r'(?m)^馬號:\s*',text)[1:]:
     n=re.match(r'(\d+)',block)
     if not n: continue
     def field(name):
      z=re.search(rf'(?m)^{name}:\s*(.*)$',block); return z.group(1).strip() if z else None
     entries[n.group(1)]=(num(field('評分')),field('練馬師'),cls)
   cardcache[key]=entries
  rat,tr,cls=cardcache[key].get(str(x['n']),(None,None,'')); past=[v for v in profiles.get(x.get('horse_id'),[]) if v[0]<d]; counts['total']+=1
  def first(cur,h):
   if cur is None or len(h)<7 or any(v[1] is None for v in h[:7]): return None
   return cur<=max(v[1] for v in h[:6])-6 and h[0][1]>max(v[1] for v in h[1:7])-6
  a=first(rat,past); b=first(past[0][1],past[1:]) if past else None
  if rat is None: b=None
  # A class label alone does not identify a race's actual rating band.
  lower=None
  c=(0<=rat-lower<=2) if rat is not None and lower is not None else None
  dd=(past[0][2]>=5 and past[1][2]>=5 and rat<past[0][1]) if rat is not None and len(past)>=2 and past[0][1] is not None and all(v[2] is not None for v in past[:2]) else None
  e=((dt.date.fromisoformat(d)-dt.date.fromisoformat(past[0][0])).days>=60 and rat<=max(v[1] for v in past[:6])-6) if rat is not None and len(past)>=6 and all(v[1] is not None for v in past[:6]) else None
  th=[win for old,win in trainers.get(tr,[]) if old<d]; fval=sum(th)/len(th) if len(th)>=20 else None
  # Unknown historical finishing positions prevent identifying all prior successes.
  complete_positions=all(v[4] is not None for v in past)
  wins=[v for v in past if v[4] == 1]
  places=[v for v in past if v[4] is not None and 1 <= v[4] <= 3]
  g=rat-max(v[1] for v in wins) if rat is not None and complete_positions and wins and all(v[1] is not None for v in wins) else None
  h=rat-statistics.median(v[1] for v in places) if rat is not None and complete_positions and len(places)>=2 and all(v[1] is not None for v in places) else None
  i=(rat-past[2][1])*sum(1 <= v[4] <= 3 for v in past[:3]) if rat is not None and len(past)>=3 and past[2][1] is not None and all(v[4] is not None for v in past[:3]) else None
  j=(rat>=max(v[1] for v in places)+3 and all(v[4]>3 for v in past[:3])) if rat is not None and len(past)>=3 and complete_positions and places and all(v[1] is not None for v in places) else None
  values=dict(zip('abcdefghij',(a,b,c,dd,e,fval,g,h,i,j)))
  output.append({'date':d,'meeting':x['meeting'],'race':x['race'],'n':str(x['n']),'arms':values})
  for name,value in values.items():
   if value is not None: counts[name+'_known']+=1; counts[name+'_positive']+=bool(value)
out=S / 'hkjc-rating-manage-20261218-features.jsonl'
with out.open('w') as f:
 for row in output: f.write(json.dumps(row,ensure_ascii=False)+'\n')
print(json.dumps(counts,ensure_ascii=False,indent=2))
