"""候選 F：另一種跑道嘅近績加分打折（Kelvin 12-22）。"""
import json, sys
from pathlib import Path
import numpy as np
here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parents[3]/'.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine import dimensions
W = dimensions.weights()['stability']; print('權重', W)
src = (here/'residual_v2.py').read_text(encoding='utf-8').split("G = [")[0]
ns = {'__file__': str(here/'residual_v2.py'), '__name__': 'core'}; exec(compile(src, 'core', 'exec'), ns)
runs, ROOT = ns['runs'], ns['ROOT']; from coverage import card_ids
out = Path(sys.argv[3]); fs = {l: open(out/f'cand_f{l}.jsonl', 'w') for l in (50, 100)}; n = {50: [0, 0], 100: [0, 0]}; cut = []
for line in open(ROOT/'results/base.jsonl', encoding='utf-8'):
    r = json.loads(line); card = list((ROOT/'work/data/replay_dev'/r['meeting']).glob(f"* Race {r['race']} 排位表.md")); ids = card_ids(card[0]) if len(card) == 1 else {}; cur = 'awt' if r['awt'] else 'turf'; dec = {}
    for h in r['horses']:
        rec = [x for x in runs.get(ids.get(h['n']), []) if x[0] < r['date'] and x[1]][-6:]
        if rec and not h['debut']: dec[h['n']] = W*sum(x[1] != cur for x in rec)/len(rec)*max(0, h['m']['stability']-60)
    for l, f in fs.items():
        q = json.loads(line); hit = 0
        for h in q['horses']:
            v = dec.get(h['n'], 0)*l/100; h['raw'] -= v; hit += v > 0
            if v and l == 50: cut.append(v)
        if hit: n[l][0] += 1; n[l][1] += hit; q['picks'] = [h['n'] for h in sorted(q['horses'], key=lambda h: (-h['raw'], r['picks'].index(h['n']) if h['n'] in r['picks'] else 99))][:len(r['picks'])]
        f.write(json.dumps(q, ensure_ascii=False)+'\n')
[f.close() for f in fs.values()]; print('受影響場／匹', n, 'F50 減分 中位', np.median(cut).round(2), '95 分位', np.percentile(cut, 95).round(2))
