import json,sys,statistics as st,collections
sys.path[:0]=['/private/tmp/wc-nba-lb/.agents/skills/nba','/private/tmp/wc-nba-lb/.agents/scripts']
from nba_engine import model as M
R=json.load(open(sys.argv[1])); f=lambda a,b:(1/a)/(1/a+1/b)
import inspect
g=[n for n in dir(M) if 'nb' in n]; print(g)
T=getattr(M,'nb_tail',None) or getattr(M,'nb_sf',None)
def P(mu,line,s):
    return M.nb_tail(int(line+.5),mu,M.nb_dispersion(mu,s))
def solve(p,line,s):
    a,b=.05,80
    for _ in range(50):
        m=(a+b)/2
        if P(m,line,s)<p:a=m
        else:b=m
    return a
out=[]
for r in R:
    if r['sl']==r['ll'] and False: continue
    a=solve(f(r['so'],r['su']),r['sl'],r['m']); b=solve(f(r['lo'],r['lu']),r['ll'],r['m']); mu=(a+b)/2
    ps,pl=P(mu,r['sl'],r['m']),P(mu,r['ll'],r['m'])
    e=[('S大',ps*r['so']-1),('S細',(1-ps)*r['su']-1),('L大',pl*r['lo']-1),('L細',(1-pl)*r['lu']-1)]
    k=max(e,key=lambda x:x[1]); out.append((k[1],k[0],r))
for name,sel in(('同線',[o for o in out if o[2]['sl']==o[2]['ll']]),('唔同線',[o for o in out if o[2]['sl']!=o[2]['ll']])):
    print(name,len(sel),{t:sum(o[0]>t for o in sel) for t in(0,.02,.04,.06)},'中位',round(st.median(o[0] for o in sel),4))
for o in sorted(out,key=lambda x:-x[0])[:6]: print(round(o[0],3),o[1],{k:o[2][k] for k in('day','player','m','sl','ll','so','su','lo','lu')})
