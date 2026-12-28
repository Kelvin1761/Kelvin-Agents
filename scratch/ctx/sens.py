"""假賽果：market_s4_new 對 p_ms4／對冇新模型嘅平均差同按日標準誤 → 估要幾多日。唔讀真賽果。"""
import sys; sys.path.insert(0,'tool')
import numpy as np, mix_blend as b, mix_data as D, mix_synth as S
base=D.load_legs([('dev.csv','dev')])[0]
for g in (.1,.3,.5):
    r=[]
    for seed in range(6):
        d=S.draw(base,g,np.random.default_rng(seed)); p,_,_=b.walk(d,['market_s4_new','market_s4'],'2026-11-11'); k=np.isfinite(p['market_s4'])
        x=b.loss(p['market_s4_new'][k],d['y'][k])-b.loss(p['market_s4'][k],d['y'][k]); q=D.boot(d['date'][k],x); r.append((q['delta'],(q['ci95'][1]-q['ci95'][0])/3.92,q['days']))
    m,se,n=np.mean(r,0); print(g,'差 %.5f 標準誤 %.5f 日 %d；八成把握要約 %s 日'%(m,se,n, round(n*((2.5+.84)*se/m)**2) if m<0 else '∞'))
