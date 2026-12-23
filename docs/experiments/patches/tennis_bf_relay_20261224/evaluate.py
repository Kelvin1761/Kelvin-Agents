import sqlite3,sys,math,random,collections,json
sys.path.insert(0,'src'); D,S=sys.argv[1:]
from datetime import date,timedelta
from pathlib import Path
import tennis_wc.store.db as db
from tennis_wc.model import elo_betfair as bf, match, elo_builder as eb
from tennis_wc.model.elo_history import start_of_day_rating as r0
from tennis_wc.model.features.elo import elo_probability as ep
db.get_db_path=lambda: Path(f'{D}/b3.db')
c=sqlite3.connect(f'{D}/b3.db'); c.execute(f"attach '{S}/bfwin.db' as w")
for t in('betfair_markets','betfair_results'):
    c.execute(f'drop table if exists main.{t}'); c.execute(f'create table main.{t} as select * from w.{t}')
c.commit(); c.close()
bf.ENABLED=True; bf.winner_rows.__defaults__=('2026-11-16',); setattr(match,'ELO_VERSION','v2')
print(eb.build_sackmann_elo()['betfair'])
A=sqlite3.connect(f'file:{D}/b1.db?mode=ro',uri=True); B=sqlite3.connect(f'file:{D}/b3.db?mode=ro',uri=True); B.row_factory=sqlite3.Row
relay=collections.defaultdict(list)
for x in bf.winner_rows(B,[],'2026-11-10')[0]: relay[frozenset((x['player_id'],x['opponent_id']))].append(x['match_date'])
by=collections.defaultdict(list); st=collections.Counter(); seen=set()
for m,d,a,b,w in A.execute("select m.id,m.match_date,m.player_a_id,m.player_b_id,group_concat(distinct r.winner_player_id) from matches m join match_results r on r.match_id=m.id where m.match_date between '2026-11-19' and '2026-12-23' and coalesce(m.fixture_status,'ACTIVE')='ACTIVE' group by m.id"):
    k=(frozenset((a,b)),d)
    if k in seen or ',' in w or int(w) not in(a,b): continue
    seen.add(k); D0=date.fromisoformat(d); lo=(D0-timedelta(14)).isoformat()
    if A.execute("select 1 from player_match_history where player_id=? and opponent_id=? and match_date>=? and match_date<? and history_status='ACTIVE'",(a,b,lo,d)).fetchone() or any(lo<=x<d for x in relay[k[0]]): st['same match earlier']+=1; continue
    dd=(D0-timedelta(2)).isoformat(); f=lambda c,p:(lambda v:1500. if v is None else v)(r0(c,p,dd))
    p,q=ep(f(A,a),f(A,b)),ep(f(B,a),f(B,b)); st['n']+=1
    if abs(p-q)<1e-9: continue
    y=int(w)==a; L=lambda z:-math.log(min(max(z if y else 1-z,1e-6),1)); by[d].append((L(q)-L(p),L(p),L(q),abs(p-q)))
al=[x for v in by.values() for x in v]; s=[(sum(x[0] for x in v),len(v)) for v in by.values()]; g=random.Random(20261224)
bs=sorted(sum(a for a,_ in z)/sum(b for _,b in z) for z in (g.choices(s,k=len(s)) for _ in range(10000)))
mean=lambda i:sum(x[i] for x in al)/len(al)
print(st,f'PRIMARY n={len(al)} days={len(s)} {mean(0):+.4f} [{bs[250]:+.4f},{bs[9750]:+.4f}] ll {mean(1):.4f}->{mean(2):.4f} move {mean(3):.3f}')
