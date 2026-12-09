#!/usr/bin/env python3
"""Historical-only dev description: parse race-date headers first; decode dev races only."""
import json, math, mmap, re, sys
from pathlib import Path
p=Path(sys.argv[1]); out=Path(sys.argv[2])
pat=re.compile(rb'\{"meeting": "(?:[^"\\]|\\.)*", "date": "(\d{4}-\d\d-\d\d)", "race": \d+, "field": \d+, "rows": \[')
with p.open('rb') as f:
    with mmap.mmap(f.fileno(),0,access=mmap.ACCESS_READ) as mm:
        headers=[(m.start(),m.group(1).decode()) for m in pat.finditer(mm)]
        dates=sorted({d for _,d in headers})
        cutoff=dates[-max(1, math.ceil(len(dates)*.15))]
        races=[]
        for i,(start,d) in enumerate(headers):
            if not ('2026-08-05' <= d < cutoff): continue
            end=headers[i+1][0]-2 if i+1<len(headers) else len(mm)-2
            races.append(json.loads(mm[start:end]))
        out.write_text(json.dumps({'races':races}))
        print('historic dev',races[0]['date'],races[-1]['date'],'races',len(races),'cutoff',cutoff)
        print('example keys', list(races[0]['rows'][0]))
        for label, fn in [('debut',lambda h:h.get('prep_stage')=='debut'),('one_start',lambda h:h.get('career_starts')==1 and h.get('prep_stage')!='debut'),('established_2plus',lambda h:isinstance(h.get('career_starts'),(float,int)) and h.get('career_starts')>=2 and h.get('prep_stage')!='debut')]:
            rows=[(r,h) for r in races for h in r['rows'] if fn(h)]
            print(label,'n',len(rows),'top3',sum(h['pos']<=3 for r,h in rows),'rate',round(sum(h['pos']<=3 for r,h in rows)/max(1,len(rows)),4),'mean_form',round(sum(h['features']['form_score'] for r,h in rows)/max(1,len(rows)),2))
