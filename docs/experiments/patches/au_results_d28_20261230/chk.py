# -*- coding: utf-8 -*-
import csv,json,os,re,sys
sys.path[:0]=['/Users/imac/wongchoi-scheduler','/Users/imac/wongchoi-scheduler/.agents/skills/shared_racing/scripts','/Users/imac/wongchoi-scheduler/.agents/skills/au_racing/au_daily_auto']
import au_betting as B; from pathlib import Path
R=Path(os.path.expanduser('~/WongChoiData/Wong Choi Horse Race Analysis/AU_Racing'))
rd=lambda p:[tuple(r) for r in csv.reader(open(p,encoding='utf-8-sig'))]
o,n=rd(R/'AU_Historical_Raw_Race_Results.csv'),rd('t/r.csv'); P=json.load(open('plan.json'))['meetings']
g={(m[:10],re.match(r'\S+ (.+?) Race ',m)[1],int(r)) for m,x in P.items() for r in x['races']}
add=set(n)-set(o); print('舊行全在',set(o)<=set(n),'新行',len(add),'唔屬目標場',[a[:4] for a in add if (a[0],a[1],int(a[2])) not in g][:9],sum((a[0],a[1],int(a[2])) not in g for a in add))
C=json.load(open('/Users/imac/wongchoi-scheduler/.agents/skills/shared_racing/resources/roi_corrections.json'))['corrections']
drop=[]
for c in C:
    k=(c['date'],c['venue'],c['race'])
    if k not in g: continue
    m=next(x for x in P if x.startswith(c['date']+' '+c['venue']+' Race '))
    def one(root):
        x=B.settle_data(c['date'],folders=[root/m]) or {}; b=[h for r in x.get('rows',[]) for h in r['bets'] if h[0]==c['race'] and h[1]==c['horse']]; h=[h[2] for r in x.get('rows',[]) for h in r['hits'] if h[0]==c['race'] and h[1]==c['horse']]
        return len(b),len(h),(sum(h)-len(b))
    a,b=one(R/'Archive'),one(Path('t/arch')); d=round(b[2]-a[2],4); ok=abs(d-c['d_pnl'])<.006 and b[0]-a[0]==c['d_bets']
    print('拎走' if ok else '保留？',k,c['horse'],c['group'],'更正',c['d_pnl'],'新舊差',b[0]-a[0],d); 
    if ok: drop.append(c)
print(len(drop),sum(c['d_pnl'] for c in drop)); json.dump(drop,open('drop.json','w'),ensure_ascii=False)
