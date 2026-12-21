import json, sys, datetime as dt, gzip
from pathlib import Path
import numpy as np, scipy.sparse as sp
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import Ridge, LogisticRegression
from surface_util import card_ids, START, END
root = Path(sys.argv[1]); inc = json.load(open(sys.argv[2])); txt = {}
for k, v in inc.items():
    for b, t in v.items(): txt[(k.split('|')[0], b)] = t
last_txt = max(k[0] for k in txt); hist = {}
for l in gzip.open(root/'work/data/horses_dev.jsonl.gz', 'rt'):
    h = json.loads(l); d = []
    for r in h.get('runs') or []:
        try: d.append(dt.datetime.strptime(r['date'], '%d/%m/%Y').date().isoformat())
        except Exception: pass
    hist[h['horse_id']] = sorted(d)
rows = []
for l in open(root/'results/base.jsonl'):
    r = json.loads(l); assert START <= r['date'] <= END
    c = list((root/'work/data/replay_dev'/r['meeting']).glob(f"* Race {r['race']} 排位表.md"))
    if len(c) != 1: continue
    ids = card_ids(c[0]); raws = np.array([h['raw'] for h in r['horses']])
    for h in r['horses']:
        i = ids.get(h['n']) or ''; p = [d for d in hist.get(i, []) if d < r['date']]
        if not p or p[-1] > last_txt: continue
        rows.append((r['date'], h['raw']-raws.mean(), len(raws), int(bool(h['pos']) and h['pos'] <= 3), txt.get((p[-1], i.split('_')[-1]), '')))
D = np.array([r[0] for r in rows]); base = np.array([[r[1]/10, np.log(3/r[2])] for r in rows]); y = np.array([r[3] for r in rows]); X = [r[4] for r in rows]; has = np.array([float(bool(x)) for x in X])
print('匹次', len(rows), '上仗有文字', int(has.sum()), '文字最後日', last_txt)
def lr(a, b, c): m = LogisticRegression(C=100).fit(a, b); return m, m.predict_proba(c)[:, 1]
def text(tr, te):
    v = TfidfVectorizer(analyzer='char', ngram_range=(2, 4), min_df=20, sublinear_tf=True, max_features=60000); A = v.fit_transform([X[i] for i in tr]); _, p = lr(base[tr], y[tr], base[tr])
    m = Ridge(alpha=30).fit(A, y[tr]-p); return m.predict(v.transform([X[i] for i in te])), v, m
ll = lambda p, t: -(t*np.log(p)+(1-t)*np.log(1-p)); res = []; rng = np.random.default_rng(20261222)
for lo, hi in (('2021-09', '2022-08'), ('2022-09', '2023-08'), ('2023-09', '2024-08')):
    tr = np.where(D < lo)[0]; te = np.where((D >= lo) & (D < hi+'-32'))[0]
    if not len(te): continue
    days = np.unique(D[tr]); cut = days[int(len(days)*.6)]; a, b = tr[D[tr] < cut], tr[D[tr] >= cut]
    sb, _, _ = text(a, b); st, v, m = text(tr, te); f = lambda ix, s: np.c_[base[ix], has[ix], s*10]
    _, p0 = lr(np.c_[base[b], has[b]], y[b], np.c_[base[te], has[te]]); mm, p1 = lr(f(b, sb), y[b], f(te, st)); d = ll(p0, y[te])-ll(p1, y[te]); res += list(zip(D[te], d))
    q = np.quantile(st, [.1, .9]); rr = y[te]-p0; print(lo, len(te), f'文字係數 {mm.coef_[0][-1]:+.2f} log-loss 改善 {d.mean():+.5f} 最低一成殘差 {rr[st<=q[0]].mean():+.3f} 最高一成 {rr[st>=q[1]].mean():+.3f}')
g = np.array(v.get_feature_names_out()); o = np.argsort(m.coef_); print('負', list(g[o[:15]])); print('正', list(g[o[-15:]]))
u, ix = np.unique([r[0] for r in res], return_inverse=True); d = np.array([r[1] for r in res]); s, c = np.bincount(ix, d), np.bincount(ix); bi = rng.integers(0, len(u), (4000, len(u))); bs = s[bi].sum(1)/c[bi].sum(1)
print(f'合併 {d.mean():+.5f} [{np.percentile(bs,2.5):+.5f},{np.percentile(bs,97.5):+.5f}] 匹次 {len(d)}')
