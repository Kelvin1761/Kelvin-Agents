"""L200 篩選（Opus 2026-12-14，跟 Astra 草案）：上仗最後 400 米入面 d = 第一個200 − 最後200（大 = 減速少）。
同場 ≥6 匹有效；S=1[d > 同場中位數]；連續版 c = d − 同場中位數（截 ±1 秒）。只用早過今仗嘅最近一次香港出賽，缺失中性。
p_base = logistic(a+b·raw) 前季 fit；候選 logit p = logit p_base + β·(x − 場均)，β 前季 fit（首季 2022/23 只累積，評 2023/24）。
另報 2022/23 用同季前段 fit（探索）。"""
import gzip, json, math, random, sys
from collections import defaultdict
import numpy as np
SEC = '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/hkjc-history/parsed/sectionals.jsonl.gz'
BL = '/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/exp-guest-history-colab/results/baseline.jsonl'
feat = defaultdict(list)   # horse_id -> [(date, S, c)]
idmap = {}                 # (date, race_no, horse_no) -> horse_id
with gzip.open(SEC, 'rt') as f:
    for l in f:
        r = json.loads(l)
        if r['date'] > '2024-07-31': continue
        ds = {}
        for h in r['horses']:
            try: idmap[(r['date'], int(r['race_no']), int(h['horse_no']))] = h['horse_id']
            except Exception: pass
            secs = h.get('sections') or []
            if not secs: continue
            s = secs[-1].get('sub200') or []
            if len(s) == 2 and abs(s[0]+s[1]-secs[-1]['time']) <= 0.02: ds[h['horse_id']] = s[0]-s[1]
        if len(ds) >= 6:
            med = float(np.median(list(ds.values())))
            for hid, d in ds.items(): feat[hid].append((r['date'], 1.0 if d > med else 0.0, max(-1, min(1, d-med))))
for v in feat.values(): v.sort()
def season(d): y, m = int(d[:4]), int(d[5:7]); return y if m >= 9 else y-1
import os
OR='/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/_research_old_season_results'
odds={}
for fn in sorted(os.listdir(OR)):
    if not fn.endswith('.json') or fn[:10] < '2022-09-01' or fn[:10] > '2024-07-31': continue
    for rn, rr in json.load(open(os.path.join(OR, fn))).items():
        res = rr.get('results') or []; inv = {}
        for x in res:
            try: inv[int(x['horse_no'])] = 1/float(x['win_odds'])
            except Exception: pass
        t = sum(inv.values())
        for k, v in inv.items(): odds[(fn[:10], int(rn), k)] = v/t
rows = []
for l in open(BL):
    r = json.loads(l)
    if r['date'] < '2022-09-01': continue
    for h in r['horses']:
        if not isinstance(h.get('pos'), int) or h['pos'] <= 0: continue
        hid = idmap.get((r['date'], r['race'], h['n'])); S = c = None
        if hid:
            prev = [x for x in feat.get(hid, []) if x[0] < r['date']]
            # 最近一次香港出賽要有效：同最近一次賽事日期對（冇就中性，唔跳去更早）
            if prev: S, c = prev[-1][1], prev[-1][2]
        pm = odds.get((r['date'], r['race'], h['n']))
        if pm is None: continue
        rows.append(dict(lm=math.log(pm), date=r['date'], s=season(r['date']), key=(r['date'], r['race']), raw=h['raw'], y=1.0 if h['pos'] <= 3 else 0.0, S=S, c=c))
print('runners', len(rows), 'with feature', sum(x['S'] is not None for x in rows))
def fit(X, y):
    X = np.column_stack([np.ones(len(X)), X]); w = np.zeros(X.shape[1])
    for _ in range(40):
        p = 1/(1+np.exp(-X@w)); w -= np.linalg.solve((X*(p*(1-p))[:,None]).T@X+1e-6*np.eye(len(w)), X.T@(p-y))
    return w
# p_base：2023/24 用 2022/23 fit；2022/23 用自己（探索）
for s in (2022, 2023):
    tr = [x for x in rows if x['s'] == (2022 if s == 2023 else 2022)]
    w = fit(np.array([[x['raw'], x['lm']] for x in tr]), np.array([x['y'] for x in tr]))
    for x in rows:
        if x['s'] == s: x['pb'] = 1/(1+math.exp(-(w[0]+w[1]*x['raw']+w[2]*x['lm'])))
lg = lambda p: math.log(p/(1-p)); ll = lambda p, y: -(y*math.log(p)+(1-y)*math.log(1-p))
for var in ('S', 'c'):
    byr = defaultdict(list)
    for x in rows: byr[x['key']].append(x)
    for rs in byr.values():
        v = [x[var] for x in rs if x[var] is not None]; m = sum(v)/len(v) if v else 0
        for x in rs: x['z'] = (x[var]-m) if x[var] is not None else 0.0
    tr = [x for x in rows if x['s'] == 2022]; b = 0.0
    for _ in range(30):
        g = h = 0.0
        for x in tr:
            p = 1/(1+math.exp(-(lg(x['pb'])+b*x['z']))); g += (p-x['y'])*x['z']; h += p*(1-p)*x['z']**2
        b -= g/(h+1e-6)
    out = defaultdict(lambda: [0.0, 0.0, 0])
    for x in rows:
        if x['s'] != 2023: continue
        pc = 1/(1+math.exp(-(lg(x['pb'])+b*x['z']))); o = out[x['date']]
        o[0] += ll(x['pb'], x['y']); o[1] += ll(pc, x['y']); o[2] += 1
    days = sorted(out); N = sum(out[k][2] for k in days)
    delta = (sum(out[k][1] for k in days)-sum(out[k][0] for k in days))/N
    random.seed(20261214); bs = []
    for _ in range(2000):
        sm = [random.choice(days) for _ in days]; n = sum(out[k][2] for k in sm)
        bs.append((sum(out[k][1] for k in sm)-sum(out[k][0] for k in sm))/n)
    bs.sort()
    # 原始上名率差（2023/24，控制前）
    a = [x['y']-x['pb'] for x in rows if x['s'] == 2023 and x['z'] > 0]; bb = [x['y']-x['pb'] for x in rows if x['s'] == 2023 and x['z'] < 0]
    print(f"{var}: β(22/23 fit)={b:.3f}  評 2023/24 Δlog-loss {delta:+.6f} [{bs[50]:+.6f},{bs[1949]:+.6f}] p(Δ≥0)={sum(v>=0 for v in bs)/2000:.3f} days={len(days)} n={N}  殘差 高組 {np.mean(a):+.4f} 低組 {np.mean(bb):+.4f}")
