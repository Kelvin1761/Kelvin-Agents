import sqlite3,sys,math,random,collections
sys.path.insert(0,'src')
from tennis_wc.model.elo_history import start_of_day_rating as r0
from tennis_wc.model.features.elo import elo_probability as ep
D=sys.argv[1]; A,B=(sqlite3.connect(f'file:{D}/{x}?mode=ro',uri=True) for x in('b0.db','b1.db'))
for c in(A,B): c.row_factory=sqlite3.Row
cols=[r[1] for r in A.execute('pragma table_info(matches)')]
print(cols)
names={r[0]:(r[1],r[2]) for r in A.execute('select id,name,tour from players')}
rows=A.execute("""select m.id,m.match_date d,m.player_a_id a,m.player_b_id b,m.*,group_concat(distinct r.winner_player_id) w from matches m join match_results r on r.match_id=m.id
 where m.match_date between '2026-11-03' and '2026-12-23' group by m.id""").fetchall()
seen=set(); by=collections.defaultdict(list); st=collections.Counter(); gap=collections.Counter()
def prob(c,a,b,d,s):
    x=[r0(c,p,d) for p in(a,b)]; y=[r0(c,p,d,s) for p in(a,b)] if s else x
    f=lambda v:1500.0 if v is None else v
    return .65*ep(f(x[0]),f(x[1]))+.35*ep(f(y[0]),f(y[1])),None not in x
for r in rows:
    if ',' in r['w'] or int(r['w']) not in(r['a'],r['b']) or '/' in names[r['a']][0]+names[r['b']][0]: st['excluded']+=1; continue
    k=(frozenset((r['a'],r['b'])),r['d'])
    from datetime import date,timedelta
    lo=(date.fromisoformat(r['d'])-timedelta(days=14)).isoformat()
    q1=B.execute("select match_date,source_provider from player_match_history where player_id=? and opponent_id=? and match_date>=? and match_date<? and history_status='ACTIVE'",(r['a'],r['b'],lo,r['d'])).fetchall()
    if q1:
        st['same pair earlier in B1']+=1
        for h in q1: gap[(date.fromisoformat(r['d'])-date.fromisoformat(h[0])).days,h[1]]+=1
        oldset={tuple(h) for h in A.execute("select match_date,source_provider from player_match_history where player_id=? and opponent_id=? and match_date>=? and match_date<? and history_status='ACTIVE'",(r['a'],r['b'],lo,r['d']))}
        if any(tuple(h) not in oldset for h in q1): st['...added by repair']+=1
        continue
    if k in seen: continue
    seen.add(k); s=(r['surface'] or '').strip().lower() or None if 'surface' in cols else None
    p,fa=prob(A,r['a'],r['b'],r['d'],s); q,fb=prob(B,r['a'],r['b'],r['d'],s); st['n']+=1
    if abs(p-q)<1e-9: continue
    y=int(r['w'])==r['a']; ll=lambda z:-math.log(min(max(z if y else 1-z,1e-6),1-1e-6))
    t={names[r['a']][1],names[r['b']][1]}; g='WTA' if 'WTA' in t else 'ATP' if 'ATP' in t else 'UNK'
    by[r['d']].append((ll(q)-ll(p),g,fa,abs(p-q),(p>.5)==y,(q>.5)==y,ll(p),ll(q)))
print(st,gap.most_common(12))
def rep(name,f):
    days=[[x for x in v if f(x)] for v in by.values()]; days=[v for v in days if v]; al=[x for v in days for x in v]
    if len(al)<30: print(name,len(al),'too few'); return
    rng=random.Random(20261224); s=[(sum(x[0] for x in v),len(v)) for v in days]; bs=[]
    for _ in range(10000):
        z=rng.choices(s,k=len(s)); bs.append(sum(a for a,_ in z)/sum(b for _,b in z))
    bs.sort(); m=lambda i:sum(x[i] for x in al)/len(al)
    print(f'{name}: n={len(al)} days={len(days)} d={m(0):+.4f} [{bs[250]:+.4f},{bs[9750]:+.4f}] ll {m(6):.4f}->{m(7):.4f} acc {m(4):.3f}->{m(5):.3f} move {m(3):.3f}')
rep('PRIMARY',lambda x:1); rep('WTA',lambda x:x[1]=='WTA'); rep('ATP',lambda x:x[1]=='ATP'); rep('UNK',lambda x:x[1]=='UNK'); rep('both rated before',lambda x:x[2]); rep('not both rated before',lambda x:not x[2])
