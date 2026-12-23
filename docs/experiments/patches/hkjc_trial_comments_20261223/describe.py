"""附加描述（登記咗，唔做判決）：控制同一課試閘時間；各子集生效；單尾 p。樣本內，全 dev。"""
import json, statistics, collections
import numpy as np
import fit
from fit import W, T1, t1, pack, usable, race_terms

rows, _ = fit.load()
tb = json.load(open('/Users/imac/WongChoiData/Wong Choi Horse Race Analysis/HK_Racing/HKJC_Sections/barrier_trials.json'))['trials']
allrec = sorted((e for v in tb.values() for e in v if len(e) >= 6 and e[0] <= '2024-07-31'), key=lambda e: e[0])
hist, std, day = collections.defaultdict(list), {}, None
byday = collections.defaultdict(list)
for e in allrec: byday[e[0]].append(e)
tf = {}
rec = {(c, e[0]): e for c, v in tb.items() for e in v if len(e) >= 6 and e[0] <= '2024-07-31'}
inv = collections.defaultdict(list)
for k, e in rec.items(): inv[k[1]].append((k, e))
for d in sorted(inv):
    for k, e in inv[d]:
        h = hist[(e[2], e[3], e[4])]
        h = h if len(h) >= 30 else hist[(e[2], e[3])]
        if len(h) >= 30: tf[k] = (statistics.median(h[-600:]) - min(e[5], statistics.median(h[-600:]) + 3)) / (e[3] / 1000)
    for k, e in inv[d]:
        hist[(e[2], e[3], e[4])].append(e[5]); hist[(e[2], e[3])].append(e[5])
from run import racecard
X, miss = [], [0, 0]
for r in rows:
    card, = (W / 'pack3/corpus/replay' / r['meeting']).glob(f'* Race {r["race"]} 排位表.md'); ids = racecard(card)
    q = []
    for h, t in zip(r['horses'], r['trial']):
        v = tf.get((ids[int(h['n'])][1], t['day'])) if t else None
        if t: miss[v is None] += 1
        q.append([*(t1(t) if t else [0.] * 5), v or 0., float(bool(t)), float(bool(t) and v is None)])
    X.append(np.array(q))
print('試閘時間配到／配唔到', miss)
ok = [i for i, r in enumerate(rows) if usable(r)]; beta = float(fit.fit(pack(rows, None, ok))[0])
for name, cols in (('淨評語', [0, 1, 2, 3, 4]), ('評語＋時間＋有冇試閘', list(range(8)))):
    D = pack(rows, [x[:, cols] for x in X], ok, beta); w = fit.fit(D, 1e-6)
    H = sum(x.T @ race_terms(o + x @ w)[2] @ x for o, x, _ in D); se = np.sqrt(np.diag(np.linalg.pinv(H)))
    lab = [*T1, '試閘時間', '有試閘', '時間缺']
    print(name, 'Δll vs raw', round(fit.loglik(D, w) - fit.loglik(D, w * 0), 2)); [print('   ', lab[c], f'{w[j]/beta:+.2f} 分 z={w[j]/se[j]:+.2f}') for j, c in enumerate(cols)]
base = [json.loads(l) for l in open(W / 'v4/base.jsonl')]; cand = [json.loads(l) for l in open(W / 'trialtxt/t1.jsonl')]
ch = [(a, b) for a, b in zip(base, cand) if 'horses' in a and a['date'] >= '2021-08']
print('有改分場數', sum(any(abs(h['raw'] - k['raw']) > 1e-6 for h, k in zip(a['horses'], b['horses'])) for a, b in ch), '／', len(ch),
      '；頭四次序有變', sum(a['picks'][:4] != b['picks'][:4] for a, b in ch), '；首選有變', sum(a['picks'][0] != b['picks'][0] for a, b in ch))
