import sys,json,collections
from pathlib import Path
import numpy as np
R=Path('/Users/imac/wongchoi-scheduler/.agents/skills'); sys.path[:0]=[str(R.parent.parent),str(R/'hkjc_racing/hkjc_daily_auto'),str(R/'hkjc_racing/hkjc_wong_choi_auto/scripts')]
import hkjc_forward_tracker as T, hkjc_result_position as RP
from hkjc_shadow_monitor import _prerace_snapshot
from hkjc_racing_engine import model_blend as MB, barrier_trial as BT
ERR=[]
TAB=BT.load_table()
def BT_table():
    return TAB
root=Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing')
rk=lambda s:{h:i for i,(h,_) in enumerate(sorted(s.items(),key=lambda x:(-x[1],int(x[0]))),1)}
def neutral_engine_raw(auto):
    """Undo the foreign shift for the whole field, including local horses."""
    live = auto.get('foreign_live') or {}
    if 'neutral_raw' in live:
        return float(live['neutral_raw'])
    shifts = []
    for profile in (auto.get('shadow_profiles') or {}).values():
        flags = [f for f in (profile.get('sip_flags') or []) if f.get('reason') == 'foreign_live']
        if flags:
            shifts.append(sum(float(f['boost']) for f in flags))
    if shifts and max(shifts) - min(shifts) > 0.0001:
        raise ValueError('contradictory foreign_live shadow shifts')
    post = float(auto.get('model_blend_delta') or 0) + float(auto.get('trial_score_delta') or 0)
    return float(auto['ability_score_raw']) - post - (shifts[0] if shifts else 0.0)

R0=[]
for m in T._meetings(root,'2026-12-13'):
    try:s,_=_prerace_snapshot(m)
    except Exception:continue
    for rn,race in T._results_races(m).items():
        L=json.loads((s/f'Race_{rn}_Logic.json').read_text()); F=L.get('foreign_scored') or {}; f=F.get('horses') or {}
        pos={str(r['horse_no']):RP.result_position(r.get('pos')) for r in race['results'] if RP.result_position(r.get('pos'))}
        fs=[h for h in f if h in pos]
        if not fs: continue
        H=L['horses']; a={h:(H[h].get('python_auto') or {}) for h in H}
        blend=any('model_blend_delta' in x for x in a.values()); trial=any(x.get('trial_score_delta') for x in a.values())
        final=rk({h:x['ability_score_raw'] for h,x in a.items() if x.get('ability_score_raw') is not None and h in pos})
        arm=F.get('arm_scores'); A={k:rk({h:v for h,v in d.items() if h in pos}) for k,d in arm.items()} if arm else {}
        # 去除後置（試閘、混合）嘅階段分
        post=lambda x: float(x.get('model_blend_delta') or 0)+float(x.get('trial_score_delta') or 0)
        eng=rk({h:x['ability_score_raw']-post(x) for h,x in a.items() if x.get('ability_score_raw') is not None and h in pos})
        neutral={}
        for h,x in a.items():
            if h not in pos or x.get('ability_score_raw') is None: continue
            neutral[h]=neutral_engine_raw(x)
        N=rk(neutral); tr={h:float(a[h].get('trial_score_delta') or 0) for h in neutral}; trd=dict(tr)
        if trial:
            tab=BT_table()
            for h in neutral:
                if 'neutral_raw' in (a[h].get('foreign_live') or {}):
                    hh=json.loads(json.dumps(H[h])); hh['python_auto']['reason_codes']=['debut_neutral']
                    e=BT.evaluate(hh,m.name[:10],tab); trd[h]=e[0] if e else 0.0
            g=lambda q:{h:v-sum(q.values())/len(q) for h,v in q.items()}
        pb={h:a[h].get('model_blend_p') for h in neutral}
        if blend and all(v is not None for v in pb.values()):
            de=MB.deltas({h:neutral[h] for h in neutral},pb,MB.frozen())
            chk=MB.deltas({h:a[h]['ability_score_raw']-post(a[h]) for h in neutral},pb,MB.frozen()); err=max(abs(chk[h]-float(a[h].get('model_blend_delta') or 0)) for h in neutral); ERR.append((m.name[:10],rn,round(err,3)))
        else: de={h:0.0 for h in neutral}
        NB=rk({h:neutral[h]+de[h]+tr[h] for h in neutral}); NT=rk({h:neutral[h]+de[h]+trd[h] for h in neutral})
        for h in fs:
            fa=H[h].get('foreign_assessment') or {}
            R0.append(dict(d=m.name[:10],r=rn,h=h,pos=pos[h],n=len(pos),blend=blend,trial=trial,off=f[h].get('official_rank'),neu=f[h].get('neutral_rank'),final=final.get(h),eng=eng.get(h),N=N.get(h),NB=NB.get(h),NT=NT.get(h),**{'arm_'+k:v.get(h) for k,v in A.items()},hk=bool(f[h].get('hk_standard')),comp=fa.get('components')))
json.dump(R0,open(sys.argv[1],'w'))
for d,b in sorted({(x['d'],(x['blend'],x['trial'])) for x in R0}): print(d,'blend/trial',b)
def cmp(rows,x,y):
    rows=[r for r in rows if r.get(x) is not None and r.get(y) is not None]
    if not rows: return 'n/a'
    D=np.array([abs(r[x]-r['pos'])-abs(r[y]-r['pos']) for r in rows]); k=[(r['d'],r['r']) for r in rows]; u=sorted(set(k)); g=np.array([u.index(z) for z in k])
    S=np.bincount(g,D,len(u));C=np.bincount(g,minlength=len(u));B=np.random.default_rng(42).integers(0,len(u),(10000,len(u)))
    return f'n={len(rows)} {x} {np.mean([abs(r[x]-r["pos"]) for r in rows]):.2f} vs {y} {np.mean([abs(r[y]-r["pos"]) for r in rows]):.2f} Δ {D.mean():+.2f} {np.quantile(S[B].sum(1)/C[B].sum(1),[.025,.975]).round(2)}'
hk=[r for r in R0 if r['hk']]; old=[r for r in R0 if not r['hk']]
print('原判法 全部',cmp(R0,'off','neu'));
for nm,s in (('全部',R0),('舊版',old),('現役版',hk)):
    print(nm,'引擎階段',cmp(s,'eng','N')); print(nm,'加返試閘同混合',cmp(s,'final','NB'))
    print(nm,'加返混合同初出試閘',cmp(s,'final','NT'))
print('混合重算對數',ERR)
print('封存三臂',cmp(hk,'arm_new','arm_neutral'),'|',cmp(hk,'arm_old','arm_neutral'))
print(json.dumps(hk[0]['comp'],ensure_ascii=False)[:300])
