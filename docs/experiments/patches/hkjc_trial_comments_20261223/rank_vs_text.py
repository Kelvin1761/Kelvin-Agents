"""EXP-20261223-07：試閘數字（名次／時間）R，同 R＋文字 RT。"""
import collections, json, statistics
import numpy as np
import fit
from fit import W, season, pack, usable, t1
from run import racecard

TB = W / 'pack3/corpus/hk_dev_racing/HKJC_Sections/barrier_trials.json'


def figures(table):
    """{(烙號, 日): 每公里快過標準幾多秒}；標準只用嚴格較早日子。"""
    days = collections.defaultdict(list)
    for c, v in table.items():
        for e in v:
            if len(e) >= 6 and e[0] <= '2024-07-31':
                days[e[0]].append((c, e))
    hist, out = collections.defaultdict(list), {}
    for d in sorted(days):
        for c, e in days[d]:
            h = hist[tuple(e[2:5])]
            h = h if len(h) >= 30 else hist[tuple(e[2:4])]
            if len(h) >= 30:
                m = statistics.median(h[-600:]); out[(c, d)] = (m - min(e[5], m + 3)) / (e[3] / 1000)
        for c, e in days[d]:
            hist[tuple(e[2:5])].append(e[5]); hist[tuple(e[2:4])].append(e[5])
    return out


def numbers(h, t, v):
    if not t:
        return [0.] * 8
    base = [(t['order'] - 1) / max(t['field'] - 1, 1), v or 0., 1., float(v is None)]
    return base + [x * bool(h['debut']) for x in base]


def permute(rows, trial, rng):
    out = [list(t) for t in trial]
    for r, t, o in zip(rows, trial, out):
        for deb in (True, False):
            k = [j for j, h in enumerate(r['horses']) if t[j] and bool(h['debut']) == deb]
            for j, q in zip(k, rng.permutation(k)):
                o[j] = t[int(q)]
    return out


def features(num, trial=None):
    return num if trial is None else [np.hstack([n, [t1(t) if t else [0.] * 5 for t in q]]) for n, q in zip(num, trial)]


def walk(rows, xs, log=None):
    out = [{k: v for k, v in r.items() if k != 'trial'} for r in rows]; ll = 0.
    for ts in (2021, 2022, 2023):
        prev = [i for i, r in enumerate(rows) if season(r['date']) < ts and usable(r)]
        beta = float(fit.fit(pack(rows, xs, prev))[0]); w = fit.fit(pack(rows, xs, prev, beta))
        now = [i for i, r in enumerate(rows) if season(r['date']) == ts]
        T = pack(rows, xs, [i for i in now if usable(rows[i])], beta); ll += fit.loglik(T, w) - fit.loglik(T, w * 0)
        if log:
            print(log, ts, (w / beta).round(2).tolist(), flush=True)
        for i in now:
            r = rows[i]; order = {n: j for j, n in enumerate(r['picks'])}
            hs = [{**h, 'raw': round(h['raw'] + float(x @ w / beta), 6)} for h, x in zip(r['horses'], xs[i])]
            out[i].update(horses=hs, picks=[h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], order.get(h['n'], 99)))])
    return out, ll


def main():
    rows, _ = fit.load(); tf = figures(json.loads(TB.read_text())['trials']); num = []
    for r in rows:
        card, = (W / 'pack3/corpus/replay' / r['meeting']).glob(f'* Race {r["race"]} 排位表.md'); ids = racecard(card)
        num.append(np.array([numbers(h, t, tf.get((ids[int(h['n'])][1], t['day'])) if t else None) for h, t in zip(r['horses'], r['trial'])]))
    trial = [r['trial'] for r in rows]
    print('特徵：名次 時間 有試閘 時間缺 ×初出四個', '｜文字', fit.T1)
    for name, xs in (('r', features(num)), ('rt', features(num, trial))):
        res, ll = walk(rows, xs, name); print(name, '目標季條件似然增益', round(ll, 3))
        with (W / f'trialtxt/{name}.jsonl').open('w', encoding='utf-8') as f:
            for r in res:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
    null = [walk(rows, features(num, permute(rows, trial, np.random.default_rng(s))))[1] for s in range(20)]
    print('RT 真 ', round(ll, 3), '調轉文字 20 次 最高', round(max(null), 3), '平均', round(float(np.mean(null)), 3), '；真值贏', sum(ll > v for v in null), '／20')


if __name__ == '__main__':
    main()
