#!/usr/bin/env python3
"""EXP-20261223-05 T1（字典）／T2（短句 ridge）：前向季度擬合，精確「入頭三」條件 logit，offset = β·raw。

歧義處理（跑結果之前寫低）：
- 試閘取賽前最少 3 日（搵唔到官方發布時間，用登記咗嘅保守備案）；同日兩課 = 唔計。
- T2 短句「≥50 次」只數目標季開始之前嘅試閘頁；ridge 網格 RIDGE，用最後一個訓練季做內部驗證（得一季就前後半季）。
- 洗牌：同場有評語嘅馬之間調轉特徵，再由頭擬合。第三名平頭（唔係啱啱三匹入頭三）嘅場唔入擬合。
"""
import collections
import json
import re

import numpy as np

from run import W, choose_trial, racecard, season
import datetime as dt

RIDGE = (10., 30., 100., 300., 1000., 3000.)
T1 = ('easy_good', 'hard_bad', 'slow', 'good', 'bad')


def t1(t):
    return [float(v) for v in (t['easy'] and not t['hard'] and (t['good'] or t['order'] <= 3), t['hard'] and t['bad'],
                               t['slow'], t['good'] and not t['bad'], t['bad'] and not t['good'])]


def phrases(t):
    return {p.strip() for p in re.split('[，,。；;]', t['comment']) if p.strip()}


def load():
    trials = collections.defaultdict(list)
    allt = [json.loads(l) for l in (W / 'trialtxt/trials.jsonl').open(encoding='utf-8')]
    for t in allt:
        trials[t['code']].append(t)
    rows = []
    for line in (W / 'v4/base.jsonl').open(encoding='utf-8'):
        r = json.loads(line)
        if 'horses' not in r:
            continue
        card, = (W / 'pack3/corpus/replay' / r['meeting']).glob(f'* Race {r["race"]} 排位表.md')
        ids = racecard(card)
        r['trial'] = []
        for h in r['horses']:
            _, code, days = ids[int(h['n'])]
            last = None
            if not h['debut']:
                gap = int(days) if days and days.isdigit() and int(days) > 0 else 0
                last = (dt.date.fromisoformat(r['date']) - dt.timedelta(days=gap)).isoformat()
            t = choose_trial(trials[code], r['date'], last)
            r['trial'].append(dict(t) if t and t['comment'].strip() else None)
        rows.append(r)
    return rows, allt


def race_terms(eta):
    """啱啱三匹入頭三嘅精確條件機率：→ (log e3, p_i, Cov)。"""
    m = eta.max(); w = np.exp(eta - m)
    e1 = w.sum(); a1 = e1 - w
    e2 = (w * a1).sum() / 2; a2 = e2 - w * a1
    e3 = (w * a2).sum() / 3
    p = w * a2 / e3
    pij = np.outer(w, w) * (e1 - w[:, None] - w[None, :]) / e3
    np.fill_diagonal(pij, p)
    return np.log(e3) + 3 * m, p, pij - np.outer(p, p)


def fit(data, lam=0.0):
    """data = [(offset, X, y)] → w。"""
    k = data[0][1].shape[1]; w = np.zeros(k)
    for _ in range(40):
        g, H = -lam * w, lam * np.eye(k) + 1e-9 * np.eye(k)
        for off, X, y in data:
            _, p, C = race_terms(off + X @ w)
            g = g + X.T @ (y - p); H = H + X.T @ C @ X
        step = np.linalg.solve(H, g); w += step
        if abs(step).max() < 1e-8:
            break
    return w


def loglik(data, w):
    return sum(float((off + X @ w)[y == 1].sum() - race_terms(off + X @ w)[0]) for off, X, y in data)


def usable(r):
    return sum(1 for h in r['horses'] if h['pos'] and h['pos'] <= 3) == 3 and sum(1 for h in r['horses'] if h['pos']) >= 5


def pack(rows, xs, idx, beta=None):
    out = []
    for i in idx:
        hs = rows[i]['horses']; ran = np.array([bool(h['pos']) for h in hs])
        raw = np.array([h['raw'] for h in hs])[ran]; raw = raw - raw.mean()
        y = np.array([int(h['pos'] <= 3) for h in hs if h['pos']])
        out.append((np.zeros(len(raw)), raw[:, None], y) if beta is None else (beta * raw, xs[i][ran], y))
    return out


def build(rows, allt, kind, shuffle=None):
    out = [{k: v for k, v in r.items() if k != 'trial'} for r in rows]
    trial = [list(r['trial']) for r in rows]
    if shuffle is not None:
        rng = np.random.default_rng(shuffle)
        for t in trial:
            k = [j for j, v in enumerate(t) if v]
            for j, q in zip(k, rng.permutation(k)):
                t[j] = None if q is None else (t[j], q)
        trial = [[rows[i]['trial'][v[1]] if v else None for v in t] for i, t in enumerate(trial)]
    for ts in (2021, 2022, 2023):
        prev = [i for i, r in enumerate(rows) if season(r['date']) < ts and usable(r)]
        if kind == 't1':
            names = list(T1); xs = [np.array([t1(t) if t else [0.] * 5 for t in q]) for q in trial]
        else:
            c = collections.Counter(p for t in allt if season(t['day']) < ts for p in phrases(t))
            names = sorted(p for p, n in c.items() if n >= 50); ix = {p: j for j, p in enumerate(names)}
            xs = []
            for q in trial:
                X = np.zeros((len(q), len(names)))
                for a, t in enumerate(q):
                    for p in (phrases(t) if t else ()):
                        if p in ix:
                            X[a, ix[p]] = 1
                xs.append(X)
        beta = float(fit(pack(rows, xs, prev))[0])
        lam = 0.0
        if kind == 't2':
            last = max(season(rows[i]['date']) for i in prev)
            a = [i for i in prev if season(rows[i]['date']) < last]; b = [i for i in prev if season(rows[i]['date']) == last]
            if not a:
                a, b = prev[:len(prev) // 2], prev[len(prev) // 2:]
            A, B = pack(rows, xs, a, beta), pack(rows, xs, b, beta)
            score = {l: loglik(B, fit(A, l)) - loglik(B, np.zeros(len(names))) for l in RIDGE}
            lam = max(score, key=score.get)
            print('  內部驗證 Δll', {l: round(v, 2) for l, v in score.items()})
        w = fit(pack(rows, xs, prev, beta), lam)
        top = sorted(zip(names, (w / beta).round(2)), key=lambda z: -abs(z[1]))[:10]
        print(f'{kind} 目標季 {ts}{"（洗牌）" if shuffle is not None else ""}：β={beta:.4f} λ={lam} 特徵 {len(names)}；折返原始分最大 {top}', flush=True)
        for i, r in enumerate(rows):
            if season(r['date']) == ts:
                hs = [{**h, 'raw': round(h['raw'] + float(x @ w / beta), 6)} for h, x in zip(r['horses'], xs[i])]
                order = {n: j for j, n in enumerate(r['picks'])}
                out[i].update(horses=hs, picks=[h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], order.get(h['n'], 99)))])
    return out


def main():
    rows, allt = load()
    assert max(t['day'] for t in allt) <= '2024-07-31'
    print(len(rows), '場；有評語', sum(bool(t) for r in rows for t in r['trial']), flush=True)
    for name, kind, sh in (('t1', 't1', None), ('t2', 't2', None), ('t1_shuffle', 't1', 7), ('t2_shuffle', 't2', 7)):
        with (W / f'trialtxt/{name}.jsonl').open('w', encoding='utf-8') as f:
            for r in build(rows, allt, kind, sh):
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
    # 描述：全 dev 樣本內係數，初出／非初出分開（唔做判決）
    ok = [i for i, r in enumerate(rows) if usable(r)]
    beta = float(fit(pack(rows, None, ok))[0])
    X = [np.array([[*(np.array(t1(t)) * h['debut']), *(np.array(t1(t)) * (not h['debut']))] if t else [0.] * 10
                   for h, t in zip(r['horses'], r['trial'])]) for r in rows]
    D = pack(rows, X, ok, beta); w = fit(D)
    H = sum(x.T @ race_terms(o + x @ w)[2] @ x for o, x, _ in D); se = np.sqrt(np.diag(np.linalg.pinv(H)))
    for j in range(10):
        print('描述', '初出' if j < 5 else '非初出', T1[j % 5], f'{w[j]/beta:+.2f} 分  z={w[j]/se[j]:+.2f}')


if __name__ == '__main__':
    main()
