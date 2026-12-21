"""候選 E：只扣泥地→沙田草地。輸出 base／cand jsonl 交正式比較器。"""
import json, sys
from pathlib import Path
import numpy as np
src = (Path(__file__).parent/'residual_v2.py').read_text(encoding='utf-8').split("bm = report(")[0]
ns = {'__file__': str(Path(__file__).parent/'residual_v2.py'), '__name__': 'core'}
exec(compile(src, 'residual_v2_core', 'exec'), ns)
fit, races, group, runs, card_ids, ROOT = (ns[k] for k in ('fit', 'races', 'group', 'runs', 'card_ids', 'ROOT'))
out = Path(sys.argv[3])
def ssn(d): return int(d[:4]) if d[5:] >= '09-01' else int(d[:4])-1
K = {2020: 0.0}
for s in (2021, 2022, 2023):
    P = [(r['date'], np.array([[x[0]/10, float(x[2] == 0)] for x in r['H']]), np.argsort([x[1] for x in r['H']], kind='stable')[:3]) for r in races if ssn(r['date']) < s]
    b = fit(P); K[s] = float(np.clip(-b[1]/b[0]*10*.5, 0, 5))
print('k', {s: round(v, 2) for s, v in K.items()}); n = [0, 0]
with open(out/'base.jsonl', 'w') as fb, open(out/'cand_e.jsonl', 'w') as fc:
    for line in open(ROOT/'results/base.jsonl', encoding='utf-8'):
        r = json.loads(line); card = list((ROOT/'work/data/replay_dev'/r['meeting']).glob(f"* Race {r['race']} 排位表.md"))
        fb.write(json.dumps(r, ensure_ascii=False)+'\n'); hit = 0
        if len(card) == 1:
            ids = card_ids(card[0]); cur = 'awt' if r['awt'] else 'turf'
            for h in r['horses']:
                g, _ = group([x for x in runs.get(ids.get(h['n']), []) if x[0] < r['date']], cur, '跑馬地' in r['venue'])
                if g == 0: h['raw'] -= K[ssn(r['date'])]; hit += 1
        if hit and K[ssn(r['date'])]:
            n[0] += 1; n[1] += hit; r['picks'] = [h['n'] for h in sorted(r['horses'], key=lambda h: (-h['raw'], r['picks'].index(h['n']) if h['n'] in r['picks'] else 99))][:len(r['picks'])]
        fc.write(json.dumps(r, ensure_ascii=False)+'\n')
print('受影響場／匹', n)
