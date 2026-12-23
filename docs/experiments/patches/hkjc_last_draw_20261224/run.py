"""EXP-20261224-41：現行混合分 + 0.18 ×（上仗檔位 − 6.5，場內置中）。
用法：run.py <features.csv.gz> <v2 base.jsonl> <x_full.jsonl> <輸出.jsonl>"""
import json, sys, collections
import pandas as pd
GAIN = 0.18
F = pd.read_csv(sys.argv[1], usecols=['date', 'race', 'n', 'raw', 'x_l1_draw', 'x_days'])
load = lambda f: [json.loads(x) for x in open(f, encoding='utf-8')]
key = lambda d, prs: (d, frozenset((int(n), round(float(w), 3)) for n, w in prs))
ix = {key(r['date'], ((h['n'], h['raw']) for h in r['horses'])): (r['meeting'], r['race']) for r in load(sys.argv[2]) if 'horses' in r}
draw = {}
for (d, _), g in F.groupby(['date', 'race']):
    draw[ix[key(d, zip(g.n, g.raw))]] = {int(n): (None if pd.isna(x) else float(x)) for n, x in zip(g.n, g.x_l1_draw)}
st, base = collections.Counter(), load(sys.argv[3])
with open(sys.argv[4], 'w', encoding='utf-8') as out:
    for r in base:
        m = draw.get((r['meeting'], r['race']))
        if m is None or set(m) != {int(h['n']) for h in r['horses']}:
            st['配唔到'] += 1; out.write(json.dumps(r, ensure_ascii=False) + '\n'); continue
        d = {n: 0.0 if x is None else x - 6.5 for n, x in m.items()}; mu = sum(d.values()) / len(d)
        st['馬'] += len(d); st['有上仗檔位'] += sum(x is not None for x in m.values())
        v = {int(h['n']): h['raw'] + GAIN * (d[int(h['n'])] - mu) for h in r['horses']}
        o = {n: i for i, n in enumerate(r['picks'])}
        hs = [{**h, 'raw': round(v[int(h['n'])], 6)} for h in r['horses']]
        picks = [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], o.get(h['n'], 99)))]
        st['場'] += 1; st['換首選'] += picks[0] != r['picks'][0]
        out.write(json.dumps({**r, 'horses': hs, 'picks': picks}, ensure_ascii=False) + '\n')
print(dict(st))
