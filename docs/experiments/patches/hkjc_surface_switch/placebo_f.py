"""F50／F100：逐季、p 值；安慰劑 = 打折比例隨機派俾其他維度分 >60 嘅馬。"""
import sys, collections
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[4]/'.agents/skills/hkjc_racing/hkjc_reflector/scripts')); import hkjc_replay_compare_v5 as v
O = Path(sys.argv[1]); B, C = v.load(O/'base.jsonl'), v.load(O/'cand_f100.jsonl'); W = .2451
ok = lambda x: sum(1 for h in x['horses'] if h['pos'] and h['pos'] <= 3) >= 3
K = [k for k in sorted(B) if '2020-09-01' <= B[k]['date'] <= '2024-07-31' and ok(B[k])]; S = np.array([v.season(B[k]['date']) for k in K]); N = []; X = []; Y = []; st = []; sh = []; ix = []
for i, k in enumerate(K):
    for a, b in zip(B[k]['horses'], C[k]['horses']):
        if not a['pos']: continue
        g = max(0, a['m']['stability']-60)*W*(not a['debut']); X.append(a['raw']); Y.append(a['pos'] <= 3); st.append(g); sh.append((a['raw']-b['raw'])/g if g > 1e-9 else 0); ix.append(i)
X, Y, st, sh, ix = np.array(X), np.array(Y, int), np.array(st), np.clip(np.array(sh), 0, 1), np.array(ix); n = np.bincount(ix); T = S[ix]; fl = np.array([v.field_logit(c) for c in n])[ix]
from sklearn.linear_model import LogisticRegression
def loss(raw):
    Z = np.c_[raw-(np.bincount(ix, raw)/n)[ix], fl]; out = np.full(len(raw), np.nan)
    for s in (2021, 2022, 2023):
        m = LogisticRegression(C=1e6, max_iter=5000).fit(Z[T < s], Y[T < s]); q = np.clip(m.predict_proba(Z[T == s])[:, 1], 1e-6, 1-1e-6); y = Y[T == s]; out[T == s] = -(y*np.log(q)+(1-y)*np.log(1-q))
    return out
b0 = loss(X); te = T >= 2021; days = np.array([B[k]['date'] for k in K])[ix][te]; u, di = np.unique(days, return_inverse=True); rng = np.random.default_rng(3); bi = rng.integers(0, len(u), (20000, len(u)))
for l in (.5, 1.):
    d = loss(X-l*sh*st)-b0; a, c = np.bincount(di, d[te]), np.bincount(di); q = a[bi].sum(1)/c[bi].sum(1); print(f'F{int(l*100)} 真 {d[te].mean():+.6f} 雙邊 p={max(2*(q >= 0).mean(), 1e-4):.4f} 逐季', {s: round(float(d[T == s].mean()), 6) for s in (2021, 2022, 2023)})
    pos = np.where(st > 0)[0]; pl = []
    for _ in range(60):
        z = sh.copy(); z[pos] = rng.permutation(sh[pos]); pl.append((loss(X-l*z*st)-b0)[te].mean())
    print(f'   安慰劑 60 次 平均 {np.mean(pl):+.6f} 最好 {min(pl):+.6f}；好過全部 {d[te].mean() < min(pl)}')
    print(f'   齋減近績（人人打同一平均折扣） {(loss(X-l*sh[pos].mean()*st)-b0)[te].mean():+.6f}')
for nm, m in (('草場', False), ('泥地', True)):
    mk = np.array([B[k]['awt'] for k in K])[ix] == m; print(nm, 'F50', round(float((loss(X-.5*sh*st)-b0)[te & mk].mean()), 6), 'F100', round(float((loss(X-sh*st)-b0)[te & mk].mean()), 6))
