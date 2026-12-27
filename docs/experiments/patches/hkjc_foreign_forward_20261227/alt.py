# ruff: noqa: F821
import json,sys,numpy as np
from pathlib import Path
exec(open(sys.argv[2]).read().split("R0=[]")[0])
R0=json.load(open(sys.argv[1])); out=[]
import collections
by=collections.defaultdict(list)
for r in R0: by[(r['d'],r['r'])].append(r)
for (d,rn),rs in by.items():
    m=next(x for x in T._meetings(root,'2026-12-13') if x.name.startswith(d)); s,_=_prerace_snapshot(m)
    L=json.loads((s/f'Race_{rn}_Logic.json').read_text()); H=L['horses']; pos={str(q['horse_no']):RP.result_position(q.get('pos')) for q in T._results_races(m)[rn]['results'] if RP.result_position(q.get('pos'))}
    a={h:H[h]['python_auto'] for h in H if h in pos and (H[h].get('python_auto') or {}).get('ability_score_raw') is not None}
    post=lambda x: float(x.get('model_blend_delta') or 0)+float(x.get('trial_score_delta') or 0)
    neu={h:((x.get('foreign_live') or {}).get('neutral_raw',x['ability_score_raw']-post(x)))+post(x) for h,x in a.items()}
    fin={h:x['ability_score_raw'] for h,x in a.items()}
    comp={h:((H[h].get('foreign_assessment') or {}).get('components') or {}) for h in a}
    arms={'neutral':neu,'live':fin}
    for w in (.25,.5): arms[f'shrink{w}']={h:neu[h]+w*(fin[h]-neu[h]) for h in a}
    arms['noblendpost']= {h:neu[h]-post(a[h]) for h in a}
    # 國際評分：只加評分差分 (rating-60)*w 落外隊馬
    F={r['h'] for r in rs}
    for w in (.05,.1,.2): arms[f'rating{w}']={h:neu[h]+(w*((comp[h].get('rating') or 60)-60) if h in F else 0) for h in a}
    rks={k:rk(v) for k,v in arms.items()}
    for r in rs: out.append(dict(r,**{'x_'+k:v[r['h']] for k,v in rks.items()},rat=comp[r['h']].get('rating')))
src=open(sys.argv[2]).read(); exec(src[src.index('def cmp'):src.index('hk=[r')])
print('有國際評分',sum(o['rat'] is not None for o in out),'/',len(out))
for nm,sel in (('全部',out),('訪港馬等舊版28',[o for o in out if not o['hk']]),('零港績自購24',[o for o in out if o['hk']])):
    print('==',nm,'中性：實際−預測 平均',round(np.mean([o['pos']-o['x_neutral'] for o in sel]),2),'隨機排平均差',round(np.mean([np.mean(np.abs(np.arange(1,o['n']+1)-o['pos'])) for o in sel]),2))
    for k in ('live','shrink0.25','shrink0.5','rating0.05','rating0.1','rating0.2'): print(cmp(sel,'x_'+k,'x_neutral'))
