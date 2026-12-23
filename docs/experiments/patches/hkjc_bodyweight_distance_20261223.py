"""EXP-20261223-19：體重×路程候選（預先登記嗰條公式）。用法：python3 本檔 <輸出.jsonl>"""
import collections, gzip, json, sys
import numpy as np
from scipy.optimize import minimize
A = "/Volumes/Kelvin Hardisk 1/WongChoi-Archive/"
BASE = A + "scratch/hkjc-surface-credit-20261222/postblend/current.jsonl"; H = A + "hkjc-history/parsed/"
season = lambda d: int(d[:4]) - (int(d[5:7]) < 9)
ids, bw = {}, {}
for l in gzip.open(H + 'sectionals.jsonl.gz', 'rt'):
    r = json.loads(l)
    for h in r['horses']:
        if str(h.get('horse_no')).isdigit(): ids[r['date'], int(r['race_no']), int(h['horse_no'])] = h['horse_id']
for l in gzip.open(H + 'horses.jsonl.gz', 'rt'):
    r = json.loads(l)
    for x in r['runs']:
        d = x.get('date', '')
        if len(d) == 10 and str(x.get('body_wt', '')).isdigit(): bw[r['horse_id'], f"{d[6:]}-{d[3:5]}-{d[:2]}"] = int(x['body_wt'])
rows = [json.loads(l) for l in open(BASE)]; fit = collections.defaultdict(list); X = []; miss = tot = 0
for r in rows:
    w = np.array([bw.get((ids.get((r['date'], r['race'], int(h['n']))), r['date']), np.nan) for h in r['horses']], float)
    tot += len(w); miss += int(np.isnan(w).sum()); s = np.clip((1800 - float(r['distance'])) / 600, 0, 1)
    x = np.nan_to_num((w - (np.nanmean(w) if (~np.isnan(w)).any() else 0)) / 100) * s; X.append(x)
    hs = r['horses']; ran = [i for i, h in enumerate(hs) if h['pos']]; n = len(ran)
    if n > 3:
        m = np.mean([hs[i]['raw'] for i in ran])
        fit[season(r['date'])] += [(hs[i]['raw'] - m, np.log(3 / (n - 3)), x[i], hs[i]['pos'] <= 3) for i in ran]
print('冇體重', miss, '/', tot); beta = {}
for s in (2021, 2022, 2023):
    a = np.array([q for k in fit if k < s for q in fit[k]], float)
    f = lambda t: np.mean(np.logaddexp(0, z := t[0] + a[:, :3] @ np.array([t[1], t[2], t[3]])) - a[:, 3] * z)
    t = minimize(f, [0, .1, 1, 0]).x; beta[s] = float(np.clip(t[3] / t[1], -5, 5)); print(s, 'fit 匹次', len(a), 'β', round(beta[s], 3))
with open(sys.argv[1], 'w', encoding='utf-8') as f:
    for r, x in zip(rows, X):
        b = beta.get(season(r['date']), 0.0); e = b * x; e = e - e.mean(); o = {n: i for i, n in enumerate(r['picks'])}
        hs = [{**h, 'raw': round(h['raw'] + float(v), 6)} for h, v in zip(r['horses'], e)]
        f.write(json.dumps({**r, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], o.get(h['n'], 99)))]}, ensure_ascii=False) + '\n')
