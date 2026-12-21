#!/usr/bin/env python3
"""EXP-20261221-05 窄價差協議：普查＋功效預估。**唔讀賽果**（WINNER／LOSER、BSP 都唔讀）。

只用快照入面嘅 T−60／T−15／T−5 報價計：邊啲場全場 T−5 ACTIVE 馬都有雙邊報價兼買賣差 ≤2 格，
同埋喺呢啲場入面 R1–R4 會揀幾多注、注嘅 T−5 中間價分佈。之後用模擬結果（唔係真賽果）估功效：
- Q2：假設規則真實 ROI = +5%／+10%（扣佣後），後 50% 賽日測試，Holm 4 條，要 p<0.05 兼 CI 下限 >0。
- Q1-A：假設真實走勢效應 β60=β15=−0.5／−1.0（入水 20% → 勝率對數比 +0.11／+0.22），
  模擬賽果 ~ softmax(logit p5 + β·m)，頭半 fit、後半測，Δlogloss 賽日 bootstrap CI 全負先算 PASS。

Run: python3 docs/experiments/patches/au_betfair_narrow/census_power.py
"""
import json
import math
import os
import random
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[1] / 'au_betfair_q1q2'))
from judge import ROOT, WINDOWS, ladder, odds, rows  # noqa: E402

OUT = HERE.with_name('census_power.json')
SEED = 7


def price(r):
    b, l = odds(r.get('back')), odds(r.get('lay'))
    if b and l:
        return (b + l) / 2
    return odds(r.get('ltp'))


def census():
    ticks = ladder()
    races = []
    totals = {'settled_or_not_eligible_races': 0, 'eligible_three_windows': 0, 'strict_narrow': 0}
    for folder in sorted(p for p in ROOT.glob('20*') if p.is_dir()):
        cat = {r['market']: r for r in rows(folder / 'catalogue.jsonl') if (r.get('type') or 'WIN') == 'WIN'}
        # 只用 settle 嘅 status==CLOSED 做「已結算」篩（同原協議分母一致）；唔讀 runners。
        closed = {r['market'] for r in rows(folder / 'settle.jsonl') if r.get('status') == 'CLOSED' and r.get('market') in cat}
        starts = {m: datetime.fromisoformat(cat[m]['start'].replace('Z', '+00:00')).timestamp() * 1000
                  for m in closed if cat[m].get('start')}
        picked = {}
        for snap in rows(folder / 'snapshots.jsonl'):
            m = snap.get('market')
            if m not in starts or snap.get('status') != 'OPEN' or snap.get('inplay') is not False:
                continue
            for key, (early, late) in WINDOWS.items():
                if starts[m] - early * 60000 <= snap['ts'] <= starts[m] - late * 60000:
                    slot = picked.setdefault(m, {})
                    if key not in slot or snap['ts'] > slot[key]['ts']:
                        slot[key] = snap
        for m, snaps in picked.items():
            if len(snaps) != 3:
                continue
            totals['eligible_three_windows'] += 1
            t5 = [r for r in snaps['t5'].get('runners', []) if r.get('status') == 'ACTIVE']
            if len(t5) < 2:
                continue
            ok = True
            for r in t5:
                b, l = odds(r.get('back')), odds(r.get('lay'))
                bi = ticks.get(round(b, 2)) if b else None
                li = ticks.get(round(l, 2)) if l else None
                if bi is None or li is None or not 0 <= li - bi <= 2:
                    ok = False
                    break
            if not ok:
                continue
            p60 = {r['id']: price(r) for r in snaps['t60'].get('runners', [])}
            p15 = {r['id']: price(r) for r in snaps['t15'].get('runners', [])}
            horses = []
            for r in t5:
                p5 = price(r)
                a, c = p60.get(r['id']), p15.get(r['id'])
                if not (p5 and a and c):
                    ok = False
                    break
                horses.append((p5, math.log(p5 / a), math.log(p5 / c)))
            if not ok:
                continue
            totals['strict_narrow'] += 1
            races.append({'day': folder.name, 'horses': horses})
    return races, totals


def rules(race):
    h = race['horses']
    picks = {'R1': [], 'R2': [], 'R3': [], 'R4': []}
    steam = [i for i, x in enumerate(h) if x[1] <= -0.223]
    picks['R1'] = steam
    picks['R3'] = [i for i, x in enumerate(h) if x[1] >= 0.223]
    picks['R4'] = [i for i in steam if h[i][0] <= 10]
    if steam:
        order = sorted(range(len(h)), key=lambda i: h[i][0])
        rest = [i for i in order[2:] if h[i][1] > -0.051]
        if rest:
            picks['R2'] = [rest[0]]
    return picks


def split_days(races):
    days = sorted({r['day'] for r in races})
    return set(days[len(days) // 2:]), days


def q2_power(races, edge, sims, rng):
    test_days, _ = split_days(races)
    bets = {k: [] for k in ('R1', 'R2', 'R3', 'R4')}
    for race in races:
        if race['day'] not in test_days:
            continue
        for k, idx in rules(race).items():
            bets[k].extend((race['day'], race['horses'][i][0]) for i in idx)
    commission = 0.10  # 保守：NSW 底率
    passes = 0
    counts = {k: len(v) for k, v in bets.items()}
    for _ in range(sims):
        pvals, lows = {}, {}
        for k, bl in bets.items():
            if len(bl) < 20:
                pvals[k], lows[k] = 1.0, -1.0
                continue
            # 真實勝率令扣佣後期望 ROI = edge：p*(o-1)*(1-c) - (1-p) = edge
            res = []
            for day, o in bl:
                p = min(0.99, (1 + edge) / ((o - 1) * (1 - commission) + 1))
                res.append((day, (o - 1) * (1 - commission) if rng.random() < p else -1.0))
            by_day = {}
            for d, x in res:
                by_day.setdefault(d, []).append(x)
            groups = list(by_day.values())
            roi = sum(x for _, x in res) / len(res)
            boots = []
            for _ in range(300):
                s = n = 0
                for _ in groups:
                    g = groups[rng.randrange(len(groups))]
                    s += sum(g)
                    n += len(g)
                boots.append(s / n if n else 0.0)
            boots.sort()
            lows[k] = boots[int(0.025 * len(boots))]
            pvals[k] = max(1 / len(boots), sum(b <= 0 for b in boots) / len(boots)) * 2
            pvals[k] = min(1.0, pvals[k])
            _ = roi
        ordered = sorted(pvals, key=pvals.get)
        hit = False
        for j, k in enumerate(ordered):
            if pvals[k] * (4 - j) >= 0.05:
                break
            if lows[k] > 0:
                hit = True
        passes += hit
    return passes / sims, counts


def fit(races, beta_init):
    beta = np.array(beta_init, float)
    k = len(beta)
    for _ in range(25):
        g = np.zeros(k)
        H = np.zeros((k, k))
        for X, y in races:
            z = X @ beta
            z -= z.max()
            p = np.exp(z) / np.exp(z).sum()
            g += X[y] - p @ X
            mu = p @ X
            H -= (X * p[:, None]).T @ X - np.outer(mu, mu)
        try:
            step = np.linalg.solve(H, g)
        except np.linalg.LinAlgError:
            break
        beta -= step
        if np.abs(step).max() < 1e-7:
            break
    return beta


def ll(X, y, beta):
    z = X @ beta
    z -= z.max()
    return -(z[y] - math.log(np.exp(z).sum()))


def q1_power(races, effect, sims, rng):
    test_days, _ = split_days(races)
    base = []
    for race in races:
        h = np.array(race['horses'])
        p5 = (1 / h[:, 0]) / (1 / h[:, 0]).sum()
        X = np.column_stack([np.log(p5 / (1 - p5)), h[:, 1], h[:, 2]])
        base.append((race['day'], X))
    passes = 0
    nrng = np.random.default_rng(SEED)
    for _ in range(sims):
        data = []
        for day, X in base:
            z = X[:, 0] + effect * (X[:, 1] + X[:, 2])
            p = np.exp(z - z.max())
            p /= p.sum()
            data.append((day, X, int(nrng.choice(len(p), p=p))))
        train = [(X, y) for d, X, y in data if d not in test_days]
        test = [(d, X, y) for d, X, y in data if d in test_days]
        bA = fit([(X[:, :1], y) for X, y in train], [1.0])
        bB = fit(train, [1, 0, 0])
        diff = {}
        for d, X, y in test:
            diff.setdefault(d, []).append(ll(X, y, bB) - ll(X[:, :1], y, bA))
        groups = list(diff.values())
        boots = []
        for _ in range(300):
            s = n = 0
            for _ in groups:
                g = groups[rng.randrange(len(groups))]
                s += sum(g)
                n += len(g)
            boots.append(s / n)
        boots.sort()
        passes += boots[int(0.975 * len(boots))] < 0
    return passes / sims


def main():
    if not os.path.ismount('/Volumes/Kelvin Hardisk 1') or not ROOT.is_dir():
        raise SystemExit('External disk not mounted or log root missing')
    rng = random.Random(SEED)
    races, totals = census()
    days = sorted({r['day'] for r in races})
    by_day = {}
    for r in races:
        by_day[r['day']] = by_day.get(r['day'], 0) + 1
    sizes = [len(r['horses']) for r in races]
    result = {'protocol': 'EXP-20261221-05', 'outcomes_read': False, 'totals': totals,
              'narrow_days': len(days), 'narrow_by_day': by_day,
              'field_size_median': float(np.median(sizes)) if sizes else None, 'seed': SEED}
    if len(races) >= 40:
        q2 = {}
        for edge in (0.05, 0.10):
            pw, counts = q2_power(races, edge, 200, rng)
            q2[f'roi_{edge:+.2f}'] = pw
            q2['test_half_bets'] = counts
        result['q2_power'] = q2
        result['q1a_power'] = {f'beta_{e}': q1_power(races, e, 100, rng) for e in (-0.5, -1.0)}
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
