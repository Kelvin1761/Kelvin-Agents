import sys,json,re,collections,math,sqlite3  # noqa: E401
src=open('/Users/imac/wongchoi-scheduler/docs/experiments/patches/tennis_elo_shadow_forward_20261224/win.py').read()
src=src[:src.index("ns['run_shadow_report']")].replace("__import__('pathlib').Path(__file__).with_name('tune_elo_backbone_4a3b667b.py')","__import__('pathlib').Path('/Users/imac/wongchoi-scheduler/docs/experiments/patches/tennis_elo_shadow_forward_20261224/tune_elo_backbone_4a3b667b.py')")
ns = {}  # exec 會重新填返
exec(src); import numpy as np
ns['HOLDOUT_START']='2026-10-28'; rows=[r for r in ns['load_holdout']('/Users/imac/Antigravity-repo/tennis-wong-choi/tennis_wc.db') if str(r['match_date'])<='2026-12-23']
m=json.loads(rows[0]['pricing_json'])['pricing']['model']; print(list(rows[0].keys())); print({k:(v if k!='components' else v[:3]) for k,v in m.items()})
G=dict(serve_return_edge=1.10,recent_form_edge=.55,opponent_rank_bucket_edge=.55,tournament_level_edge=.35,round_performance_edge=.20,big_match_edge=.20,pressure_edge=.30,head_to_head_edge=.45,fatigue_edge=.30)
OFF={'recent_form_edge','opponent_rank_bucket_edge','tournament_level_edge','round_performance_edge','big_match_edge','pressure_edge'}
sg=lambda z:min(max(1/(1+math.exp(-z)),.02),.98); cl=lambda x:max(-1.2,min(1.2,x))
st=collections.Counter(); R=[]
for r in rows:
    m=json.loads(r['pricing_json'])['pricing']['model']; c={x['name']:x for x in m['components'] if x['active']}
    if not {'surface_elo_edge','overall_elo_edge'}&set(c): st['冇Elo主幹']+=1; continue
    e={k:g*(c[k]['probability']-.5) if k in c else 0. for k,g in G.items()}; b=m['elo_base_logit']; p=float(r['stored_pa'])
    if abs(sg(b+cl(sum(e.values())))-p)>5e-4: st['重建唔返']+=1; continue
    q=sg(b+cl(sum(v for k,v in e.items() if k not in OFF))); a=sg(b)
    s=(m.get('shadow') or {}).get('elo_base_logit'); v=None if s is None else (sg(s+cl(sum(e.values()))),sg(s+cl(sum(v for k,v in e.items() if k not in OFF))))
    R.append(dict(d=str(r['match_date']),lv=r['level'],p=p,q=q,a=a,k=float(r['market_pa']),y=float(r['y']),v=v,e=e,b=b)); st['計']+=1
print(dict(st)); L=lambda p,y:-(y*math.log(p)+(1-y)*math.log(1-p))
def ci(xs):
    by=collections.defaultdict(lambda:[0,0.]); 
    for d,x in xs: by[d][0]+=1; by[d][1]+=x
    A=np.array(list(by.values())); i=np.random.default_rng(1).integers(0,len(A),(10000,len(A))); t=A[i].sum(1); B=t[:,1]/t[:,0]
    return f"{A[:,1].sum()/A[:,0].sum():+.5f} [{np.quantile(B,.025):+.5f},{np.quantile(B,.975):+.5f}] n={int(A[:,0].sum())} 日={len(A)}"
print('主指標',ci([(r['d'],L(r['q'],r['y'])-L(r['p'],r['y'])) for r in R]))
print('全部移除',ci([(r['d'],L(r['a'],r['y'])-L(r['p'],r['y'])) for r in R]))
print('D5主幹上',ci([(r['d'],L(r['v'][1],r['y'])-L(r['v'][0],r['y'])) for r in R if r['v']]))
for n in G: print('  移除',n,ci([(r['d'],L(sg(r['b']+cl(sum(v for k,v in r['e'].items() if k!=n))),r['y'])-L(r['p'],r['y'])) for r in R]))
for lv in {r['lv'] for r in R}:
    z=[r for r in R if r['lv']==lv]
    if len(z)>=100: print('  級',lv,ci([(r['d'],L(r['q'],r['y'])-L(r['p'],r['y'])) for r in z]))
f=lambda k:np.mean([L(r[k],r['y']) for r in R]); print('正式',round(f('p'),4),'候選',round(f('q'),4),'市場',round(f('k'),4),'平均郁',round(np.mean([abs(r['p']-r['q']) for r in R]),4))
