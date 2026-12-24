import sys,pandas as pd,numpy as np
K=['date','game','player','stat','line']
a,s,s2=[pd.read_csv(sys.argv[1]+'/'+f) for f in('dev.csv','dev_p_s.csv','dev_p_s2.csv')]
d=a.merge(s[K+['p_final']].rename(columns={'p_final':'S'}),on=K,validate='1:1').merge(s2[K+['p_final']].rename(columns={'p_final':'S2'}),on=K,validate='1:1')
d['q']=(1/d.over)/(1/d.over+1/d.under)
def ll(p): p=p.clip(.01,.99); return -np.where(d.y==1,np.log(p),np.log(1-p))
for c in('q','m','S','S2','p_final'): d['L'+c]=np.where(d[c].notna(),ll(d[c].fillna(.5)),np.nan)
def b(x,A,B):
    g=(x['L'+A]-x['L'+B]).groupby(x.date).agg(['sum','size']).to_numpy(); r=np.random.default_rng(1).integers(0,len(g),(2000,len(g))); t=g[r].sum(1)
    return '%s-%s n=%d days=%d %+.5f [%+.5f,%+.5f]'%(A,B,len(x),len(g),g[:,0].sum()/g[:,1].sum(),*np.percentile(t[:,0]/t[:,1],[2.5,97.5]))
for ref in('S','S2'):
    x=d.dropna(subset=[ref,'p_final']); print(ref,{c:round(x['L'+c].mean(),5) for c in('q','m',ref,'p_final')}); print(b(x,'m',ref)); print(b(x,ref,'q')); print(b(x,'m','q'))
    for st,g in x.groupby('stat'): print('  ',st,b(g,'m',ref))
