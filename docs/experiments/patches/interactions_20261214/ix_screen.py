"""EXP-20261214-01 J1 篩選（Opus）：用 EXP-20261209-01 baseline 回放每匹輸出（dev ≤2024-07-31）。
p_base = logistic(a + b·raw)（前季 fit）；e = 1[頭三] − p_base；
J1 z = R(騎師,精確米數) − R(騎師,其他米數)，R = Σe/(n+k)，只用早過今日嘅賽果；門檻 精確≥20、對照≥80、k=60/120。
候選 p = logistic(logit p_base + β·z)，β 前季 fit。評估季 2021/22–2023/24，按賽日 bootstrap 2000。"""
import json, math, random, sys
from collections import defaultdict
import numpy as np
P = sys.argv[1]; MODE = sys.argv[2]
races = [json.loads(l) for l in open(P)]
races.sort(key=lambda r: (r['date'], r['race']))
def season(d):  # HK 季 9 月開
    y, m = int(d[:4]), int(d[5:7]); return y if m >= 9 else y - 1
import re, os
BASE='/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/replay_all'
def draws_for(r):
    venue_dir = 'HappyValley' if '跑馬地' in r['venue'] else 'ShaTin'
    p = Path(BASE)/f"{r['date']}_{venue_dir}"/f"{r['date'][5:]} Race {r['race']} 排位表.md"
    out = {}
    if not p.exists(): return out
    num = None
    for line in p.read_text(encoding='utf-8').splitlines():
        if line.startswith('馬號:'): num = int(re.sub(r'\D','',line) or 0)
        elif line.startswith('檔位:') and num is not None:
            v = re.sub(r'\D','',line); out[num] = int(v) if v else None
    return out
from pathlib import Path
def grp(r):
    d=r['distance']; g='HV' if '跑馬地' in r['venue'] else ('AWT' if r.get('awt') else ('STR' if d==1000 else 'ST'))
    return g+('S' if d<=1200 else 'L')
band=lambda d: 'I' if d<=4 else ('C' if d<=9 else 'O')
assert all(r['date']<='2024-07-31' for r in races)
rows = []
for r in races:
    dm = draws_for(r)
    for h in r['horses']:
        if not isinstance(h.get('pos'), int) or h['pos'] <= 0: continue
        rows.append(dict(date=r['date'], s=season(r['date']), key=(r['date'], r['race']), dist=r['distance'],
                         venue=('AWT' if r.get('awt') else r['venue']), j=h.get('jockey_name'), raw=h['raw'],
                         y=1.0 if h['pos'] <= 3 else 0.0, g=grp(r), b=(band(dm[h['n']]) if dm.get(h['n']) else None)))
print('runners', len(rows), 'seasons', sorted(set(x['s'] for x in rows)))
def fit_logit(X, y, l2=1e-3, it=50):
    X = np.column_stack([np.ones(len(X)), X]); w = np.zeros(X.shape[1])
    for _ in range(it):
        p = 1/(1+np.exp(-X@w)); g = X.T@(p-y) + l2*w; H = (X*(p*(1-p))[:,None]).T@X + l2*np.eye(len(w))
        w -= np.linalg.solve(H, g)
    return w
seasons = sorted(set(x['s'] for x in rows))
# p_base walk-forward: season s 用 < s 嘅季 fit；第一季用自己（只作暖機，唔評估）
for s in seasons:
    tr = [x for x in rows if x['s'] < s] or [x for x in rows if x['s'] == s]
    w = fit_logit(np.array([[x['raw']] for x in tr]), np.array([x['y'] for x in tr]))
    for x in rows:
        if x['s'] == s: x['pb'] = 1/(1+math.exp(-(w[0]+w[1]*x['raw'])))
# as-of J1 z：逐日，先計今日特徵（用之前累積），日完先更新
acc = defaultdict(lambda: [0.0, 0])   # (j, dist) -> [Σe, n]
tot = defaultdict(lambda: [0.0, 0])   # j -> [Σe, n]
bydate = defaultdict(list)
for x in rows: bydate[x['date']].append(x)
for d in sorted(bydate):
    for x in bydate[d]:
        K = (x['j'],) if MODE=='J1' else (x['g'], x['b'])
        a = acc[K+(x['dist'],)]; t = tot[K]
        oth = [t[0]-a[0], t[1]-a[1]]
        ok = (x['j'] and a[1] >= 20 and oth[1] >= 80) if MODE=='J1' else (x['b'] and a[1] >= 80 and oth[1] >= 80)
        if ok:
            x['z'] = a[0]/(a[1]+(60 if MODE=='J1' else 120)) - oth[0]/(oth[1]+120)
        else:
            x['z'] = 0.0
    for x in bydate[d]:
        K = (x['j'],) if MODE=='J1' else (x['g'], x['b'])
        e = x['y'] - x['pb']; acc[K+(x['dist'],)][0] += e; acc[K+(x['dist'],)][1] += 1
        tot[K][0] += e; tot[K][1] += 1
# 場內置中
byrace = defaultdict(list)
for x in rows: byrace[x['key']].append(x)
for rs in byrace.values():
    m = sum(x['z'] for x in rs)/len(rs)
    for x in rs: x['zc'] = x['z'] - m
lg = lambda p: math.log(p/(1-p))
ll = lambda p, y: -(y*math.log(p) + (1-y)*math.log(1-p))
ev = [s for s in seasons if s >= seasons[0]+1]
out = defaultdict(lambda: [0.0, 0.0, 0])  # date -> [Σll_base, Σll_cand, n]
for s in ev:
    tr = [x for x in rows if x['s'] < s and x['s'] > seasons[0]-1 and x['s'] != seasons[0]] or [x for x in rows if x['s'] < s]
    # β：offset logistic，只 fit 斜率
    b = 0.0
    for _ in range(30):
        g = h = 0.0
        for x in tr:
            p = 1/(1+math.exp(-(lg(x['pb']) + b*x['zc']))); g += (p-x['y'])*x['zc']; h += p*(1-p)*x['zc']**2
        b -= g/(h+1e-6)
    nz = sum(1 for x in rows if x['s'] == s and x['z'] != 0)
    print(f'season {s}/{s+1-2000}: beta={b:.3f}  nonzero z={nz}')
    for x in rows:
        if x['s'] != s: continue
        pc = 1/(1+math.exp(-(lg(x['pb']) + b*x['zc'])))
        o = out[x['date']]; o[0] += ll(x['pb'], x['y']); o[1] += ll(pc, x['y']); o[2] += 1
sea=defaultdict(lambda:[0.0,0.0,0])
for d in out:
    k=season(d); sea[k][0]+=out[d][0]; sea[k][1]+=out[d][1]; sea[k][2]+=out[d][2]
for k in sorted(sea): print(f'  season {k}: Δ={(sea[k][1]-sea[k][0])/sea[k][2]:+.6f} n={sea[k][2]}')
days = sorted(out); N = sum(out[d][2] for d in days)
delta = (sum(out[d][1] for d in days) - sum(out[d][0] for d in days))/N
random.seed(20261214); bs = []
for _ in range(2000):
    smp = [random.choice(days) for _ in days]; n = sum(out[d][2] for d in smp)
    bs.append((sum(out[d][1] for d in smp) - sum(out[d][0] for d in smp))/n)
bs.sort(); p1 = sum(1 for v in bs if v >= 0)/len(bs)
print(f'{MODE} drawcov={sum(1 for x in rows if x["b"])/len(rows):.3f} Δlog-loss per runner {delta:+.6f} [{bs[50]:+.6f},{bs[1949]:+.6f}]  one-sided p(Δ>=0)={p1:.3f}  days={len(days)} runners={N}')
