# I135：正式勝算縮細倍數；規則寫死：每個賽日只用之前日子擬合一個倍數 s（logit×s），分「ITF」同「非 ITF」兩組各自擬合；主指標＝非 ITF（會落注嘅級別）log-loss 差，賽日 bootstrap 95% 上界 <0 先算有用
import json,glob,math,sqlite3,numpy as np
D='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/tennis-te-repair-20261224/'
c=sqlite3.connect('file:/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db?mode=ro',uri=True)
lv={str(i):str(l or '').upper() for i,l in c.execute("select m.id,m.tour||' '||coalesce(t.name,'')||' '||coalesce(t.tour,'') from matches m left join tournaments t on t.id=m.tournament_id")}
lg=lambda p:math.log(p/(1-p)); cl=lambda p:min(max(p,.02),.98)
def fit(x,y):
    s=1.
    for _ in range(50):
        p=1/(1+np.exp(-s*x)); s+=((y-p)*x).sum()/((p*(1-p)*x*x).sum()+1e-9)
    return s
nll=lambda z,y:np.logaddexp(0,z)-y*z
def ci(d,v):
    u=np.unique(d,return_inverse=True)[1]; t=np.bincount(u,v); n=np.bincount(u); i=np.random.default_rng(1).integers(0,len(n),(10000,len(n))); B=t[i].sum(1)/n[i].sum(1); return f"{v.mean():+.4f} [{np.quantile(B,.025):+.4f}, {np.quantile(B,.975):+.4f}]"
def test(name,rows,warm=200):
    print('\n#',name,len(rows))
    for g in ('非ITF','ITF'):
        r=sorted((x for x in rows if (any(k in x[4] for k in ('ITF','FUTURES','UTR')) == (g=='ITF'))),key=lambda q:q[0])
        if len(r)<300: print(g,len(r),'太少'); continue
        d=np.array([q[0] for q in r]); x=np.array([lg(cl(q[1])) for q in r]); y=np.array([q[2] for q in r],float); mk=np.array([np.nan if q[3] is None else lg(min(max(q[3],.001),.999)) for q in r])
        s=np.full(len(r),np.nan)
        for day in np.unique(d):
            tr=d<day
            if tr.sum()>=warm: s[d==day]=fit(x[tr],y[tr])
        ok=np.isfinite(s); L0,L1=nll(x[ok],y[ok]),nll(s[ok]*x[ok],y[ok]); m=np.isfinite(mk[ok])
        print(g,'全期倍數',round(fit(x,y),2),'測試',ok.sum(),'日',len(set(d[ok])),'倍數範圍',np.nanmin(s).round(2),np.nanmax(s).round(2),'差',ci(d[ok],L1-L0))
        if m.sum()>100: print('   同市場差距',(L0-nll(mk[ok],y[ok]))[m].mean().round(4),'→',(L1-nll(mk[ok],y[ok]))[m].mean().round(4))
        # 落注相關：同市場分歧 ≥5pp 嗰批，揀邊方向有冇變
        p=1/(1+np.exp(-x[ok])); q=1/(1+np.exp(-s[ok]*x[ok])); k=1/(1+np.exp(-mk[ok]))
        for nm,v in (('原本',p),('縮細',q)):
            e=v-k; b=m&(np.abs(e)>=.05); side=e[b]>0; hit=np.where(side,y[ok][b],1-y[ok][b]); mdl=np.where(side,v[b],1-v[b]); mkt=np.where(side,k[b],1-k[b])
            print('  ',nm,'分歧≥5pp',b.sum(),'模型',mdl.mean().round(3),'市場',mkt.mean().round(3),'實際',hit.mean().round(3))
R=[]
for f in sorted(glob.glob(D+'full-b1-*.json')):
    for i,v in json.load(open(f)).items():
        if v['v2'] is not None and v['y'] is not None: R.append((v['day'],v['v2'],v['y'],v['m'],lv.get(i,'')))
import collections; print(collections.Counter(r[4] for r in R).most_common(12)); test('D6 補料後＋D5 新公式重播 11-03→12-23',R)
