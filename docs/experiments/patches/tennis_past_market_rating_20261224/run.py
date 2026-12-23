import sys,json,re,collections,math,sqlite3  # noqa: E401
src=open('/Users/imac/wongchoi-scheduler/docs/experiments/patches/tennis_elo_shadow_forward_20261224/win.py').read()
src=src[:src.index("ns['run_shadow_report']")].replace("__import__('pathlib').Path(__file__).with_name('tune_elo_backbone_4a3b667b.py')","__import__('pathlib').Path('/Users/imac/wongchoi-scheduler/docs/experiments/patches/tennis_elo_shadow_forward_20261224/tune_elo_backbone_4a3b667b.py')")
ns = {}  # exec 會重新填返
exec(src); import numpy as np
ns['HOLDOUT_START']='2026-07-01'; rows=[r for r in ns['load_holdout']('/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db') if str(r['match_date'])<='2026-12-23']
DB='/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db'; c=sqlite3.connect(f'file:{DB}?mode=ro',uri=True)
q="""select o.match_id,m.match_date,m.player_a_id,m.player_b_id,o.player_a_odds,o.player_b_odds,o.fetched_at,m.start_time_utc from odds_snapshots o join matches m on m.id=o.match_id
 where o.id in (select min(id) from odds_snapshots where player_a_odds>1 and player_b_odds>1 and match_id is not null group by match_id)"""
M=[]; late=0
for i,d,a,b,x,y,f,s in c.execute(q):
    if s and f and str(f)[:19].replace('T',' ')>str(s)[:19].replace('T',' '): late+=1; continue   # 只要開波前嘅價
    pa,pb=1/x,1/y; p=pa/(pa+pb); M.append((str(d)[:10],i,a,b,math.log(p/(1-p))))
M.sort(); print('有賽前價場次',len(M),'開波後價剔走',late,M[0][0],M[-1][0])
print(collections.Counter(r[0][:7] for r in M))
def rate(k):
    th=collections.defaultdict(float); n=collections.Counter(); out={}; import itertools
    for d,g in itertools.groupby(M,key=lambda r:r[0]):
        g=list(g); 
        for _,i,a,b,_x in g: out[i]=(th[a]-th[b],min(n[a],n[b]))
        up=[(a,b,k*(x-(th[a]-th[b]))/2) for _,i,a,b,x in g]
        for a,b,e in up: th[a]+=e; th[b]-=e; n[a]+=1; n[b]+=1
    return out
lg=lambda p:math.log(p/(1-p)); R=[]
for r in rows: R.append((str(r['match_date'])[:10],r['match_id'],lg(min(max(float(r['stored_pa']),.02),.98)),lg(min(max(float(r['market_pa']),.001),.999)),float(r['y']),r['level']))
def fit(X,y):
    b=np.zeros(X.shape[1])
    for _ in range(40): e=1/(1+np.exp(-X@b)); b+=np.linalg.solve((X*(e*(1-e))[:,None]).T@X+1e-9*np.eye(len(b)),X.T@(y-e))
    return b
nll=lambda z,y:np.logaddexp(0,-(2*y-1)*z)
def ci(d,v):
    u=np.unique(d,return_inverse=True)[1]; t=np.bincount(u,v); n=np.bincount(u); i=np.random.default_rng(1).integers(0,len(n),(10000,len(n))); B=t[i].sum(1)/n[i].sum(1); return f"{v.mean():+.4f} [{np.quantile(B,.025):+.4f},{np.quantile(B,.975):+.4f}] n={len(v)} 日={len(n)}"
best=None
for k in (.3,.5,.7,.9):
    o=rate(k); Z=[(d,b,mk,y,o[i][0],lv,o[i][1]) for d,i,b,mk,y,lv in R if i in o and o[i][1]>=1]; tr=[z for z in Z if z[0]<='2026-10-27']
    X=np.array([[z[1],z[4]] for z in tr]); y=np.array([z[3] for z in tr]); w=fit(X,y); c1=fit(X[:,1:],y); l=nll(X@w,y).mean(); print('k',k,'訓練',len(tr),'正式',round(nll(X[:,0],y).mean(),4),'混合',round(l,4),'純',round(nll(X[:,1:]@c1,y).mean(),4),w.round(3),c1.round(3))
    if best is None or l<best[0]: best=(l,k,w,c1,[z for z in Z if '2026-10-28'<=z[0]<='2026-12-23'])
_,k,w,c1,te=best; d=np.array([z[0] for z in te]); X=np.array([[z[1],z[4]] for z in te]); y=np.array([z[3] for z in te]); mk=np.array([z[2] for z in te]); lv=np.array([str(z[5]) for z in te]); n=np.array([z[6] for z in te])
tot=sum('2026-10-28'<=r[0]<='2026-12-23' for r in R); print('\n揀 k',k,'覆蓋',len(te),'/',tot)
P,H,U=nll(X[:,0],y),nll(X@w,y),nll(X[:,1:]@c1,y); K=nll(mk,y); print('正式',P.mean().round(4),'混合',H.mean().round(4),'純實力分',U.mean().round(4),'市場',K.mean().round(4))
print('主指標 混合−正式',ci(d,H-P)); print('純−正式',ci(d,U-P)); print('混合−市場',ci(d,H-K))
for v in set(lv):
    m=lv==v
    if m.sum()>=100: print(' ',v,ci(d[m],(H-P)[m]),'同市場剩差',(H-K)[m].mean().round(4))
for a,b in ((1,2),(3,5),(6,99)):
    m=(n>=a)&(n<=b)
    if m.sum()>50: print('  之前場數',a,b,ci(d[m],(H-P)[m]),'剩差',(H-K)[m].mean().round(4))
print('\n== 拆解（照報）')
o=rate(k); tr=[(b,o[i][0],y,mk) for d,i,b,mk,y,lv in R if i in o and o[i][1]>=1 and d<='2026-10-27']; T=np.array(tr)
s=fit(T[:,:1],T[:,2]); S1=nll(X[:,:1]@s,y); print('只壓正式勝算 ×',s.round(2),S1.mean().round(4),'；混合−只壓',ci(d,H-S1))
G3=np.column_stack([mk]); hy=X@w
b1=fit(G3,y); b2=fit(np.column_stack([mk,hy]),y); print('市場以外比重（測試段內擬合，只作描述）',b2.round(3)); 
A=np.column_stack([mk,X@w]); hs=(X[:,1]*0+1).astype(bool)
trm=np.column_stack([T[:,3],T[:,:2]@w]); wm=fit(trm,T[:,2]); w0=fit(trm[:,:1],T[:,2]); print('訓練段學市場＋混合',wm.round(3),'測試 對淨市場',ci(d,nll(A@wm,y)-nll(A[:,:1]@w0,y)))
print('揀中率 正式',((X[:,0]>0)==y).mean().round(3),'混合',((hy>0)==y).mean().round(3),'市場',((mk>0)==y).mean().round(3),'換邊',((X[:,0]>0)!=(hy>0)).mean().round(3))
