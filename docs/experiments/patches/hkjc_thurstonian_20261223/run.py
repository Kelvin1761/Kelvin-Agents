#!/usr/bin/env python3
"""EXP-20261223-02：Thurstonian（每匹馬各自波幅）名次機率，對 -15 嘅 discounted Harville＋IPF。

全部機率用一維數值積分計（冇抽樣誤差）；只讀 dev 期，唔改引擎，唔讀任何賠率。
  python3 run.py prepare  --out data.json          # 由回放結果＋排位表砌細資料檔
  python3 run.py power    --data data.json         # 只用 2020/21 暖身季
  python3 run.py run      --data data.json --out results.json
"""
import argparse
import hashlib
import itertools
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.special import log_ndtr, ndtr

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / '.agents/skills/shared_racing/scripts'))
W = Path('/Volumes/Kelvin Hardisk 1/WongChoi-Archive/scratch/hkjc-surface-credit-20261222')
DUMP, CARDS = W / 'v2/base.jsonl', W / 'pack2/corpus/replay'
DUMP_SHA = '72c74c745ffd8963f0970226d22b0171c77cddaeb5399b053bf8918e740c6ec6'
START, END = '2020-09-01', '2024-07-31'
KS = (5, 10, 20, 40)
CLIP = (0.6, 1.6)
SHIFT_RIDGE = 200
GRID = 401
SEED, BOOT = 20261223, 10000
METRICS = ('連贏', '三重彩', '單T', '位置Q')


def season(d):
    return int(d[:4]) - (int(d[5:7]) < 9)


# ---------- 機率 ----------
class Field:
    """一場馬：X_i ~ N(mu_i, sigma_i²)，分數高者先到。"""

    def __init__(self, mu, sigma):
        mu, sigma = np.asarray(mu, float), np.asarray(sigma, float)
        # 梯形法喺光滑、兩端歸零嘅函數上收斂極快；步長由最細波幅決定
        lo, hi = (mu - 8 * sigma).min(), (mu + 8 * sigma).max()
        self.x = np.linspace(lo, hi, max(GRID, int((hi - lo) / sigma.min() * 8) + 1))
        z = (self.x - mu[:, None]) / sigma[:, None]
        self.f = np.exp(-z * z / 2) / (np.sqrt(2 * np.pi) * sigma[:, None])
        self.lF, self.S = log_ndtr(z), ndtr(-z)
        self.L, self.dx, self.n = self.lF.sum(0), self.x[1] - self.x[0], len(mu)

    def win(self):
        return (self.f * np.exp(self.L - self.lF)).sum(1) * self.dx

    def pair_first_two(self, i, j):
        return float(((self.f[i] * self.S[j] + self.f[j] * self.S[i]) * np.exp(self.L - self.lF[i] - self.lF[j])).sum() * self.dx)

    def ordered(self, i, j, k):
        g = self.f[j] * self.S[i]
        tail = np.r_[np.cumsum(((g[1:] + g[:-1]) / 2)[::-1])[::-1], 0.] * self.dx   # P(i > j > x)
        tail = tail + self.dx ** 2 / 12 * np.gradient(g, self.dx)   # Euler–Maclaurin 端點修正
        return float((self.f[k] * tail * np.exp(self.L - self.lF[i] - self.lF[j] - self.lF[k])).sum() * self.dx)

    def trios(self):
        t = np.array(list(itertools.combinations(range(self.n), 3)))
        a, b, c = t.T
        f, s = self.f, self.S
        g = f[a] * s[b] * s[c] + f[b] * s[a] * s[c] + f[c] * s[a] * s[b]
        return t, (g * np.exp(self.L - self.lF[a] - self.lF[b] - self.lF[c])).sum(1) * self.dx

    def rank_moments(self):
        """名次期望同方差（1 = 頭馬）；以自己分數做條件積分。"""
        s = self.S.sum(0)
        beat, var = s - self.S, (self.S * (1 - self.S)).sum(0) - self.S * (1 - self.S)
        m = (self.f * beat).sum(1) * self.dx
        return 1 + m, (self.f * (var + beat ** 2)).sum(1) * self.dx - m ** 2


def solve_mu(target, sigma, tol=1e-6, max_iter=400):
    """搵平均值，令獨贏邊際等於 target；唔收斂就拋錯。"""
    target, sigma = np.asarray(target, float), np.asarray(sigma, float)
    lt = np.log(target)
    mu = .55 * (lt - lt.mean()) - .9 * (sigma - 1)
    step = .45 * sigma
    prev = np.inf
    for _ in range(max_iter):
        field = Field(mu, sigma)
        gap = lt - np.log(np.maximum(field.win(), 1e-300))
        err = np.max(np.abs(np.exp(lt - gap) - target))
        if err < tol:
            return mu, field
        if err > prev:
            step = step * .8
        prev = err
        mu = mu + np.clip(step * gap, -.5, .5)
        mu -= mu.mean()
    raise RuntimeError('win marginal did not converge')


def thurstone_scores(target, sigma, order):
    _, fl = solve_mu(target, sigma)
    i, j, k = order
    t, p = fl.trios()
    if abs(p.sum() - 1) > 1e-6:
        raise ValueError('trio mass')
    qp = np.zeros((fl.n, fl.n))
    top3 = np.zeros(fl.n)
    for a, b in ((0, 1), (0, 2), (1, 2)):
        np.add.at(qp, (t[:, a], t[:, b]), p)
    for c in range(3):
        np.add.at(top3, t[:, c], p)
    trio = p[np.all(t == sorted(order), axis=1)][0]
    return losses(fl.pair_first_two(i, j), fl.ordered(i, j, k), trio, qp, top3, order)


def losses(q, tce, trio, qp, top3, order):
    n = len(top3)
    iu = np.triu_indices(n, 1)
    y = np.zeros(n)
    y[list(order)] = 1
    yy = np.outer(y, y)[iu]
    return [-np.log(q), -np.log(tce), -np.log(trio), bce(qp[iu], yy)], bce(top3, y)


def bce(p, y):
    p = np.clip(p, 1e-12, 1 - 1e-12)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log1p(-p)))


def incumbent_scores(x, pars, g2, g3, order):
    import model_probability as mp
    from exotic_probability import ipf, joint, project_top3
    f = mp.win_probs(x, pars['beta_win'])
    target = project_top3(mp.top3_probs(x, pars, 'hkjc'), f)
    o, base = joint(f, g2, g3)
    p = ipf(o, base, f, target)
    n = len(f)
    first2 = p[np.isin(o[:, 0], order[:2]) & np.isin(o[:, 1], order[:2])].sum()
    trio = p[np.all(np.isin(o, order), axis=1)].sum()
    qp = np.zeros((n, n))
    for a, b in ((0, 1), (0, 2), (1, 2)):
        lo, hi = np.minimum(o[:, a], o[:, b]), np.maximum(o[:, a], o[:, b])
        np.add.at(qp, (lo, hi), p)
    return losses(first2, p[np.all(o == order, axis=1)][0], trio, qp, target, order)


# ---------- 資料 ----------
def prepare(out):
    blob = DUMP.read_bytes()
    if hashlib.sha256(blob).hexdigest() != DUMP_SHA:
        raise ValueError('dump sha')
    races, total, linked = [], 0, 0
    for line in blob.splitlines():
        r = json.loads(line)
        if not START <= r['date'] <= END:
            raise ValueError('outside dev')
        folder = CARDS / r['meeting']
        card = next(p for p in folder.iterdir() if p.name.endswith(f"Race {r['race']} 排位表.md"))
        info = {}
        for block in re.split(r'\n(?=馬號[:：])', card.read_text(encoding='utf-8'))[1:]:
            get = lambda key, b=block: (m.group(1).strip() if (m := re.search(rf'^{key}[:：]\s*(.*)$', b, re.M)) else '')  # noqa: E731
            gap = get('上賽距今日數')
            info[int(get('馬號'))] = (get('HKJC馬匹ID'), int(gap) if gap.isdigit() else None)
        ids = [info.get(h['n'], ('', None)) for h in r['horses']]
        total += len(ids)
        linked += sum(bool(i[0]) for i in ids)
        named = [i[0] for i in ids if i[0]]
        if len(named) != len(set(named)):
            raise ValueError(f"duplicate horse id {r['meeting']} {r['race']}")
        races.append(dict(date=r['date'], meeting=r['meeting'], race=r['race'], field=r['field'],
                          rows=[dict(id=i, gap=g, debut=bool(h.get('debut')), raw=h.get('raw'), pos=h.get('pos'))
                                for h, (i, g) in zip(r['horses'], ids)]))
    if linked / total < .97:
        raise ValueError(f'linked {linked}/{total}')
    races.sort(key=lambda r: (r['date'], r['meeting'], r['race']))
    Path(out).write_text(json.dumps(dict(source_sha256=DUMP_SHA, linked=linked, total=total, races=races), ensure_ascii=False))
    print(f'{len(races)} races, linked {linked}/{total}')


def usable(r):
    """同 EXP-20261216-12 一樣嘅保守規則：前三唯一、全部有名次同分數。"""
    h = r['rows']
    pos = [x['pos'] for x in h]
    if len(h) != r['field'] or len(h) < 4:
        return 'field mismatch or N<4'
    if any(type(p) is not int or p < 1 for p in pos):
        return 'missing/invalid position'
    if any(pos.count(k) != 1 for k in (1, 2, 3)):
        return 'nonunique top three'
    if any(type(x['raw']) not in (int, float) or not np.isfinite(x['raw']) for x in h):
        return 'invalid raw'
    return ''


# ---------- 向前擬合 ----------
def walk(races, log=lambda *_: None):
    """逐個月用嚴格較早賽日擬合；回傳每場嘅現行機率參數、殘差平方同當時往績。"""
    import model_probability as mp
    from exotic_probability import fit_lambdas
    fits, out, hist = {}, [], defaultdict(list)
    model = [dict(date=r['date'], meeting=r['meeting'], race=r['race'],
                  rows=[dict(ability=x['raw'], pos=x['pos']) for x in r['rows']]) for r in races]
    slim = [dict(date=r['date'], n=len(r['rows']), x=raw_centred(r), order=order_of(r)) for r in races]
    for day, items in itertools.groupby(range(len(races)), key=lambda i: races[i]['date']):
        items = list(items)
        month = day[:7]
        if month not in fits:
            cut = [i for i in range(items[0]) if races[i]['date'] < day]
            if len({races[i]['date'] for i in cut}) < mp.WARMUP_DAYS:
                pars = None
            else:
                pars = mp.fit_params([model[i] for i in cut], 'hkjc')
                pars = dict(pars, lam=fit_lambdas([slim[i] for i in cut], pars['beta_win']))
                fits[month] = pars
                log(month, len(cut))
        else:
            pars = fits[month]
        pending = []
        for i in items:
            r = races[i]
            ids = [x['id'] for x in r['rows']]
            rec = dict(r=r, order=slim[i]['order'], x=slim[i]['x'], pars=pars, hist=[list(hist[h]) if h else [] for h in ids], r2=None)
            if pars:
                rec['f'] = mp.win_probs(rec['x'], pars['beta_win'])
                _, fl = solve_mu(rec['f'], np.ones(len(ids)))
                e, v = fl.rank_moments()
                pos = np.array([x['pos'] for x in r['rows']], float)
                rank = np.array([(pos < p).sum() + ((pos == p).sum() + 1) / 2 for p in pos])
                rec['r2'] = (rank - e) ** 2 / v
                pending += [(h, float(q)) for h, q in zip(ids, rec['r2']) if h]
            out.append(rec)
        for h, q in pending:      # 同日賽果唔可以餵同日
            hist[h].append(q)
    return out


def raw_centred(r):
    x = np.array([h['raw'] for h in r['rows']], float)
    return x - x.mean()


def order_of(r):
    pos = [h['pos'] for h in r['rows']]
    return [pos.index(k) for k in (1, 2, 3)]


def sigma_of(hist, k, shift=None, rows=None):
    s2 = np.array([(k + sum(h)) / (k + len(h)) for h in hist])
    log_s = .5 * np.log(s2)
    if shift:
        log_s = log_s + np.array([shift.get(group(x), 0.) for x in rows])
    s = np.clip(np.exp(log_s), *CLIP)
    return s / np.exp(np.log(s).mean())     # 尺度由獨贏邊際吸收，只留相對波幅


def group(row):
    return 'debut' if row['debut'] else 'layoff' if (row['gap'] or 0) >= 90 else ''


def fit_shift(recs, k):
    ratio = defaultdict(lambda: [0., 0., 0])
    for rec in recs:
        base = np.clip([(k + sum(h)) / (k + len(h)) for h in rec['hist']], CLIP[0] ** 2, CLIP[1] ** 2)
        for row, q, b in zip(rec['r']['rows'], rec['r2'], base):
            t = ratio[group(row)]
            t[0] += q
            t[1] += b
            t[2] += 1
    ref = .5 * np.log(ratio[''][0] / ratio[''][1]) if ratio[''][2] else 0.
    return {g: float((.5 * np.log(t[0] / t[1]) - ref) * t[2] / (t[2] + SHIFT_RIDGE)) for g, t in ratio.items() if g and t[0] > 0}


# ---------- 主程式 ----------
def clean(races):
    why = Counter(usable(r) for r in races)
    return [r for r in races if not usable(r)], {k: v for k, v in why.items() if k}


def load(path):
    d = json.loads(Path(path).read_text())
    if any(not START <= r['date'] <= END for r in d['races']):
        raise ValueError('outside dev')
    return clean(d['races'])


def evaluate(races, log=print):
    t = time.monotonic()
    recs = [r for r in walk(races, log) if r['pars']]
    arms = {f'k{k}': k for k in KS}
    for n, rec in enumerate(recs):
        o = rec['order']
        rec['s'] = {}
        try:
            rec['s']['inc'] = incumbent_scores(rec['x'], rec['pars'], *rec['pars']['lam'], o)
            rec['s']['T0'] = thurstone_scores(rec['f'], np.ones(len(rec['f'])), o)
            for a, k in arms.items():
                rec['s'][a] = thurstone_scores(rec['f'], sigma_of(rec['hist'], k), o)
        except (RuntimeError, ValueError) as exc:
            rec['fail'] = str(exc)
        if n % 250 == 0:
            log(f'{n}/{len(recs)} {time.monotonic() - t:.0f}s')
    fails = Counter(r['fail'] for r in recs if 'fail' in r)
    recs = [r for r in recs if 'fail' not in r]
    picks, final = {}, []
    for s in sorted({season(r['r']['date']) for r in recs})[1:]:
        prior = [r for r in recs if season(r['r']['date']) < s]
        cost = {a: float(np.mean([r['s'][a][0][1] for r in prior])) for a in ('T0', *arms)}   # 只用三重彩 log-loss 揀
        best = min(cost, key=cost.get)
        k = arms.get(best, 1e9)
        shift = fit_shift(prior, k)
        picks[s] = dict(k=best, cost=cost, shift=shift)
        for r in recs:
            if season(r['r']['date']) == s:
                r['s']['T1'] = r['s'][best]
                try:
                    r['s']['T2'] = thurstone_scores(r['f'], sigma_of(r['hist'], k, shift, r['r']['rows']), r['order'])
                except (RuntimeError, ValueError):
                    fails['T2'] += 1
                    continue
                final.append(r)
    return final, picks, dict(fails)


def bootstrap(final, a, b='inc'):
    days = defaultdict(lambda: np.zeros(6))
    for r in final:
        d = np.r_[np.array(r['s'][a][0]) - r['s'][b][0], r['s'][a][1] - r['s'][b][1], 1]
        days[r['r']['date']] += d
    v = np.array(list(days.values()))
    rng = np.random.default_rng(SEED)
    m = np.concatenate([(lambda s: s[:, :5] / s[:, 5:])(v[rng.integers(0, len(v), (500, len(v)))].sum(1)) for _ in range(BOOT // 500)])
    est = v[:, :5].sum(0) / v[:, 5].sum()
    p = np.minimum(1, 2 * np.minimum((m >= 0).mean(0), (m <= 0).mean(0)).clip(1 / BOOT))
    lo, hi = np.percentile(m, [2.5, 97.5], axis=0)
    return dict(races=int(v[:, 5].sum()), days=len(v), delta=est.tolist(), lo=lo.tolist(), hi=hi.tolist(), p=p.tolist())


def verdict(final, picks, fails, rejects):
    out = dict(metrics=[*METRICS, '入位校準'], picks=picks, fails=fails, rejects=rejects,
               means={a: np.mean([[*r['s'][a][0], r['s'][a][1]] for r in final], 0).tolist() for a in ('inc', 'T0', 'T1', 'T2')},
               vs_incumbent={a: bootstrap(final, a) for a in ('T0', 'T1', 'T2')}, T1_vs_T0=bootstrap(final, 'T1', 'T0'),
               seasons={s: bootstrap([r for r in final if season(r['r']['date']) == s], 'T1') for s in picks})
    m = out['vs_incumbent']['T1']
    order = np.argsort(m['p'][:4])
    holm, run = [0.] * 4, 0.
    for rank, i in enumerate(order):
        run = max(run, min(1., m['p'][i] * (4 - rank)))
        holm[i] = run
    good = [i for i in range(4) if holm[i] < .05 and m['delta'][i] < 0]
    steady = [i for i in good if sum(s['delta'][i] < 0 for s in out['seasons'].values()) * 3 >= 2 * len(out['seasons'])]
    out['holm'] = holm
    out['PASS'] = bool(steady and all(d <= 0 for d in m['delta'][:4]) and m['hi'][4] <= .0005)
    return out


def power(races, log=print):
    """只用暖身季：估真波幅差異，再計「知道真波幅」嘅理想增益（上限），唔會睇候選實際表現。"""
    first = min(season(r['date']) for r in races)
    recs = [r for r in walk([r for r in races if season(r['date']) == first], log) if r['pars']]
    by = defaultdict(list)
    for r in recs:
        for row, q in zip(r['r']['rows'], r['r2']):
            by[row['id']].append(q)
    g = [np.array(v) for h, v in by.items() if h and len(v) >= 3]
    grand = np.mean(np.concatenate(g))
    within = np.mean([v.var(ddof=1) for v in g])
    n0 = 1 / np.mean([1 / len(v) for v in g])
    between = max(0., np.var([v.mean() for v in g], ddof=1) - within / n0)
    cv2 = between / grand ** 2
    rng = np.random.default_rng(SEED)
    boot = []
    for _ in range(500):
        s = [g[i] for i in rng.integers(0, len(g), len(g))]
        boot.append(max(0., np.var([v.mean() for v in s], ddof=1) - np.mean([v.var(ddof=1) for v in s]) / n0))
    n_eval = sum(season(r['date']) > first for r in races)
    res = dict(horses=len(g), mean_r2=float(grand), between=float(between), between_ci=np.percentile(boot, [2.5, 97.5]).tolist(),
               within=float(within), eval_races=n_eval)
    for label, var in (('point', between), ('upper95', res['between_ci'][1])):
        sd = np.sqrt(np.log1p(var / grand ** 2)) / 2     # log sigma 嘅真實馬匹間 SD
        kl = []
        for r in recs[::3]:
            sig = np.exp(np.clip(sd * rng.standard_normal(len(r['f'])), *np.log(CLIP)))
            sig /= np.exp(np.log(sig).mean())
            _, true = solve_mu(r['f'], sig)
            _, flat = solve_mu(r['f'], np.ones(len(sig)))
            p, q = true.trios()[1], flat.trios()[1]
            kl.append(float((p * np.log(p / q)).sum()))      # 每場精確期望增益，冇抽樣雜訊
        gain = float(np.mean(kl))
        out = dict(log_sigma_sd=float(sd), oracle_trio_gain=gain)
        for n in (5, 10, 20):
            rel = var / (var + within / n) if var else 0.
            out[f'runs{n}'] = dict(reliability=float(rel), gain=gain * rel, power=float(ndtr(np.sqrt(n_eval * gain * rel / 2) - 1.96)))
        out['oracle_power'] = float(ndtr(np.sqrt(n_eval * gain / 2) - 1.96))
        res[label] = out
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('mode', choices=('prepare', 'power', 'run'))
    ap.add_argument('--data', default='data.json')
    ap.add_argument('--out')
    a = ap.parse_args()
    if a.mode == 'prepare':
        return prepare(a.out)
    races, rejects = load(a.data)
    say = lambda *x: print(*x, flush=True)  # noqa: E731
    res = power(races, say) if a.mode == 'power' else verdict(*evaluate(races, say), rejects)
    text = json.dumps(res, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(text + '\n')
    print(text)


if __name__ == '__main__':
    main()
