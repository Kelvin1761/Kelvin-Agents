# 描述：2026-11 開發期（剔留底日）21:00 正式快照，單邊「X+」全梯級；公式 = 現行 MS2（p_s2 做 S）。按日 bootstrap。
import json,glob,os,sys,random,collections,math
sys.path.insert(0,os.path.expanduser('~/wt/p-nbaprofit/.agents/skills/nba'))
from nba_engine import model as M
HO={'2026-10-29','2026-11-01','2026-11-02','2026-11-03'}; st={'pts':'PTS','reb':'REB','ast':'AST','fg3m':'FG3M'}; rows=[]; ids=collections.Counter()
for f in sorted(glob.glob(os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/2026-11-*.jsonl'))):
    d=os.path.basename(f)[:10]
    if d in HO or d<'2026-11-05' or d>'2026-11-30': continue
    mo={}; y={}; two={}
    for l in open(f):
        x=json.loads(l); t=x['row_type']
        if t=='model_obs' and x.get('snapshot_role')=='production' and x['side']=='over' and not x.get('post_tip'):
            k=(x['player'],x['market'],float(x['line']));
            if k not in mo or x['recorded_at']<mo[k]['recorded_at']: mo[k]=x
        elif t=='settlement' and x['side']=='over' and x.get('y') in(0,1): y[x['player'],x['market'],float(x['line'])]=x['y']
        elif t=='price_obs' and x.get('price_source')=='ou_two_way' and x['side']=='over' and x.get('complement_price') and not x.get('post_tip'):
            k=(x['player'],x['market'],float(x['line']));
            if k not in two or x['captured_at']<two[k]['captured_at']: two[k]=x
    for k,x in mo.items():
        if k not in y or x.get('p_final') is None or k[1] not in st or not x.get('price_at_model'): continue
        s=x.get('p_s2') or x.get('p_s'); p=M.ms2_prob(st[k[1]],x['price_at_model'],s); ids[x['probability_model_id'][:18]]+=1
        if p is None: continue
        t=two.get(k); q=None
        if t: a,b=1/t['price'],1/t['complement_price']; q=a/(a+b)
        rows.append(dict(d=d,m=k[1],y=y[k],pf=x['p_final'],p=p,imp=1/float(x['price_at_model']),price=float(x['price_at_model']),q=q,s=s,k=k))
if __name__=='__main__':
    print(len(rows),dict(ids)); rng=random.Random(7); ds=sorted({r['d'] for r in rows})
    def ci(z,f):
        G=collections.defaultdict(lambda:[0,0])
        for r in z: G[r['d']][0]+=f(r); G[r['d']][1]+=1
        G=list(G.values()); B=sorted((lambda s:sum(a for a,_ in s)/sum(b for _,b in s))(rng.choices(G,k=len(G))) for _ in range(1500)); return f'{B[37]*100:+.1f},{B[1462]*100:+.1f}'
    for lab,g in(('全部',lambda r:1),('有雙邊盤嗰條線',lambda r:r['q'] is not None)):
        print('\n##',lab)
        for lo,hi in((0,.25),(.25,.4),(.4,.6),(.6,.75),(.75,.85),(.85,1.01)):
            z=[r for r in rows if lo<=r['p']<hi and g(r)]
            if len(z)<50: continue
            n=len(z); a=lambda k:sum(r[k] for r in z)/n
            print(f"公式估 {lo:.2f}–{hi:.2f}: {n} 腿 估 {a('p'):.1%} 實際 {a('y'):.1%} 1/價 {a('imp'):.1%} 估−實 [{ci(z,lambda r:r['p']-r['y'])}]pp 盲買 ROI {sum(r['y']*r['price']-1 for r in z)/n:+.1%}")
    print('\n## SGM 腿區（估 ≥0.70）逐項')
    for m in st:
        z=[r for r in rows if r['p']>=.7 and r['m']==m]; n=len(z)
        if n>=50: print(m,n,f"估 {sum(r['p'] for r in z)/n:.1%} 實際 {sum(r['y'] for r in z)/n:.1%} [{ci(z,lambda r:r['p']-r['y'])}]pp")
