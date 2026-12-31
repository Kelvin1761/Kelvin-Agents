import pandas as pd,numpy as np,glob,os
g=pd.read_csv(os.path.expanduser('~/WongChoiData/WongChoiControl/colab_queue/results/nba-stat-model-20261224/attempt-1/pred.csv.gz')); g['mu']=(g.mu_two+g.mu_direct)/2
import sys
EX=1
cols=['z_opp_mx_prebr','z_opp_orb','z_opp_drb','z_opp_efg']
a=pd.concat([pd.read_csv(f) for f in sorted(glob.glob(os.path.expanduser('~/wt/logs/nbaadv/adv/adv.202[2-6].csv')))])
T='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/nba-model-20261224/table/'
b=pd.concat([pd.read_csv(T+f'feat.{y}.csv',usecols=['game_id','player_id','z_minutes_start1','z_minutes_startall','z_pace_oppdef','z_opp_f_reb']) for y in range(2022,2027)])
d=g.merge(a,on=['game_id','player_id'],suffixes=('','_a')).merge(b,on=['game_id','player_id'],suffixes=('','_b')); print(len(g),len(d))
d['role']=np.where(d.z_minutes_start1==1,np.where(d.z_minutes_sbknown==1,'S→S','S→B'),np.where(d.z_minutes_sbknown==1,'B→S','B→B'))
def tab(s,c,n=5,sub=None):
    x=d[(d.stat==s)&(d.mu>=(4 if s=='REB' else 10 if s=='PTS' else 1))]
    if sub is not None: x=x[sub(x)]
    q=pd.qcut(x[c],n,labels=False,duplicates='drop') if (c!='role' and x[c].nunique()>6) else x[c]
    r=x.assign(q=q,r=x.y-x.mu).groupby('q').agg(n=('r','size'),mu=('mu','mean'),y=('y','mean'),bias=('r','mean'),sd=('r','std'))
    r['se']=r.sd/np.sqrt(r.n); r['yrs']=[' '.join(f'{v:+.2f}' for v in x.assign(q=q,r=x.y-x.mu)[q==k].groupby('season').r.mean()) for k in r.index]
    print('\n',s,c); print(r.drop(columns='sd').round(3).to_string())
for s,c in [tuple(z.split(':')) for z in sys.argv[1:]]:
    if c in d: tab(s,c)
    else: print('冇欄',c)
