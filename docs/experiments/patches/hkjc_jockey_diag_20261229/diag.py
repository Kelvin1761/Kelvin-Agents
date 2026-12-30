# -*- coding: utf-8 -*-
# 唯讀：逐騎師「模型預期入頭三」對實際。今季真預測＋dev 四季回放
import csv,gzip,json,glob,os,re,sys,collections
import numpy as np
H=os.path.expanduser('~/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/')
D='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-clean-20261229/'
nm=lambda s:re.sub(r'\s|\(.*?\)|（.*?）','',s or '')
def fit(X,y):
    X=np.c_[np.ones(len(X)),X]; b=np.zeros(X.shape[1])
    for _ in range(30):
        p=1/(1+np.exp(-X@b)); b+=np.linalg.solve((X*(p*(1-p))[:,None]).T@X+1e-6*np.eye(len(b)),X.T@(y-p))
    return 1/(1+np.exp(-X@b))
def load_live():
    R=[]; bad=0
    for m in sorted(glob.glob(H+'2026-09-*')+glob.glob(H+'2026-1[0-2]-*')):
        n=os.path.basename(m)
        if n.startswith('2026-10-07') or not os.path.isdir(m): continue
        g=glob.glob(m+'/*全日賽果.json')
        if not g: continue
        for k,r in json.load(open(g[0])).items():
            f=f'{m}/Race_{k}_Auto_Scoring.csv'
            if not os.path.exists(f) or not isinstance(r,dict) or not r.get('results'): continue
            res={str(x['horse_no']):x for x in r['results'] if re.match(r'\d+',str(x['pos']))}
            rows=[x for x in csv.DictReader(open(f,encoding='utf-8-sig')) if x['horse_number'] in res]
            rows.sort(key=lambda x:-float(x.get('official_ranking_score') or x['ability_score']))
            if len(rows)<5: bad+=1; continue
            R.append([dict(d=n[:10],j=nm(res[x['horse_number']]['jockey']),pj=nm(x['jockey']),s=float(x.get('official_ranking_score') or x['ability_score']),rk=i+1,js=float(x['jockey_score']),pos=int(re.match(r'\d+',res[x['horse_number']]['pos'])[0]),o=float(res[x['horse_number']]['win_odds'] or 99)) for i,x in enumerate(rows)])
    return R
def load_dev():
    J={}
    for l in gzip.open(D+'dev-cards.jsonl.gz','rt'):
        m,k,t=json.loads(l)
        for b in t.split('馬號: ')[1:]:
            J[m,str(k),b.split('\n')[0].strip()]=nm(re.search(r'騎師: *(.*)',b)[1])
    K={(r['race'],r['n']):r for r in csv.DictReader(gzip.open(D+'tables/runner_keys.csv.gz','rt'))}
    G=collections.defaultdict(list); first={}
    for r in K.values(): first.setdefault(r['meeting'],[]).append(int(r['race']))
    first={m:sorted(set(v)) for m,v in first.items()}
    miss=0
    for r in csv.DictReader(gzip.open(D+'tables/card.csv.gz','rt')):
        k=K.get((r['race'],r['n']))
        if not k or not r['pos'] or not k['sp']: continue
        q=float(r['pos'])
        if not 0<q<30: continue
        j=k.get('_j'); 
        G[r['race']].append(dict(d=r['date'],m=k['meeting'],num=k['n'],rn=k['number'],s=float(r['raw']),js=float(r['f_jockey_score']),pos=int(q),o=float(k['sp'])))
    out=[]; cards=collections.defaultdict(dict)
    for (m,k,n),j in J.items(): cards[m].setdefault(k,{})[n]=j
    for g,v in G.items():
        c=cards[v[0]['m']].get(v[0]['rn'])
        if c is None or any(x['num'] not in c for x in v): miss+=1; continue
        v.sort(key=lambda x:-x['s'])
        for i,x in enumerate(v): x['rk']=i+1; x['j']=x['pj']=c[x['num']]
        if len(v)>=5: out.append(v)
    print('dev 對唔到',miss); return out
def analyse(R,name,who):
    rows=[]
    for v in R:
        s=np.array([x['s'] for x in v]); z=(s-s.mean())/(s.std() or 1); q=np.array([1/x['o'] for x in v]); q/=q.sum()
        for x,a,b in zip(v,z,q): x.update(z=a,q=np.log(b),n=len(v)); rows.append(x)
    y=np.array([x['pos']<=3 for x in rows],float); L=np.log([x['n'] for x in rows])
    pm=fit(np.c_[[x['z'] for x in rows],[x['z']**2 for x in rows],L],y); pk=fit(np.c_[[x['q'] for x in rows],[x['q']**2 for x in rows],L],y)
    top=np.array([x['rk']<=2 for x in rows]); J=np.array([x['j'] for x in rows])
    js=np.array([x['js'] for x in rows]); z={}
    print(f'\n=== {name} {len(R)} 場 {len(rows)} 匹；頭二選整體入頭三 {y[top].mean():.1%}')
    def line(m):
        n=m.sum(); 
        if n==0: return '—'
        se=np.sqrt((pm[m]*(1-pm[m])).sum())/n
        return f'{n:4d}次 實{y[m].mean():5.1%} 模型預期{pm[m].mean():5.1%} 差{(y[m]-pm[m]).mean()*100:+5.1f}±{se*196:4.1f} 市場預期{pk[m].mean():5.1%}'
    cnt=collections.Counter(J)
    for j in who+[a for a,_ in cnt.most_common(28) if a not in who]:
        m=J==j
        if not m.sum(): print(j,'冇'); continue
        print(f'{j:<5} 騎師分{js[m].mean():5.1f}｜頭二選 {line(m&top)}｜全部 {line(m)}')
    for a,b in ((0,55),(55,60),(60,65),(65,70),(70,75),(75,101)):
        m=(js>=a)&(js<b); print(f'騎師分 {a}-{b}: {line(m)}｜頭二選 {line(m&top)}')
    return rows,y-pm,pm
who=['奧爾民','艾道拿','艾兆禮','杜苑欣','麥文堅']
which=sys.argv[1]
R=load_live() if which=='live' else load_dev()
rows,e,p=analyse(R,which,who)
c=collections.defaultdict(lambda:[0,0,0])
for x,a,b in zip(rows,e,p): t=c[x['j']]; t[0]+=a; t[1]+=b*(1-b); t[2]+=1
big={j:t for j,t in c.items() if t[2]>=60}; chi=sum(t[0]**2/t[1] for t in big.values()); print('騎師之間差異 chi2',round(chi,1),'自由度',len(big))
if which=='dev':   # 上半／下半季是否穩定
    S=lambda d:int(d[:4])-(d[5:7]<'08')
    A=collections.defaultdict(lambda:collections.defaultdict(lambda:[0,0]))
    for x,a in zip(rows,e): t=A[x['j']][S(x['d'])]; t[0]+=a; t[1]+=1
    P=[(v[s][0]/v[s][1],v[s+1][0]/v[s+1][1]) for v in A.values() for s in (2020,2021,2022) if s in v and s+1 in v and v[s][1]>=100 and v[s+1][1]>=100]
    P=np.array(P); print('跨季延續 r',np.corrcoef(P.T)[0,1].round(3),'對數',len(P))
    for w in who: print(w,{s:(round(100*t[0]/t[1],1),t[1]) for s,t in sorted(A[w].items())})
