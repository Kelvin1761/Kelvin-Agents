# 大樣本核對：近 3 場分鐘對近 10 場、近 3 場產量對近 10 場、主力缺陣，現行底有冇偏差（EXP-47 2022–2026 樣本外預測）
import pandas as pd,numpy as np,os
g=pd.read_csv(os.path.expanduser('~/WongChoiData/WongChoiControl/colab_queue/results/nba-absence-p1-20261231/attempt-1/pred.csv.gz')); g=g.sort_values(['player_id','date','game_id'])
for s,x in g.groupby('stat'):
    k=x.groupby(['player_id','season']); r=lambda c,n:k[c].transform(lambda v:v.shift().rolling(n,min_periods=n).mean())
    x=x.assign(tm=r('MIN',3)-r('MIN',10),ty=r('y',3)-r('y',10)).dropna(subset=['tm','ty']); x=x[x.mu_base>={'PTS':10,'REB':5,'AST':3,'FG3M':1.2}[s]]
    print('\n',s,len(x))
    for n,c,b in(('近3場分鐘−近10場','tm',[-99,-4,-2,0,2,4,99]),('近3場產量−近10場（÷平均）','ty',None)):
        q=pd.cut(x.tm,b) if b else pd.qcut(x.ty/x.mu_base,5,labels=['跌多','跌','平','升','升多'])
        d=x.assign(q=q,e=x.y-x.mu_base,el=x.y-x.mu_L,o=(x.y>=x.l1)*1.-x.p1_base,ab=x.y-x.mu_base).groupby('q',observed=True).agg(n=('e','size'),bias=('e','mean'),bL=('el','mean'),過線偏=('o','mean'),se=('o','sem'))
        print(n); print(d.round(4).to_string())
