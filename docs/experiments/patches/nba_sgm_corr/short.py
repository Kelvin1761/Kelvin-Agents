"""EXP-20261222-17 A：單腳按賠率分段 ROI。只讀 2026-11-01..12-07。"""
import collections, glob, json, os
import numpy as np
L = os.path.expanduser('~/WongChoiData/NBA_Market_Eval/ledger/'); E = [1.01, 1.04, 1.07, 1.10, 1.15, 1.20, 1.30, 1.50, 1.80, 2.3, 3.5]; R = collections.defaultdict(list); days = []
for f in sorted(glob.glob(L+'2026-1[12]-*.jsonl')):
    day = os.path.basename(f)[:10]
    if day > '2026-12-07': break
    mo, act = {}, {}
    for line in open(f):
        if '"row_type": "model_obs"' in line and '"snapshot_role": "production"' in line:
            r = json.loads(line)
            if r.get('post_tip') or r.get('late_write') or not r.get('price_at_model'): continue
            k = (r['game_tag'], r['player'], r['market'], float(r['line']))
            if k not in mo or r['recorded_at'] < mo[k]['recorded_at']: mo[k] = r
        elif '"row_type": "settlement"' in line:
            r = json.loads(line)
            if r.get('actual') is not None and r.get('outcome') in ('hit', 'miss'): act[(r['game_tag'], r['player'], r['market'])] = float(r['actual'])
    seen = set(); n = len(days); days.append(day)
    for k, r in sorted(mo.items()):
        o = r['price_at_model']; b = next((i for i in range(len(E)-1) if E[i] <= o < E[i+1]), None)
        if b is None or k[:3] not in act or (k[:3], b) in seen: continue
        seen.add((k[:3], b)); h = act[k[:3]] >= k[3]; R[b].append((n, h, o))
rng = np.random.default_rng(20261222); ix = rng.integers(0, len(days), (2000, len(days)))
print('段 | 腳 | 命中 | 平均賠率 | ROI [95% CI] | 前半 | 後半')
for b in sorted(R):
    a = np.array(R[b], float); v = a[:, 1]*a[:, 2]-1; d = a[:, 0].astype(int); s = np.bincount(d, v, len(days)); c = np.bincount(d, minlength=len(days)); q = s[ix].sum(1)/c[ix].sum(1); h = d < 17
    print(f"{E[b]:.2f}–{E[b+1]:.2f} | {len(a)} | {a[:,1].mean():.3f} | {a[:,2].mean():.3f} | {v.mean():+.3f} [{np.percentile(q,2.5):+.3f},{np.percentile(q,97.5):+.3f}] | {v[h].mean():+.3f} | {v[~h].mean():+.3f}")
