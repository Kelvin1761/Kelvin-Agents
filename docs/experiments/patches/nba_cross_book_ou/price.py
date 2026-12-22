"""K36：兩間莊家大細盤，只睇價（唔開賽果）。配最近時間嘅 Sportsbet 快照同 Ladbrokes 快照。"""
import glob,json,sys,collections,statistics as st,datetime as dt
sys.path[:0]=['/private/tmp/wc-nba-lb/.agents/skills/nba','/private/tmp/wc-nba-lb/.agents/scripts']
from nba_identity import cross_book_key
from nba_engine.featured import CATEGORY
LBM={'points':'PTS','rebounds':'REB','assists':'AST','threes_made':'FG3M'}
print({k:v for k,v in CATEGORY.items()})
R=collections.Counter(); mid=[]; arb=[]; gap=collections.Counter(); per=collections.defaultdict(collections.Counter); hold=[]
rows=[]
for F in sorted(glob.glob('/Users/imac/WongChoiData/Wong Choi NBA Analysis/2026-1*NBA Analysis/')+['/Users/imac/wongchoi-scheduler/2026-12-22 NBA Analysis/']):
    day=F.split('/')[-2][:10]
    sbs=glob.glob(F+'_prediction_snapshots/*/Sportsbet_Odds_*.json')+glob.glob(F+'Sportsbet_Odds_*.json')
    lbs=glob.glob(F+'Ladbrokes_Odds_*.json')+glob.glob(F+'_prediction_snapshots/*/Ladbrokes_Odds_*.json')
    for f in lbs:
        try: b=json.load(open(f))
        except ValueError: continue
        tag=b.get('tag'); tb=dt.datetime.fromisoformat(b['captured_at'].replace('Z','+00:00')); best=None
        for g in sbs:
            if not g.endswith(f'_{tag}.json'): continue
            o=json.load(open(g)); c=o.get('captured_at_utc')
            if not c: R['sb 冇時間']+=1; continue
            d=abs((dt.datetime.fromisoformat(c.replace('Z','+00:00'))-tb).total_seconds())/60
            if best is None or d<best[0]: best=(d,o)
        R['lb 檔']+=1
        if not best or best[0]>30: R['冇 30 分鐘內配對']+=1; continue
        R['場配對']+=1; o=best[1]
        sb=collections.defaultdict(dict)
        for cat,ps in (o.get('player_props_two_way') or {}).items():
            for p,ls in ps.items():
                for l,x in ls.items(): sb[(CATEGORY.get(cat),cross_book_key(p))][float(l)]=x
        for m,ps in b['two_way'].items():
            for p,x in ps.items():
                y=sb.get((LBM[m],cross_book_key(p)))
                if not y or not x.get('over') or not x.get('under'): R['冇對應']+=1; continue
                R['盤配對']+=1; L=float(x['line'])
                for l,z in y.items():
                    try: so,su,lo,lu=float(z['over']),float(z['under']),x['over']['price'],x['under']['price']
                    except Exception: continue
                    gap[round(L-l,1)]+=1
                    rows.append(dict(day=day,tag=tag,player=p,m=LBM[m],sl=l,ll=L,so=so,su=su,lo=lo,lu=lu,dmin=best[0]))
json.dump(rows,open(sys.argv[1],'w'))
print(R); print('線差分佈',sorted(gap.items()))
same=[r for r in rows if r['sl']==r['ll']]
f=lambda a,b:(1/a)/(1/a+1/b)
print('日數',len({r['day'] for r in rows}),'同線',len(same))
print('抽水 SB',st.mean(1/r['so']+1/r['su']-1 for r in rows).__round__(4),'LB',round(st.mean(1/r['lo']+1/r['lu']-1 for r in rows),4))
ev=[]
for r in same:
    pf=(f(r['so'],r['su'])+f(r['lo'],r['lu']))/2
    ev.append(max(pf*max(r['so'],r['lo']),(1-pf)*max(r['su'],r['lu']))-1)
    a=1/max(r['so'],r['lo'])+1/max(r['su'],r['lu']); 
    if a<1: arb.append((round(1/a-1,4),r))
for t in(0,.02,.04,.06): print('同線共識 EV >',t,sum(e>t for e in ev))
print('同線套利',len(arb),sorted([a for a,_ in arb],reverse=True)[:8])
mids=[]
for r in rows:
    if r['sl']<r['ll']: o,u=r['so'],r['lu']
    elif r['sl']>r['ll']: o,u=r['lo'],r['su']
    else: continue
    mids.append(1/(1/o+1/u)-1)   # 冇中間嗰陣最差回報
print('夾線(middle) 盤',len(mids),'最差回報中位',round(st.median(mids),4) if mids else None,'>0（穩賺）',sum(m>0 for m in mids),'>-3%',sum(m>-.03 for m in mids))
