"""AU 交互殘差篩選（Opus 2026-12-14）。base dump：au-formdedupe-20261213/base.json，只用 ≥2026-08-05 乾淨語料。
p_base = logistic(a+b·ability)（按月 walk-forward，只用之前月份）；e=1[頭三]−p_base；
z = R(目標格) − R(對照格)，R=Σe/(n+k)，只用早過今日；候選 logit(p)=logit(p_base)+β·z（β 用之前月份 fit）。評估 2026-09 起，按賽日 bootstrap。"""
import json, math, random, re, sys
from collections import defaultdict
import numpy as np
MODE = sys.argv[1]; MINT, MINC, KT, KC = 40, 80, 60, 120
d = json.load(open('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/au-formdedupe-20261213/base.json'))['races']
d = [r for r in d if r['date'] >= '2026-08-05']
rows = []
for r in d:
    venue = re.sub(r'\s+Race.*$', '', r['meeting'][11:]).strip()
    for x in r['rows']:
        if not isinstance(x.get('pos'), int) or x['pos'] <= 0 or x.get('ability') is None: continue
        m = re.search(r'\d+', str(x.get('distance') or '')); dist = int(m.group()) if m else None
        b = x.get('barrier'); fn = x.get('field_n') or r['field']
        band = None if not b else ('I' if b <= max(2, round(fn*0.3)) else ('O' if b > round(fn*0.7) else 'C'))
        st = str(x.get('style') or '').split('/')[0].strip()
        rows.append(dict(date=r['date'], mon=r['date'][:7], key=(r['meeting'], r['race']), venue=venue, dist=dist,
                         band=band, style=st, ab=x['ability'], y=1.0 if x['pos'] <= 3 else 0.0))
print(MODE, 'runners', len(rows), 'races', len({x['key'] for x in rows}))
def fit(X, y, it=40):
    X = np.column_stack([np.ones(len(X)), X]); w = np.zeros(X.shape[1])
    for _ in range(it):
        p = 1/(1+np.exp(-X@w)); w -= np.linalg.solve((X*(p*(1-p))[:,None]).T@X + 1e-4*np.eye(len(w)), X.T@(p-y))
    return w
mons = sorted({x['mon'] for x in rows})
for mo in mons:
    tr = [x for x in rows if x['mon'] < mo] or [x for x in rows if x['mon'] == mo]
    w = fit(np.array([[x['ab']] for x in tr]), np.array([x['y'] for x in tr]))
    for x in rows:
        if x['mon'] == mo: x['pb'] = 1/(1+math.exp(-(w[0]+w[1]*x['ab'])))
def cells(x):
    if MODE == 'VB':  return ((x['venue'], x['band']), (x['venue'],)) if x['band'] else (None, None)
    if MODE == 'D1':  return ((x['venue'], x['band'], x['dist']), (x['venue'], x['band'])) if x['band'] and x['dist'] else (None, None)
    if MODE == 'DS':  return ((x['venue'], x['band'], x['style']), (x['venue'], x['style'])) if x['band'] and x['style'] not in ('', '未知') else (None, None)
acc = defaultdict(lambda: [0.0, 0])
byd = defaultdict(list)
for x in rows: byd[x['date']].append(x)
for day in sorted(byd):
    for x in byd[day]:
        t, c = cells(x); x['z'] = 0.0
        if t is None: continue
        a = acc[t]; p = acc[c]; o = [p[0]-a[0], p[1]-a[1]]
        if a[1] >= MINT and o[1] >= MINC: x['z'] = a[0]/(a[1]+KT) - o[0]/(o[1]+KC)
    for x in byd[day]:
        t, c = cells(x)
        if t is None: continue
        e = x['y']-x['pb']
        for k in (t, c): acc[k][0] += e; acc[k][1] += 1
byr = defaultdict(list)
for x in rows: byr[x['key']].append(x)
for rs in byr.values():
    m = sum(x['z'] for x in rs)/len(rs)
    for x in rs: x['zc'] = x['z']-m
lg = lambda p: math.log(p/(1-p)); ll = lambda p, y: -(y*math.log(p)+(1-y)*math.log(1-p))
out = defaultdict(lambda: [0.0, 0.0, 0]); betas = []
for mo in [m for m in mons if m >= '2026-09']:
    tr = [x for x in rows if x['mon'] < mo]; b = 0.0
    for _ in range(30):
        g = h = 0.0
        for x in tr:
            p = 1/(1+math.exp(-(lg(x['pb'])+b*x['zc']))); g += (p-x['y'])*x['zc']; h += p*(1-p)*x['zc']**2
        b -= g/(h+1e-6)
    betas.append(round(b, 2))
    for x in rows:
        if x['mon'] != mo: continue
        pc = 1/(1+math.exp(-(lg(x['pb'])+b*x['zc']))); o = out[x['date']]
        o[0] += ll(x['pb'], x['y']); o[1] += ll(pc, x['y']); o[2] += 1
days = sorted(out); N = sum(out[k][2] for k in days)
delta = (sum(out[k][1] for k in days)-sum(out[k][0] for k in days))/N
random.seed(20261214); bs = []
for _ in range(2000):
    s = [random.choice(days) for _ in days]; n = sum(out[k][2] for k in s)
    bs.append((sum(out[k][1] for k in s)-sum(out[k][0] for k in s))/n)
bs.sort(); nz = sum(1 for x in rows if x['z'] != 0 and x['mon'] >= '2026-09')
print(f"{MODE} β(月)={betas} 非零z={nz} Δlog-loss {delta:+.6f} [{bs[50]:+.6f},{bs[1949]:+.6f}] p(Δ≥0)={sum(v>=0 for v in bs)/2000:.3f} days={len(days)} runners={N}")
