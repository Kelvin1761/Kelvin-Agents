"""EXP-20261223-06：T1 只畀初出（D1）／只畀非初出（N1），另加對照同描述。"""
import collections, json
import numpy as np
import fit
from fit import W, season, pack, usable, race_terms


def only(rows, debut):
    return [{**r, 'trial': [t if bool(h['debut']) == debut else None for h, t in zip(r['horses'], r['trial'])]} for r in rows]


def swap_within_season(rows, seed):
    rng = np.random.default_rng(seed); out = [{**r, 'trial': list(r['trial'])} for r in rows]; pos = collections.defaultdict(list)
    for i, r in enumerate(out):
        pos[season(r['date'])] += [(i, j) for j, t in enumerate(r['trial']) if t]
    for k in pos.values():
        vals = [out[i]['trial'][j] for i, j in k]
        for (i, j), q in zip(k, rng.permutation(len(k))):
            out[i]['trial'][j] = vals[q]
    return out


def main():
    rows, allt = fit.load()
    D, N = only(rows, True), only(rows, False)
    for name, rr, sh in (('d1', D, None), ('n1', N, None), ('d1_shuffle', swap_within_season(D, 7), None), ('n1_shuffle', N, 7)):
        print(name, '有評語', sum(bool(t) for r in rr for t in r['trial']))
        with (W / f'trialtxt/{name}.jsonl').open('w', encoding='utf-8') as f:
            for r in fit.build(rr, allt, 't1', sh):
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
    ok = [i for i, r in enumerate(rows) if usable(r)]; beta = float(fit.fit(pack(rows, None, ok))[0])
    tab = collections.defaultdict(lambda: [0, 0, 0.])
    for i in ok:
        hs = [(h, t) for h, t in zip(rows[i]['horses'], rows[i]['trial']) if h['pos']]
        raw = np.array([h['raw'] for h, _ in hs]); p = race_terms(beta * (raw - raw.mean()))[1]
        for (h, t), q in zip(hs, p):
            g = '冇評語' if not t else 'good' if t['good'] and not t['bad'] else 'bad' if t['bad'] and not t['good'] else '其他'
            for s in (season(rows[i]['date']), '全部'):
                c = tab[('初出' if h['debut'] else '非初出', g, str(s))]; c[0] += 1; c[1] += h['pos'] <= 3; c[2] += q
    for k, (n, y, e) in sorted(tab.items()):
        print('描述', *k, f'n={n} 實際頭三 {y/n:.1%} 模型預期 {e/n:.1%} 差 {(y-e)/n*100:+.1f}pp')


if __name__ == '__main__':
    main()
