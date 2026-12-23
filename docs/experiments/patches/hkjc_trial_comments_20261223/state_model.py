#!/usr/bin/env python3
"""EXP-20261223-04 狀態追蹤：每匹馬嘅動態實力（計埋對手強弱、隔咗幾耐）。規則見實驗記錄。

歧義處理（跑結果之前寫低）：「可另乘收縮」唔用，Kalman 平均值本身已經按仗數收縮；初出（冇任何往績觀測）調整 = 0。
"""
import argparse
import datetime as dt
import itertools
import json
import math
import re
from pathlib import Path
from statistics import NormalDist

import numpy as np

ND = NormalDist()


def season(d):
    y, m = int(d[:4]), int(d[5:7])
    return y if m >= 8 else y - 1


def card_identities(text):
    """Use the HKJC brand as canonical identity, whether or not an ID is present."""
    identities, duplicates = {}, set()
    for block in re.split(r'(?m)^馬號:\s*', text)[1:]:
        n = re.match(r'(\d+)', block)
        official = re.search(r'(?m)^HKJC馬匹ID:\s*(HK_\d{4}_([A-Z]\d{3}))\s*$', block)
        brand = re.search(r'(?m)^烙號:\s*([A-Z]\d{3})\s*$', block)
        if not n:
            continue
        number = int(n.group(1))
        if number in identities:
            duplicates.add(number)
            continue
        if official and brand and official.group(2) != brand.group(1):
            duplicates.add(number)
            continue
        if official or brand:
            identities[number] = official.group(2) if official else brand.group(1)
    for number in duplicates:
        identities.pop(number, None)
    return identities


def load(base, corpus):
    rows = [json.loads(l) for l in base.open(encoding='utf-8')]
    rows = [r for r in rows if 'horses' in r]
    for r in rows:
        card, = (corpus / 'replay' / r['meeting']).glob(f"* Race {int(r['race'])} 排位表.md")
        ids = card_identities(card.read_text(encoding='utf-8'))
        for h in r['horses']:
            h['id'] = ids[h['n']]
    return sorted(rows, key=lambda r: (r['date'], r['meeting'], int(r['race'])))


def compact(rows):
    """→ [(日序, id 陣列, z 陣列（冇名次 = nan）)]，按日分組。"""
    days, index = {}, {}
    for i, r in enumerate(rows):
        hs = r['horses']
        fin = [h['pos'] for h in hs if h['pos']]
        n = len(fin)
        z = [ND.inv_cdf(1 - (sorted(fin).index(h['pos']) + 0.5) / n) if h['pos'] else math.nan for h in hs]
        k = [index.setdefault(h['id'], len(index)) for h in hs]
        days.setdefault(dt.date.fromisoformat(r['date']).toordinal(), []).append((i, np.array(k), np.array(z)))
    return sorted(days.items()), len(index)


def track(days, count, par, *, until=None):
    """逐日：先預測晒全日，再更新。→ (每場 [θ̂, 方差, 有冇往績], 對數似然, 觀測數)。

    par = (q 每日, r, p0, 趨勢方差每日, 趨勢半衰日數)；趨勢方差 0 = S1。
    """
    q, r, p0, qs, half = par
    m, s = np.zeros(count), np.zeros(count)
    P, C, V = np.full(count, p0), np.zeros(count), np.zeros(count)
    last, seen = np.full(count, -1), np.zeros(count, bool)
    lam = math.log(2) / half
    out, ll, obs = {}, 0.0, 0
    for day, races in days:
        if until is not None and day > until:
            break
        pend = []
        for i, k, z in races:
            gap = np.where(last[k] >= 0, day - last[k], 0).astype(float)
            if qs:
                phi = np.exp(-lam * gap)
                b = (1 - phi) / lam                      # 趨勢累積到水平
                mm, ss = m[k] + b * s[k], phi * s[k]
                pp = P[k] + 2 * b * C[k] + b * b * V[k] + q * gap
                cc = phi * (C[k] + b * V[k])
                vv = np.where(seen[k], phi * phi * V[k] + qs * gap, 0.0)
            else:
                mm, ss, pp, cc, vv = m[k], s[k], P[k] + q * gap, C[k], V[k]
            out[i] = (mm.copy(), pp.copy(), seen[k].copy())
            pend.append((k, z, mm, ss, pp, cc, vv))
        for k, z, mm, ss, pp, cc, vv in pend:
            ok = ~np.isnan(z)
            m[k], s[k], P[k], C[k], V[k], last[k] = mm, ss, pp, cc, vv, day
            n = int(ok.sum())
            if n < 2:
                continue
            opp = (mm[ok].sum() - mm[ok]) / (n - 1)
            e = z[ok] + opp - mm[ok]
            S = pp[ok] + r
            ll += float(-0.5 * (np.log(2 * math.pi * S) + e * e / S).sum())
            obs += n
            kk = k[ok]
            m[kk] = mm[ok] + pp[ok] / S * e
            s[kk] = ss[ok] + cc[ok] / S * e
            P[kk] = pp[ok] - pp[ok] ** 2 / S
            C[kk] = cc[ok] - pp[ok] * cc[ok] / S
            V[kk] = vv[ok] - cc[ok] ** 2 / S
            seen[kk] = True
    return out, ll, obs


Q = (0.0, 0.0001, 0.0003, 0.001, 0.003)
R = (0.5, 0.65, 0.8, 0.95)
P0 = (0.05, 0.15, 0.3, 0.6)
QS = (1e-7, 1e-6, 1e-5)
HALF = (60.0, 180.0)


def choose(days, count, cutoff, trend):
    train = [d for d in days if d[0] <= cutoff]
    best = max(((track(train, count, (q, r, p, 0.0, 90.0))[1], (q, r, p, 0.0, 90.0)) for q, r, p in itertools.product(Q, R, P0)))
    if not trend:
        return best
    q0, r0, p0 = best[1][:3]
    grid = itertools.product(sorted({q0, max(q0 / 3, 0.0), 0.0}), [r0], [p0], QS, HALF)
    return max((track(train, count, g)[1], g) for g in grid)


def feature(state):
    """θ̂ − 場均（只計有往績嘅馬）；初出 = 0。"""
    m, _, seen = state
    x = np.zeros(len(m))
    if seen.sum() >= 2:
        x[seen] = m[seen] - m[seen].mean()
    return x


def fit_gamma(rows, xs, idx):
    """入頭三 logit：offset logit(3/n) ＋ a ＋ α·(raw−場均) ＋ g·x → γ = g/α。"""
    A, y, off = [], [], []
    for i in idx:
        hs = rows[i]['horses']
        raw = np.array([h['raw'] for h in hs]); raw = raw - raw.mean()
        n = sum(1 for h in hs if h['pos'])
        if n < 5:
            continue
        for j, h in enumerate(hs):
            if h['pos']:
                A.append((1.0, raw[j], xs[i][j])); y.append(h['pos'] <= 3); off.append(math.log(3 / (n - 3)))
    A, y, off = np.array(A), np.array(y, float), np.array(off)
    w = np.zeros(3)
    for _ in range(50):
        p = 1 / (1 + np.exp(-(off + A @ w)))
        step = np.linalg.solve((A * (p * (1 - p))[:, None]).T @ A + 1e-9 * np.eye(3), A.T @ (y - p))
        w += step
        if abs(step).max() < 1e-10:
            break
    return w[2] / w[1], w


def build(rows, trend, *, shuffle=None, log=print):
    days, count = compact(rows)
    out = [dict(r) for r in rows]
    rng = np.random.default_rng(shuffle) if shuffle is not None else None
    for ts in (2021, 2022, 2023):
        prev = [i for i, r in enumerate(rows) if season(r['date']) < ts]
        cutoff = max(dt.date.fromisoformat(rows[i]['date']).toordinal() for i in prev)
        ll, par = choose(days, count, cutoff, trend)
        states, _, _ = track(days, count, par)
        xs = {i: feature(st) for i, st in states.items()}
        if rng is not None:
            xs = {i: rng.permutation(x) for i, x in xs.items()}
        gamma, w = fit_gamma(rows, xs, prev)
        log(f'{"S2" if trend else "S1"} 目標季 {ts}：(q,r,p0,qs,half)={par} 訓練似然 {ll:.1f} γ={gamma:+.4f} logit={np.round(w, 4).tolist()} x SD={np.concatenate([xs[i] for i in prev]).std():.3f}')
        for i, r in enumerate(rows):
            if season(r['date']) == ts:
                hs = [{**h, 'raw': round(h['raw'] + float(gamma * x), 6)} for h, x in zip(r['horses'], xs[i])]
                order = {n: j for j, n in enumerate(r['picks'])}
                out[i] = {**r, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], order.get(h['n'], 99)))]}
    return out


def dump(rows, path):
    with path.open('w', encoding='utf-8') as f:
        for r in rows:
            f.write(json.dumps({**r, 'horses': [{k: v for k, v in h.items() if k != 'id'} for h in r['horses']]}, ensure_ascii=False) + '\n')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base', type=Path, required=True); p.add_argument('--corpus', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args(); a.out.mkdir(parents=True, exist_ok=True)
    rows = load(a.base, a.corpus)
    same = sum([h['n'] for h in sorted(r['horses'], key=lambda h: -h['raw'])] == r['picks'] for r in rows)
    print(f'{len(rows)} 場；按 raw 重排同原 picks 一致 {same}')
    for name, trend, sh in (('s1', False, None), ('s2', True, None), ('s1_shuffle', False, 7), ('s2_shuffle', True, 7)):
        dump(build(rows, trend, shuffle=sh), a.out / f'{name}.jsonl')


if __name__ == '__main__':
    main()
