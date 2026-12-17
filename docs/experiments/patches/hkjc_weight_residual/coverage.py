#!/usr/bin/env python3
"""Dev-only HKJC weight field coverage, matched to the previous experiment."""
import collections, datetime as dt, gzip, json, re
from pathlib import Path
S = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch')
DATA = S/'hkjc-1213-fix-20261216/colab/work/data'
BASE = S/'hkjc-1213-fix-20261216/colab/results/base.jsonl'
ROWS = S/'benter-miss-hyp-20261216/hkjc_rows.jsonl'
LO, HI = '2020-09-01', '2024-07-31'
profiles = {}
with gzip.open(DATA/'horses_dev.jsonl.gz','rt') as f:
    for line in f:
        p=json.loads(line); runs=[]
        for run in p.get('runs',[]):
            try: day=dt.datetime.strptime(run['date'],'%d/%m/%Y').date().isoformat()
            except (KeyError, ValueError): continue
            if day > HI: continue
            runs.append((day,run.get('actual_wt')))
        profiles[p['horse_id']]=sorted(runs,reverse=True)
base={}
with BASE.open() as f:
    for line in f:
        r=json.loads(line)
        assert LO <= r['date'] <= HI
        if 'horses' in r: base[(r['date'],r['meeting'],r['race'])]=r
rows=collections.defaultdict(list)
with ROWS.open() as f:
    for line in f:
        r=json.loads(line); assert LO <= r['date'] <= HI
        rows[(r['date'],r['meeting'],r['race'])].append(r)
counts=collections.Counter(); features=[]
for (day,meeting,race), rs in sorted(rows.items()):
    b=base[(day,meeting,race)]; hs={str(h['n']):h for h in b['horses']}; ns=[str(h['n']) for h in rs]
    if len(hs)!=len(b['horses']) or len(set(ns))!=len(ns) or set(hs)!=set(ns): continue
    files=list((DATA/'replay_dev'/meeting).glob(f'* Race {race} 排位表.md'))
    if len(files)!=1: counts['missing_cards']+=1; continue
    text=files[0].read_text(); entries={}
    for block in re.split(r'(?m)^馬號:\s*',text)[1:]:
        n=re.match(r'(\d+)',block)
        if not n: continue
        def field(name):
            m=re.search(rf'(?m)^{re.escape(name)}:\s*(.*)$',block)
            return m.group(1).strip() if m else None
        entries[n.group(1)]={k:field(k) for k in ('負磅','HKJC馬匹ID','見習減磅')}
    for h in rs:
        n=str(h['n']); e=entries.get(n,{})
        def number(s):
            try:
                x=float(s)
                return x if 70 <= x <= 160 else None
            except (TypeError,ValueError): return None
        weight=number(e.get('負磅')); past=next((number(w) for d,w in profiles.get(e.get('HKJC馬匹ID'),[]) if d<day),None)
        counts['horses']+=1; counts['current']+=weight is not None; counts['previous']+=past is not None; counts['claim']+=e.get('見習減磅') is not None
        features.append(dict(date=day,meeting=meeting,race=race,n=n,current=weight,previous=past,horse_id=e.get('HKJC馬匹ID'),score=h['raw']))
    counts['races']+=1
out=S/'hkjc-weight-1218'; out.mkdir(parents=True,exist_ok=True)
(out/'features.jsonl').write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in features))
print(json.dumps(counts,ensure_ascii=False))
