"""EXP-20261222-12：退款對單腳賠率範圍。只讀 2026-11-01..12-07。"""
import collections, glob, json, math, os, random, statistics as st
L=os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/'); REFUND=0.7
BANDS={'A 1.15–1.30':(1.15,1.30),'B 1.30–1.50':(1.30,1.50),'C 1.50–1.80':(1.50,1.80),'D 1.80–2.30':(1.80,2.30)}
legs=collections.defaultdict(list); quotes=collections.defaultdict(list); days=[]
for f in sorted(glob.glob(L+'2026-1[12]-*.jsonl')):
    day=os.path.basename(f)[:10]
    if not '2026-11-01'<=day<='2026-12-07': continue
    mo={}; act={}
    for line in open(f):
        if '"sgm_price_obs"' in line:
            r=json.loads(line)
            if r.get('legs')==3 and r.get('sportsbet_sgm_price') and r.get('product_of_leg_prices') and not r.get('post_tip'): quotes[r['product_of_leg_prices']].append(r['sportsbet_sgm_price']/r['product_of_leg_prices'])
        elif '"row_type": "model_obs"' in line and '"snapshot_role": "production"' in line:
            r=json.loads(line)
            if r.get('post_tip') or r.get('late_write') or not r.get('price_at_model') or r.get('p_final') is None: continue
            k=(r['game_tag'],r['player'],r['market'],float(r['line']))
            if k not in mo or r['recorded_at']<mo[k]['recorded_at']: mo[k]=r
        elif '"row_type": "settlement"' in line:
            r=json.loads(line)
            if r.get('actual') is not None and r.get('outcome') in('hit','miss'): act[(r['game_tag'],r['player'],r['market'])]=float(r['actual'])
    n=0
    for k,r in mo.items():
        a=act.get(k[:3])
        if a is None: continue
        n+=1; legs[(day,k[0])].append((k[1],float(r['price_at_model']),float(r['p_final']),a>=k[3]))
    if n: days.append(day)
Q=[(p,v) for p,vs in quotes.items() for v in vs]; edges=[(1.15,1.30),(1.30,1.50),(1.50,1.80),(1.80,2.30)]
mult={}
for (name,(lo,hi)) in BANDS.items():
    v=[m for p,m in Q if lo<=p**(1/3)<hi]; mult[name]=(st.median(v) if len(v)>=10 else None,len(v))
print('REFUND',REFUND,'日',len(days),'場',len(legs),'腿',sum(map(len,legs.values()))); print('真報價 ÷ 乘積（按平均單腳賠率）',mult)
rnd=random.Random(20261222); boot=[[rnd.choice(days) for _ in days] for _ in range(2000)]
def ticket(c,m):
    h=sum(x[3] for x in c); o=math.prod(x[1] for x in c)*m; plain=o-1 if h==3 else -1
    return plain, plain+(REFUND if h==2 else 0), h
def ci(per):
    f=lambda ds: st.mean([per[d] for d in ds if d in per] or [float('nan')]); b=sorted(x for x in map(f,boot) if x==x)
    return f(days),b[int(.025*len(b))],b[int(.975*len(b))]
print('段 | 版本 | 場 | 單腳命中 | 1/賠率 | 三中 | 錯一 | m | 普通ROI | 連退款ROI [95% CI]')
for name,(lo,hi) in BANDS.items():
    pool={g:[x for x in v if lo<=x[1]<hi] for g,v in legs.items()}
    L1=[x for v in pool.values() for x in v]
    for ver in('隨機','模型'):
        pick={}
        for g,v in pool.items():
            if len({x[0] for x in v})<3: continue
            if ver=='模型':
                c=[]
                for x in sorted(v,key=lambda x:-x[1]*x[2]):
                    if x[0] not in {y[0] for y in c}: c.append(x)
                    if len(c)==3: break
                pick[g]=[c]
            else:
                byp=collections.defaultdict(list)
                for x in v: byp[x[0]].append(x)
                pick[g]=[[rnd.choice(byp[p]) for p in rnd.sample(sorted(byp),3)] for _ in range(200)]
        for m in dict.fromkeys([mult[name][0],1.0,.9]):
            if m is None: continue
            pd,rd=collections.defaultdict(list),collections.defaultdict(list); h3=[];h2=[]
            for g,cs in pick.items():
                t=[ticket(c,m) for c in cs]; pd[g[0]].append(st.mean(x[0] for x in t)); rd[g[0]].append(st.mean(x[1] for x in t)); h3.append(st.mean(x[2]==3 for x in t)); h2.append(st.mean(x[2]==2 for x in t))
            p=ci({d:st.mean(v) for d,v in pd.items()}); r=ci({d:st.mean(v) for d,v in rd.items()})
            print(f"{name} | {ver} | {len(pick)} | {st.mean(x[3] for x in L1):.3f} | {st.mean(1/x[1] for x in L1):.3f} | {st.mean(h3):.3f} | {st.mean(h2):.3f} | {m:.3f} | {p[0]:+.1%} | {r[0]:+.1%} [{r[1]:+.1%}, {r[2]:+.1%}]")
