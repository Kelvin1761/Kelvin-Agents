"""EXP-20261222-31／-32：v5 同一 Δlog-loss 嘅賽日 bootstrap（10,000）單尾 p＋Holm；另出疊加版（Δraw 相加，描述用）。
用法：holm_combo.py <base> <out_dir> 名=檔 ..."""
import json, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_reflector/scripts'))
import hkjc_replay_compare_v5 as v  # noqa: E402
B = v.load(sys.argv[1]); out = Path(sys.argv[2]); cands = dict(a.split('=', 1) for a in sys.argv[3:])
C = {n: v.load(p) for n, p in cands.items()}
def stack(names, path):
    with open(path, 'w') as f:
        for k, x in B.items():
            add = defaultdict(float)
            for n in names:
                for h, b in zip(C[n][k]['horses'], x['horses']):
                    assert h['n'] == b['n']; add[h['n']] += h['raw'] - b['raw']
            y = dict(x); y['horses'] = [dict(h, raw=round(h['raw'] + add[h['n']], 4)) for h in x['horses']]
            y['picks'] = [h['n'] for h in sorted(y['horses'], key=lambda h: -h['raw'])]
            f.write(json.dumps(y, ensure_ascii=False) + '\n')
def delta(c):
    devk = [k for k in sorted(B) if v.WIN['dev'][0] <= B[k]['date'] <= v.WIN['dev'][1]]; test = v.dev_scored_keys(B, sorted(set(B) & set(c))); par = {}
    for ts in (2021, 2022, 2023):
        tr = [k for k in devk if v.season(B[k]['date']) < ts]; par[ts] = v.fit([B[k] for k in tr]), v.fit([c[k] for k in tr])
    day = defaultdict(lambda: [0., 0]); sea = defaultdict(lambda: [0., 0])
    for k in test:
        pb, pc = par[v.season(B[k]['date'])]; lb, n = v.ll(B[k], pb); lc, _ = v.ll(c[k], pc)
        for acc, key in ((day, B[k]['date']), (sea, v.season(B[k]['date']))): acc[key][0] += lc - lb; acc[key][1] += n
    a = np.array([day[d] for d in sorted(day)]); g = np.random.default_rng(20261222).integers(0, len(a), (10000, len(a))); bs = a[g].sum(1); bs = bs[:, 0] / bs[:, 1]
    return a[:, 0].sum() / a[:, 1].sum(), np.percentile(bs, [2.5, 97.5]), (np.sum(bs >= 0) + 1) / 10001, {s: round(x / n, 5) for s, (x, n) in sorted(sea.items())}
res = {n: delta(c) for n, c in C.items()}
fam = sorted((n for n in res if not n.startswith('_')), key=lambda n: res[n][2]); ok = True
for i, n in enumerate(fam):
    d, ci, p, s = res[n]; ok = ok and p <= .025 / (len(fam) - i); print(f'{n}: Δ {d:+.5f} [{ci[0]:+.5f},{ci[1]:+.5f}] 單尾p={p:.4f} Holm門檻={.025/(len(fam)-i):.4f} {"過" if ok else "唔過"} 逐季 {s}')
for i, n in enumerate(n for n in res if n.startswith('_')): d, ci, p, s = res[n]; print(f'描述 {n}: Δ {d:+.5f} [{ci[0]:+.5f},{ci[1]:+.5f}] p={p:.4f} {s}')
for names in (('SD', 'B'), ('SD', 'A'), ('SD', 'B', '_F50'), ('B', '_F50')):
    if all(n in C for n in names): stack(names, out / ('stack_' + '_'.join(names) + '.jsonl'))
