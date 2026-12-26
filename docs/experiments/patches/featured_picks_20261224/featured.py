# ruff: noqa: F821  # hk 部分嘅名由 exec 前一個研究檔提供
"""EXP-20261224-60：featured.py hk_pred.csv base.jsonl dividends.json au_pred.csv au_features.csv.gz au_labels.csv.gz"""
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ARGS = sys.argv[:]
ROOT = Path(__file__).parents[1]
rng = np.random.default_rng(20261224)


def boot(v, d):
    """按賽日重抽嘅平均同 95%。"""
    g = pd.DataFrame({'v': np.asarray(v, float), 'd': np.asarray(d)}).groupby('d').v.agg(['sum', 'count']).to_numpy()
    b = g[rng.integers(0, len(g), (10000, len(g)))].sum(1)
    return g[:, 0].sum() / g[:, 1].sum(), np.percentile(b[:, 0] / b[:, 1], [2.5, 97.5])


def pct(m, ci):
    return f'{m:+.1%} [{ci[0]:+.1%},{ci[1]:+.1%}]'


def tiers(R, days, name):
    R = R.copy()
    A = R
    B = A[A.gap >= 3]
    C = B[B.same]
    D = C[C.ratio >= 1.5]
    E = D.sort_values('q', ascending=False, kind='stable').groupby('date').head(3)
    print(f'\n== {name}：{len(R)} 場 {len(days)} 日')
    for k, T in zip('ABCDE', (A, B, C, D, E)):
        per = T.groupby('date').size().reindex(days, fill_value=0)
        roi = T[T.roi.notna()]
        print(k, f'n={len(T)} 每日 {per.mean():.1f} 冇馬日 {(per == 0).mean():.0%}',
              '贏', pct(*boot(T.win, T.date)), '入位', pct(*boot(T.place, T.date)),
              f'估贏 {T.q.mean():.1%}', f'平注回報(n={len(roi)})', pct(*boot(roi.roi, roi.date)))
    days = np.array(days)
    I = rng.integers(0, len(days), (10000, len(days)))
    for k, T, U in (('D', D, B), ('E', E, B), ('D', D, A)):
        a = T.groupby('date').win.agg(['sum', 'count']).reindex(days, fill_value=0).to_numpy()
        b = U.groupby('date').win.agg(['sum', 'count']).reindex(days, fill_value=0).to_numpy()
        x, y = a[I].sum(1), b[I].sum(1)
        diff = x[:, 0] / x[:, 1] - y[:, 0] / y[:, 1]
        m = a[:, 0].sum() / a[:, 1].sum() - b[:, 0].sum() / b[:, 1].sum()
        print(f'  {k} 減 {"A" if U is A else "B"} 贏率', pct(m, np.percentile(diff, [2.5, 97.5])))


# ── 香港 ──
src = (ROOT / 'hkjc_tabicl_20261222/kelvin_tickets.py').read_text().split('tri, legs = [], []')[0]
sys.argv = ARGS[:4]
exec(src.replace('Path(__file__).parent', "(ROOT / 'hkjc_tabicl_20261222')"))


def qp(q):
    """每對一齊入頭三嘅機率（Harville）。"""
    n, out = len(q), np.zeros((len(q), len(q)))
    for a, b, c in itertools.permutations(range(n), 3):
        v = q[a] * q[b] / (1 - q[a]) * q[c] / (1 - q[a] - q[b])
        for x, y in ((a, b), (a, c), (b, c)):
            out[min(x, y), max(x, y)] += v
    return out


rows, legs = [], []
for s in sorted(p.season.unique()):
    o, t = p[(p.season == s) & (p.part == 'oof')], p[(p.season == s) & (p.part == 'test')]
    w = np.atleast_1d(fit(o, ['z', 'lt']))
    for _, d in t.groupby('race'):
        d = d.sort_values('n')
        day, race = d.date.iloc[0], ix[key(d.date.iloc[0], zip(d.n, d.raw))]
        ids, pos = [int(x) for x in d.n], dict(zip((int(x) for x in d.n), d.pos))
        u = d[['z', 'lt']].to_numpy() @ w
        q = np.exp(u - u.max())
        q /= q.sum()
        dv = div.get(f'{day}_{race}') or {}
        win = pays(dv.get('WIN'))
        if not win or {k[0] for k in win} != {n for n, x in pos.items() if x == 1}:
            win = None
        pla = pays(dv.get('PLA'))
        paid = 3 if len(ids) >= 7 else 2
        if not pla or {k[0] for k in pla} != {n for n, x in pos.items() if x <= paid}:
            pla = None
        raw = d.raw.to_numpy()
        i, j = np.argsort(-raw, kind='stable')[:2]
        q2 = np.max(np.delete(q, i))
        rows.append(dict(date=day, win=pos[ids[i]] == 1, place=pos[ids[i]] <= 3, gap=round(raw[i] - raw[j], 1),
                         same=int(np.argmax(d['lt'].to_numpy())) == i, ratio=q[i] / q2, q=q[i],
                         roi=win.get((ids[i],), 0) - 1 if win else np.nan))
        m = qp(q)
        a, b = np.unravel_index(np.argmax(m), m.shape)
        top = int(np.argmax(q))
        fin = sorted(n for n, x in pos.items() if x <= 3)
        qpl = pays(dv.get('QPL'))
        if qpl:
            qpl = {tuple(sorted(k)): v for k, v in qpl.items()}
        if len(fin) != 3 or not qpl or set(qpl) != set(itertools.combinations(fin, 2)):
            qpl = None
        legs.append(dict(date=day, race=race, pq=m[a, b], pair=tuple(sorted((ids[a], ids[b]))), qpl=qpl,
                         p=place(q, top, paid), n=ids[top], wd=win, pd=pla,
                         hit=int(pos[ids[a]] <= 3 and pos[ids[b]] <= 3)))
R = pd.DataFrame(rows)
tiers(R, sorted(R.date.unique()), '香港')
L = pd.DataFrame(legs)
print('\n位置Q首組 估', f'{L.pq.mean():.1%} 實際 {L.hit.mean():.1%}')
out, miss = [], 0
for day, d in L.groupby('date'):
    x = d.sort_values(['pq', 'race'], ascending=[False, True]).head(3)
    e = d.sort_values(['p', 'race'], ascending=[False, True]).head(3)
    if len(x) < 3 or any(v is None for v in [*x.qpl, *e.wd, *e.pd]):
        miss += 1
        continue
    r = [v.get(k, 0) for v, k in zip(x.qpl, x.pair)]
    ew = [(a.get((n,), 0), b.get((n,), 0)) for a, b, n in zip(e.wd, e.pd, e.n)]
    ln = [np.prod(c) for k in (2, 3) for g in itertools.combinations(ew, k) for c in itertools.product(*g)]
    dbl = sum(a * b for a, b in itertools.combinations(r, 2))
    out.append(dict(date=day, treble=np.prod(r) - 1, mixed=(dbl + np.prod(r)) / 4 - 1, single=sum(r) / 3 - 1,
                    ew=sum(ln) / 20 - 1, p3=np.prod(x.pq), hits=sum(v > 0 for v in r)))
O = pd.DataFrame(out)
print('過關賽日', len(O), '剔走', miss, '三關全中 估', f'{O.p3.mean():.1%} 實際 {(O.hits == 3).mean():.1%}', '中場數', O.hits.value_counts().sort_index().to_dict())
for k, z in (('treble', 'QP 3關1注'), ('mixed', 'QP 2關×3＋3關'), ('single', 'QP 三組分開買'), ('ew', '現行 EW 20注')):
    v = O[k]
    print(z, f'有收回 {(v > -1).mean():.1%} 有賺 {(v > 0).mean():.1%}', '回報', pct(*boot(v, O.date)), f'扣最大一次 {v.sort_values()[:-1].mean():+.1%}')
print('QP 混合 減 EW', pct(*boot(O.mixed - O.ew, O.date)))

# ── 澳洲 ──
f = pd.read_csv(ARGS[5], usecols=['race_id', 'horse_no', 'ability'])
a = pd.read_csv(ARGS[4]).merge(f, on=['race_id', 'horse_no'], validate='1:1').merge(pd.read_csv(ARGS[6]), on=['race_id', 'horse_no'], how='left', validate='1:1')
assert a.date.max() < '2026-11-24'
a['z'], a['lt'] = a.ability / 10, np.log(a.p_win.clip(1e-6))
rows = []
for k in sorted(a.fold.unique())[1:]:
    h = a[a.fold < k].copy()
    h['race'], h['pos'] = h.race_id, h.finish_pos
    h = h[h.groupby('race').pos.transform(lambda x: (x == 1).sum()) == 1]
    from scipy.optimize import minimize
    X, code = h[['z', 'lt']].to_numpy(), pd.factorize(h.race)[0]
    y = (h.pos == 1).to_numpy()

    def nll(w):
        s = X @ w
        mx = np.full(code.max() + 1, -np.inf)
        np.maximum.at(mx, code, s)
        den = np.bincount(code, np.exp(s - mx[code]))
        return -(s[y] - mx[code[y]] - np.log(den[code[y]])).mean()
    w = minimize(nll, [.5, .5], method='L-BFGS-B', bounds=[(0, 20)] * 2).x
    print('澳洲折', k, np.round(w, 3))
    for _, d in a[a.fold == k].groupby('race_id'):
        d = d.sort_values('horse_no')
        if len(d) < 2 or (d.finish_pos == 1).sum() != 1:
            continue
        u = d[['z', 'lt']].to_numpy() @ w
        q = np.exp(u - u.max())
        q /= q.sum()
        ab = d.ability.to_numpy()
        i, j = np.argsort(-ab, kind='stable')[:2]
        r = d.iloc[i]
        if pd.isna(r.finish_pos):
            continue
        rows.append(dict(date=r.date, win=r.finish_pos == 1, place=r.finish_pos <= 3, gap=round(ab[i] - ab[j], 1),
                         same=int(np.argmax(d['lt'].to_numpy())) == i, ratio=q[i] / np.max(np.delete(q, i)), q=q[i],
                         roi=(r.sp if r.finish_pos == 1 else 0) - 1 if r.sp > 1 else np.nan))
R = pd.DataFrame(rows)
tiers(R, sorted(R.date.unique()), '澳洲')
