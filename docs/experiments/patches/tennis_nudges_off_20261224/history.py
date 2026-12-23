import pandas as pd,numpy as np,glob
from scipy.optimize import minimize
R="/Volumes/Kelvin Hardisk 1/WongChoi-Archive/research/tennis-replay-table-20261224d"
d=pd.concat([pd.read_csv(f) for f in sorted(glob.glob(R+'/tennis.*.csv'))])
G={'serve':('z_serve_edge',1.10),'form':('z_form_edge',.55),'rank':('z_rank_edge',.55),'level':('z_level_edge',.35),'round':('z_round_edge',.20),'big':('z_pressure_big',.20),'press':('z_pressure_edge',.30),'h2h':('z_h2h_edge',.45),'rest':('z_rest_edge',.30)}
print(d.tier.value_counts().to_dict()); print(d[[c for c,_ in G.values()]].describe().loc[['min','max','std']].round(3).T.to_string())
X=np.column_stack([d[c].fillna(0)*g for c,g in G.values()]); b=d.z_rating_model.fillna(0).values; y=d.y.values.astype(float); day=d.date.values
def ll(z): p=np.clip(1/(1+np.exp(-z)),.02,.98); return -(y*np.log(p)+(1-y)*np.log(1-p))
full=lambda X:np.clip(X.sum(1),-1.2,1.2)
F=b.copy(); b=F-full(X); print('重建檢查：加減分截頂比例',np.mean(np.abs(X.sum(1))>1.2)); B=ll(F); names=list(G)
def ci(v,m):
    u=pd.DataFrame({'d':day[m],'v':v[m]}).groupby('d').v.agg(['sum','count']).values; rng=np.random.default_rng(1); i=rng.integers(0,len(u),(1000,len(u)))
    t=u[i].sum(1); q=t[:,0]/t[:,1]; return f"{v[m].mean():+.4f} [{np.quantile(q,.025):+.4f},{np.quantile(q,.975):+.4f}]"
for t in ['ALL']+list(d.tier.value_counts().index):
    m=np.ones(len(d),bool) if t=='ALL' else (d.tier==t).values
    if m.sum()<1500: continue
    A=np.column_stack([b,full(X)])[m]; w=minimize(lambda w:np.mean(np.logaddexp(0,-(2*y[m]-1)*(A@w))),[1,1]).x
    print(f"\n{t} n={m.sum()} 正式 {B[m].mean():.4f} 只用Elo {ll(b)[m].mean():.4f} 擲毫 .6931 | 最佳倍數 Elo×{w[0]:.2f} 加減分×{w[1]:.2f}")
    print('  拆走全部加減分',ci(ll(b)-B,m))
    for j,n in enumerate(names):
        Z=X.copy(); Z[:,j]=0; print(f'  拆走 {n:6}',ci(ll(b+full(Z))-B,m))
