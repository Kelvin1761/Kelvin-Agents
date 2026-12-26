import csv,json,glob,os
from pathlib import Path
B=Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/auhist-impact-20261227')
def load(l):
    o={}
    for p in glob.glob(str(B/l/'*/*/Race_*_Auto_Scoring.csv')):
        k=Path(p).parent.parent.name; o[k]={r.get('horse_number') or r.get('Horse_No') or r.get('horse_no'):r for r in csv.DictReader(open(p,encoding='utf-8-sig'))}
    return o
a,b=load('old'),load('new'); k0=next(iter(a)); r0=next(iter(a[k0].values())); print(len(a),len(b),list(r0)[:14])
rk=[c for c in r0 if c.lower() in('rank','python_rank')][0]; ab=[c for c in r0 if 'ability' in c.lower() or c.lower() in('score','final_score')][0]; print(rk,ab)
hs=ch=top1=top2=top4=0; big=[]
for k in sorted(set(a)&set(b)):
    x,y=a[k],b[k]; hs+=len(x); 
    for n in x:
        d=float(y[n][ab])-float(x[n][ab]) if n in y else None
        if d is None or abs(d)>1e-6: ch+=1; big.append((round(d or 0,2),k,n,x[n].get('horse_name') or x[n].get('Horse_Name'),x[n][rk],y.get(n,{}).get(rk)))
    o=lambda z:[n for n in sorted(z,key=lambda n:float(z[n][rk]))]
    X,Y=o(x),o(y); top1+=X[0]!=Y[0]; top2+=set(X[:2])!=set(Y[:2]); top4+=set(X[:4])!=set(Y[:4])
print('場',len(set(a)&set(b)),'馬',hs,'分變',ch,'首選變',top1,'頭二變',top2,'頭四變',top4)
for r in sorted(big,key=lambda r:-abs(r[0]))[:14]: print(r)
