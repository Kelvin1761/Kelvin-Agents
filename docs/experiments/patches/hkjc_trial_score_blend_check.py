"""EXP-20261223-10 上線前核對：live 出牌係「引擎＋新模型」混合分，試閘 R2 喺混合之後仲有冇用（dev 2021/22–2023/24 逐季向前預測）。
p 用已封存嘅 TabICL 預測（佢見到嘅引擎分冇試閘），係數、混合權重全部凍結，冇擬合。
用法：hkjc_trial_score_blend_check.py <pred.csv> <v2 base.jsonl> <base_dev> <cand_dev> <輸出資料夾>"""
import json, sys
from pathlib import Path
import pandas as pd
ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine import model_blend  # noqa: E402
P = pd.read_csv(sys.argv[1]); P = P[(P.group == 'F2') & (P.part == 'test')]
load = lambda f: [json.loads(x) for x in open(f, encoding='utf-8')]
key = lambda d, prs: (d, frozenset((int(n), round(float(w), 3)) for n, w in prs))
ix = {key(r['date'], ((h['n'], h['raw']) for h in r['horses'])): (r['meeting'], r['race']) for r in load(sys.argv[2])}
prob = {ix[key(d.date.iloc[0], zip(d.n, d.raw))]: dict(zip(d.n.astype(int), d.p)) for _, d in P.groupby('race')}
out, par = Path(sys.argv[5]), model_blend.frozen(); out.mkdir(parents=True, exist_ok=True)
base, cand = load(sys.argv[3]), load(sys.argv[4])
assert [(r['meeting'], r['race']) for r in base] == [(r['meeting'], r['race']) for r in cand]
first = min(r['date'] for r in base if (r['meeting'], r['race']) in prob)
arms = {k: open(out / f'x_{k}.jsonl', 'w', encoding='utf-8') for k in ('base', 'in', 'full')}   # full = 正式做法：混合之後足額加
n = 0
for a, b in zip(base, cand):
    p, raw = prob.get((a['meeting'], a['race'])), {}
    ra, rb = ({int(h['n']): h['raw'] for h in r['horses']} for r in (a, b))
    if p is not None and set(p) == set(ra):
        da, db = model_blend.deltas(ra, p, par), model_blend.deltas(rb, p, par); n += 1
        raw = {'base': {k: ra[k] + da[k] for k in ra}, 'in': {k: rb[k] + db[k] for k in ra}, 'full': {k: rb[k] + da[k] for k in ra}}
    elif a['date'] < first:      # 第一季冇逐季向前預測：三邊一樣，只供校準
        raw = dict.fromkeys(arms, ra)
    for k, v in raw.items():
        order = {x: i for i, x in enumerate(a['picks'])}
        hs = [{**h, 'raw': round(v[int(h['n'])], 6)} for h in a['horses']]
        arms[k].write(json.dumps({**a, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], order.get(h['n'], 99)))]}, ensure_ascii=False) + '\n')
print(n, '場有新模型預測')
