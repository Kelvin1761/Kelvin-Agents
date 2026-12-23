# ruff: noqa: F821  — np／pd／oof／ll／test 等由下面 exec(hunt.py) 提供
import sys,glob,numpy as np,pandas as pd,lightgbm as lgb,re
src=__import__('pathlib').Path(__file__).with_name('hunt.py').read_text().split('res = {}')[0]; sys.argv=['x','/tmp','/tmp/x']; exec(src)
d=pd.concat([pd.read_csv(f) for f in sorted(glob.glob('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/bias-hunt-20261223/in/au/*.gz'))],ignore_index=True)
y=d.y.to_numpy(float); day=d.date.rank(method='dense').astype(int).to_numpy(); D=day.max(); st=int(D*.4)+1; ed=np.linspace(st,D+1,7).round().astype(int); folds=list(zip(ed[:-1],ed[1:]))
c=lambda k:(d[k]-d.groupby('unit')[k].transform('mean')).to_numpy(); F=d.drop(columns=['date','unit','y']); T=['f_preparation_score','f_trial_score','f_trial_speed_score','m_preparation']
B0=d[['b1','b2']].to_numpy(); B1=np.column_stack([B0,c('f_preparation_score'),c('f_trial_score')])
def auc(z):
    n=k=0
    for _,g in pd.DataFrame(dict(u=d.unit,z=z,y=y))[np.isfinite(z)].groupby('u'):
        a,b=g.z[g.y==1].to_numpy(),g.z[g.y==0].to_numpy(); k+=(a[:,None]>b).sum()+.5*(a[:,None]==b).sum(); n+=len(a)*len(b)
    return k/n
za,zb=oof(F.to_numpy(float),y,B0,day,folds); zc,ze=oof(F.drop(columns=T).to_numpy(float),y,B1,day,folds); ok=np.isfinite(za)
for n,p,q in (('全部 樹模型',za,zb),('只加試閘＋備戰（線性）',za,zc),('試閘＋備戰之後再加其他',zc,ze)):
    m,ci,_=test(ll(y,q)[ok]-ll(y,p)[ok],day[ok]); print(n,round(m,5),[round(v,5) for v in ci],'AUC',round(auc(p),4),'→',round(auc(q),4))
