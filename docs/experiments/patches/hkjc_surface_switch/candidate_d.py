"""候選 D：轉跑道扣分，逐季 walk-forward（dev-only）。沿用 residual.py 載入同擬合。"""
import sys, io, contextlib
from pathlib import Path
import numpy as np
src = (Path(__file__).parent/'residual.py').read_text(encoding='utf-8').split("bm = report(")[0]
ns = {'__file__': str(Path(__file__).parent/'residual.py'), '__name__': 'residual_core'}
exec(compile(src, 'residual_core', 'exec'), ns)
fit, races = ns['fit'], ns['races']
ARMS = {'D1': (0, 1, 2), 'D2': (0, 1)}
def ssn(d): return int(d[:4]) if d[5:] >= '09-01' else int(d[:4])-1
def design(r, grp):
    return np.array([[x[0]/10, float(x[2] in grp)] for x in r['H']])
def estimate(train, grp):
    P = [(r['date'], design(r, grp), np.argsort([x[1] or 99 for x in r['H']], kind='stable')[:3]) for r in train]; b = fit(P)
    return float(np.clip(-b[1]/b[0]*10*.5, 0, 5)), b[0]
def metrics(r, raw, slope):
    pos = np.array([x[1] or 99 for x in r['H']]); z = raw/10*slope; o = np.argsort(pos, kind='stable')[:3]; m = np.ones(len(z), bool); pl = []
    for j in o: s = z[m]; pl.append(np.log(np.exp(s-s.max()).sum())+s.max()-z[j]); m[j] = False
    rk = np.argsort(-raw, kind='stable'); top3 = set(np.where(pos <= 3)[0]); a = pos <= 3
    auc = (raw[a][:, None] > raw[~a]).mean()+.5*(raw[a][:, None] == raw[~a]).mean() if (~a).any() else np.nan
    return dict(win=pl[0], pl3=sum(pl), gold=float(top3 <= set(rk[:4])), good=float(set(rk[:2]) <= top3), champ=float(pos[rk[0]] == 1), auc=auc)
rng = np.random.default_rng(20261222)
for arm, grp in ARMS.items():
    out = []
    for s in (2021, 2022, 2023):
        tr = [r for r in races if ssn(r['date']) < s]; te = [r for r in races if ssn(r['date']) == s]; k, sl = estimate(tr, grp); n = 0; loc = []
        for r in te:
            raw = np.array([x[0] for x in r['H']]); g = np.array([x[2] in grp for x in r['H']]); n += g.any(); A, C = metrics(r, raw, sl), metrics(r, raw-k*g, sl)
            loc.append((r['date'], bool(g.any()), A, C))
        out += loc; print(arm, s, f'k={k:.2f} 場 {len(te)} 受影響 {n}', ' '.join(f"{m} {np.nanmean([c[m]-a[m] for _,_,a,c in loc]):+.4f}" for m in loc[0][2]))
    ds = np.array([d for d, *_ in out]); u, ix = np.unique(ds, return_inverse=True); cnt = np.bincount(ix); bi = rng.integers(0, len(u), (4000, len(u)))
    print(arm, '合併（負 nll 差 = 好）受影響場', sum(f for _, f, *_ in out), '/', len(out))
    for m in out[0][2]:
        d = np.nan_to_num(np.array([c[m]-a[m] for _, _, a, c in out])); sm = np.bincount(ix, d); bs = sm[bi].sum(1)/cnt[bi].sum(1); af = np.array([f for _, f, *_ in out])
        print(f'   {m:6s} {d.mean():+.5f} [{np.percentile(bs,2.5):+.5f},{np.percentile(bs,97.5):+.5f}]  只計受影響場 {d[af].mean():+.4f}')
