"""外隊馬逐維度 vs 中性：|排名−實際名次|。判法（計之前寫死）：
主指標 = 每匹 |official−pos| − |neutral−pos|（負 = 逐維度準啲）；名次先喺完賽馬入面重排，兩邊同一批馬。
CI = 按場 bootstrap 10,000 次 seed 42。CI 上界<0 = 較好；下界>0 = 建議退回；跨零 = 未分到、維持現狀。只睇全部合資格馬，唔揀子集。"""
import sys,json,collections
from pathlib import Path
import numpy as np
R=Path('/Users/imac/wongchoi-scheduler/.agents/skills'); sys.path[:0]=[str(R.parent.parent),str(R/'hkjc_racing/hkjc_daily_auto'),str(R/'hkjc_racing/hkjc_wong_choi_auto/scripts')]
import hkjc_forward_tracker as T
import hkjc_result_position as RP
from hkjc_shadow_monitor import _prerace_snapshot
root=Path('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing')
rows=[]; keys=collections.Counter(); n=0
for m in T._meetings(root,'2026-12-13'):
    try: s,_=_prerace_snapshot(m)
    except Exception as e: print('skip',m.name,e); continue
    for rn,race in T._results_races(m).items():
        L=json.loads((s/f'Race_{rn}_Logic.json').read_text()); f=(L.get('foreign_scored') or {}).get('horses') or {}
        pos={str(r.get('horse_no')):RP.result_position(r.get('pos')) for r in race['results'] if RP.result_position(r.get('pos'))}
        fs=[h for h in f if h in pos]; n+=len(fs)
        if not fs: continue
        for h in fs: keys.update([str(sorted(f[h]))])
        rows.append((m.name,rn,{h:(f[h].get('official_rank'),f[h].get('neutral_rank'),pos[h],len(pos)) for h in fs}, (L.get('foreign_scored') or {}).get('arm_scores') is not None))
print('馬',n,'場',len(rows),'日',collections.Counter(r[0] for r in rows)); print(keys.most_common(3))
E=[];g=[];O=[];N=[];chg=0;t3=[[],[]]
for i,(d,rn,h,_) in enumerate(rows):
    for k,(o,nn,p,c) in h.items():
        if o is None or nn is None: print('缺',d,rn,k); continue
        O.append(abs(o-p));N.append(abs(nn-p));g.append(i);chg+=o!=nn; t3[0].append((o<=3)==(p<=3)); t3[1].append((nn<=3)==(p<=3))
        if o!=nn: print(d,rn,k,'逐維度',o,'中性',nn,'實際',p,'/',c)
O,N,g=map(np.array,(O,N,g)); D=O-N; r=np.random.default_rng(42); u=np.unique(g); S=np.array([D[g==x].sum() for x in u]); C=np.array([(g==x).sum() for x in u]); B=r.integers(0,len(u),(10000,len(u))); b=S[B].sum(1)/C[B].sum(1)
print('有郁',chg,'/',len(D),'逐維度平均差',O.mean(),'中性',N.mean(),'Δ',D.mean(),np.quantile(b,[.025,.975])); print('頭三判啱',np.mean(t3,1))
print('--- 補充（描述，唔改判法）')
day=np.array([rows[i][0] for i in g]);
for d in sorted(set(day)): print(d,'匹',(day==d).sum(),'Δ',round(D[day==d].mean(),2))
V=[]
for i,(d,rn,h,s) in enumerate(rows):
    s_,_=_prerace_snapshot(root/d); f=json.loads((s_/f'Race_{rn}_Logic.json').read_text())['foreign_scored']['horses']
    V+=[bool('hk_standard' in f[k]) for k,(o,nn,p,c) in h.items() if o is not None]
V=np.array(V)
for name,m in(('舊逐維度版',~V),('香港標準版（現役）',V)):
    uu=np.unique(g[m]); S=np.array([D[m&(g==x)].sum() for x in uu]);C=np.array([(m&(g==x)).sum() for x in uu]);B=r.integers(0,len(uu),(10000,len(uu)));print(name,'匹',m.sum(),'場',len(uu),'Δ',round(D[m].mean(),2),np.quantile(S[B].sum(1)/C[B].sum(1),[.025,.975]).round(2))
dd=np.unique(day);S=np.array([D[day==x].sum() for x in dd]);C=np.array([(day==x).sum() for x in dd]);B=r.integers(0,len(dd),(10000,len(dd)));print('按賽日 CI',np.quantile(S[B].sum(1)/C[B].sum(1),[.025,.975]).round(2))
