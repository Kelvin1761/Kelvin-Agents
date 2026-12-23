"""EXP-20261223-15：現役組件分數喺混合之後改為足額加（full）對照現行（混合時縮細）。
用法：postblend.py <pred.csv> <v2 base.jsonl> <main-dev.jsonl> <v3 目錄> <輸出目錄>"""
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine import model_blend  # noqa: E402
P = pd.read_csv(sys.argv[1]); P = P[(P.group == 'F2') & (P.part == 'test')]
load = lambda f: [r for r in map(json.loads, open(f, encoding='utf-8')) if 'horses' in r]
raws = lambda f: {(r['meeting'], r['race']): {int(h['n']): h['raw'] for h in r['horses']} for r in load(f)}
key = lambda d, prs: (d, frozenset((int(n), round(float(w), 3)) for n, w in prs))
v2, main, out = load(sys.argv[2]), load(sys.argv[3]), Path(sys.argv[5]); out.mkdir(parents=True, exist_ok=True)
ix = {key(r['date'], ((h['n'], h['raw']) for h in r['horses'])): (r['meeting'], r['race']) for r in v2}
prob = {ix[key(d.date.iloc[0], zip(d.n, d.raw))]: dict(zip(d.n.astype(int), d.p)) for _, d in P.groupby('race')}
b, m, par = raws(sys.argv[2]), raws(sys.argv[3]), model_blend.frozen()
shrink = par['a'] / par['beta0']; print('引擎分混合後份量', round(shrink, 4))
comp = {f.name[:-13]: raws(f) for f in sorted(Path(sys.argv[4]).glob('*_revert.jsonl'))}
delta = {'reopened_pair': lambda k, n: m[k][n] - b[k][n], **{c: (lambda k, n, r=r: b[k][n] - r[k][n]) for c, r in comp.items()}}
first = min(r['date'] for r in main if (r['meeting'], r['race']) in prob)
def write(name, d):
    used = 0
    with open(out / f'{name}.jsonl', 'w', encoding='utf-8') as f:
        for r in main:
            k = (r['meeting'], r['race']); ra, p = m[k], prob.get(k)
            if p is not None and set(p) == set(ra):
                v = {n: ra[n] + x for n, x in model_blend.deltas(ra, p, par).items()}; used += 1
                if d:
                    e = {n: d(k, n) for n in ra}; mu = sum(e.values()) / len(e)
                    v = {n: v[n] + (1 - shrink) * (e[n] - mu) for n in ra}
            elif r['date'] < first: v = ra      # 第一季冇逐季向前預測，只供校準
            else: continue
            o = {n: i for i, n in enumerate(r['picks'])}
            hs = [{**h, 'raw': round(v[int(h['n'])], 6)} for h in r['horses']]
            f.write(json.dumps({**r, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], o.get(h['n'], 99)))]}, ensure_ascii=False) + '\n')
    print(name, used)
write('current', None)
for c, d in delta.items(): write(c, d)
