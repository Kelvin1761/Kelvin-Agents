"""EXP-20261223-08：R2 = 名次、時間、有試閘（各自再 ×初出），冇「時間缺」欄。"""
import json
import numpy as np
import fit
from fit import W, season
from rank_vs_text import TB, figures, numbers, walk
from run import racecard

KEEP = [0, 1, 2, 4, 5, 6]


def matrix(rows, tf):
    out = []
    for r in rows:
        card, = (W / 'pack3/corpus/replay' / r['meeting']).glob(f'* Race {r["race"]} 排位表.md'); ids = racecard(card)
        out.append(np.array([numbers(h, t, tf.get((ids[int(h['n'])][1], t['day'])) if t else None) for h, t in zip(r['horses'], r['trial'])])[:, KEEP])
    return out


def main():
    rows, _ = fit.load(); xs = matrix(rows, figures(json.loads(TB.read_text())['trials']))
    res, ll = walk(rows, xs, 'r2'); print('目標季條件似然增益', round(ll, 3))
    base = {(r['meeting'], r['race']): r for r in rows}
    def dump(name, rs):
        with (W / f'trialtxt/{name}.jsonl').open('w', encoding='utf-8') as f:
            for r in rs: f.write(json.dumps({k: v for k, v in r.items() if k != 'trial'}, ensure_ascii=False) + '\n')
    dump('r2', res)
    for name, deb in (('r2_debut', True), ('r2_other', False)):
        out = []
        for r in res:
            b = base[(r['meeting'], r['race'])]; order = {n: j for j, n in enumerate(b['picks'])}
            hs = [k if bool(h['debut']) == deb else {**h} for h, k in zip(b['horses'], r['horses'])]
            out.append({**r, 'horses': hs, 'picks': [h['n'] for h in sorted(hs, key=lambda h: (-h['raw'], order.get(h['n'], 99)))]})
        dump(name, out)
    bad = lambda r: r['date'] == '2023-06-18' and int(r['race']) == 4
    dump('base_x', [r for r in rows if not bad(r)]); dump('r2_x', [r for r in res if not bad(r)])
    dump('r_x', [r for r in map(json.loads, (W / 'trialtxt/r.jsonl').open()) if not bad(r)])
    d = np.concatenate([[k['raw'] - h['raw'] for h, k in zip(base[(r['meeting'], r['race'])]['horses'], r['horses'])] for r in res if season(r['date']) > 2020])
    print('調整分佈 最細／最大', d.min().round(1), d.max().round(1), '唔係零比例', (abs(d) > 1e-6).mean().round(3))


if __name__ == '__main__':
    main()
