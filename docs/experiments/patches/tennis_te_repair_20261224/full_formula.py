"""正式公式：python te_full.py score DB OUT i/n ；python te_full.py compare b0 b1"""
import sys,os,json,math,random,sqlite3,glob,hashlib,collections
from datetime import date,timedelta
D=os.path.dirname(sys.argv[2]) if sys.argv[1]=='score' else sys.argv[2]
if sys.argv[1]=='score':
    db,out,(i,n)=sys.argv[2],sys.argv[3],map(int,sys.argv[4].split('/'))
    os.environ['DATABASE_URL']=f'sqlite:///{db}'; sys.path.insert(0,'/private/tmp/wc-tnelo/tennis-wong-choi/src')
    from tennis_wc.model.features.feature_builder import assemble_match_feature_snapshot as snap
    from tennis_wc.model import match as M
    c=sqlite3.connect(f'file:{db}?mode=ro',uri=True); b1=sqlite3.connect(f'file:{D}/b1.db?mode=ro',uri=True)
    rows=c.execute("""select m.id,m.match_date,m.player_a_id,m.player_b_id,group_concat(distinct r.winner_player_id),
      (select o.player_a_odds||','||o.player_b_odds from odds_snapshots o where o.match_id=m.id and o.player_a_odds>1 and o.player_b_odds>1 and (m.start_time_utc is null or o.fetched_at<m.start_time_utc) order by o.id limit 1)
      from matches m join match_results r on r.match_id=m.id where m.match_date between '2026-11-03' and '2026-12-23' and coalesce(m.fixture_status,'ACTIVE')='ACTIVE' group by m.id order by m.id""").fetchall()
    seen=set(); keep=[]
    for r in rows:
        k=(frozenset(r[2:4]),r[1]); lo=(date.fromisoformat(r[1])-timedelta(14)).isoformat()
        if k in seen or ',' in r[4] or int(r[4]) not in r[2:4]: continue
        seen.add(k)
        if b1.execute("select 1 from player_match_history where player_id=? and opponent_id=? and match_date>=? and match_date<? and history_status='ACTIVE'",(r[2],r[3],lo,r[1])).fetchone(): continue
        keep.append(r)
    res={}
    for mid,day,a,b,w,odds in keep[i::n]:
        try: s,_=snap(mid,persist_derived=False)
        except Exception as e: res[mid]={'error':str(e)[:120]}; continue
        p={}
        for v in('v1','v2'):
            M.ELO_VERSION=v; p[v]=M.predict_match_probability(s)['player_a_probability']
        m=None
        if odds: x,y=map(float,odds.split(',')); m=(1/x)/(1/x+1/y)
        res[mid]=dict(day=day,y=int(int(w)==a),m=m,**p)
    json.dump(res,open(out,'w')); print(out[-14:],len(res),sum('error' in v for v in res.values()))
else:
    L=lambda x:{k:v for f in glob.glob(f'{D}/full-{x}-*.json') for k,v in json.load(open(f)).items() if 'error' not in v}
    A,B=L('b0'),L('b1'); ks=[k for k in A if k in B]; print('both',len(ks))
    ll=lambda p,y:-math.log(min(max(p if y else 1-p,1e-6),1))
    def rep(name,f,keys):
        by=collections.defaultdict(list)
        for k in keys: by[A[k]['day']].append(f(k))
        s=[(sum(v),len(v)) for v in by.values()]; g=random.Random(20261224); bs=sorted(sum(a for a,_ in z)/sum(b for _,b in z) for z in (g.choices(s,k=len(s)) for _ in range(10000)))
        print(f'{name}: n={len(keys)} days={len(s)} {sum(a for a,_ in s)/len(keys):+.4f} [{bs[250]:+.4f},{bs[9750]:+.4f}]')
    d=lambda P,p,Q,q:lambda k:ll(P[k][p],P[k]['y'])-ll(Q[k][q],Q[k]['y'])
    for v in('v1','v2'):
        ch=[k for k in ks if abs(A[k][v]-B[k][v])>1e-9]; rep(f'data effect {v}, changed',d(B,v,A,v),ch); rep(f'data effect {v}, all',d(B,v,A,v),ks)
        mk=[k for k in ch if A[k]['m']]; rep(f'  gap to market before ({v}, changed)',lambda k:ll(A[k][v],A[k]['y'])-ll(A[k]['m'],A[k]['y']),mk); rep(f'  gap to market after',lambda k:ll(B[k][v],B[k]['y'])-ll(A[k]['m'],A[k]['y']),mk)
    rep('v2 vs v1 on old data',d(A,'v2',A,'v1'),ks); rep('v2 vs v1 on repaired',d(B,'v2',B,'v1'),ks); rep('both changes vs today',d(B,'v2',A,'v1'),ks)
