# 描述：7,277 條 dev 真盤口線，正式混合公式對「市場為主」嘅高估程度。事後拆分，唔係判決。
import sys,csv,math,os,random,collections
sys.path.insert(0,os.path.expanduser('~/wt/p-nbaprofit/.agents/skills/nba'))
from nba_engine import model as M
D=os.path.expanduser('~/wt/logs/nbaabs/profit3/')
R={a:{(r['date'],r['game'],r['player'],r['stat'],r['line']):r for r in csv.DictReader(open(D+f'lines_{a}.csv'))} for a in('base','L')}
K={(r['date'],r['game'],r['player'],r['stat'],r['line']):float(r['kout']) for r in csv.DictReader(open(D+'expected.csv')) if r['reason']=='ok'}
c=M.config()['ms2_layer']; print({k:c[k] for k in('beta_market','gamma_s','intercepts')}); st={'PTS':'pts','REB':'reb','AST':'ast','FG3M':'fg3m'}
st={k:(v if v in c['intercepts'] else [i for i in c['intercepts'] if i.lower() in(k.lower(),'3pm','threes','fg3m') and (k=='FG3M' or i.lower()==k.lower())][0]) for k,v in st.items()}
lg=lambda p:math.log(p/(1-p)); sg=lambda z:1/(1+math.exp(-z)); rows=[]
for k,b in R['base'].items():
    o,u=float(b['over']),float(b['under']); q=(1/o)/(1/o+1/u); y=int(b['y'])
    P={'正式公式＋現行底':M.ms2_prob(st[k[3]],o,float(b['m'])),'正式公式＋傷停版':M.ms2_prob(st[k[3]],o,float(R['L'][k]['m'])),'市場 0.89＋模型 0.11':sg(.89*lg(q)+.11*lg(min(max(float(b['m']),1e-4),1-1e-4))),'淨市場':q}
    rows.append((k,o,u,q,y,P,K[k]))
rng=random.Random(5)
for n in rows[0][5]:
    ll=sum(-(math.log(r[5][n]) if r[4] else math.log(1-r[5][n])) for r in rows)/len(rows); print(f'\n{n}: 全部 {len(rows)} 條 log-loss {ll:.5f}  平均估大 {sum(r[5][n] for r in rows)/len(rows):.3f} 實際 {sum(r[4] for r in rows)/len(rows):.3f}')
    if n=='淨市場': continue
    for e in(.03,.05):
        for lab,f in(('全部',lambda r:1),('缺陣<20',lambda r:r[6]<20),('缺陣≥20',lambda r:r[6]>=20)):
            z=[]
            for r in rows:
                p=r[5][n]; d=p-r[3]
                if abs(d)<e or not f(r): continue
                un=d<0; h=(1-r[4]) if un else r[4]; z.append((r[0][0],1-p if un else p,1-r[3] if un else r[3],h,((r[2] if un else r[1])-1) if h else -1,un))
            if len(z)<30: print(f'  優勢≥{e} {lab}: {len(z)} 注'); continue
            G=collections.defaultdict(lambda:[0,0]); 
            for x in z: G[x[0]][0]+=x[4]; G[x[0]][1]+=1
            ds=list(G.values()); B=sorted((lambda s:sum(v[0] for v in s)/sum(v[1] for v in s))(rng.choices(ds,k=len(ds))) for _ in range(1500)); m=len(z)
            print(f'  優勢≥{e} {lab}: {m} 注（細 {sum(x[5] for x in z)}） 模型估 {sum(x[1] for x in z)/m:.1%} 市場估 {sum(x[2] for x in z)/m:.1%} 實中 {sum(x[3] for x in z)/m:.1%} ROI {sum(x[4] for x in z)/m:+.1%} [{B[37]:+.1%},{B[1462]:+.1%}]')
print('\n按日配對（正＝差過淨市場）')
ds=sorted({r[0][0] for r in rows}); ix={d:i for i,d in enumerate(ds)}
def ci(f,z=rows):
    N=[0]*len(ds);S=[0.]*len(ds)
    for r in z: N[ix[r[0][0]]]+=1; S[ix[r[0][0]]]+=f(r)
    B=[]
    for _ in range(2000):
        p=rng.choices(range(len(ds)),k=len(ds)); n=sum(N[i] for i in p); B.append(sum(S[i] for i in p)/n if n else 0)
    B.sort(); return f'{sum(S)/sum(N):+.5f} [{B[50]:+.5f},{B[1949]:+.5f}]'
L=lambda p,y:-math.log(p if y else 1-p)
for n in list(rows[0][5])[:3]: print(n,ci(lambda r:L(r[5][n],r[4])-L(r[5]['淨市場'],r[4])))
n='正式公式＋傷停版'
print('估大 − 實際大（逐項）',{s:ci(lambda r:r[5][n]-r[4],[r for r in rows if r[0][3]==s]) for s in('PTS','REB','AST','FG3M')}); print('市場 − 實際',ci(lambda r:r[3]-r[4])); print('日數',len(ds))
