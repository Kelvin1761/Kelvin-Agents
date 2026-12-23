"""EXP-20261223-09：RQ = R2 ＋ 試閘同組對手賽前動態實力。"""
import json
import numpy as np
import fit
import state_model as sm
from fit import W
from placing import matrix
from rank_vs_text import TB, figures, permute, walk
from run import racecard

PAR = (0.001, 0.65, 0.3, 0.0, 90.0)


def groups(trials):
    out = []
    for t in trials:
        if t['order'] == 1 or not out:
            out.append([])
        out[-1].append(t)
    return out


def rival_strength(races, gs):
    """races = [{date, horses:[{id, pos}]}] → {(烙號, 試閘日): 同組對手試閘前實力平均}。試閘當查詢（冇名次 = 唔更新）。"""
    rows = races + [{'date': g[0]['day'], 'horses': [{'id': t['code'], 'pos': None} for t in g]} for g in gs]
    states, _, _ = sm.track(*sm.compact(rows), PAR)
    out = {}
    for j, g in enumerate(gs):
        m = states[len(races) + j][0]
        for i, t in enumerate(g):
            out[(t['code'], t['day'])] = float(m.sum() - m[i]) / (len(g) - 1) if len(g) > 1 else 0.
    return out


def main():
    rows, allt = fit.load(); base = matrix(rows, figures(json.loads(TB.read_text())['trials']))
    races = []
    for r in rows:
        card, = (W / 'pack3/corpus/replay' / r['meeting']).glob(f'* Race {r["race"]} 排位表.md'); ids = racecard(card)
        races.append({'date': r['date'], 'horses': [{'id': ids[int(h['n'])][1], 'pos': h['pos']} for h in r['horses']]})
    q = rival_strength(races, groups(allt))
    trial = [[None if t is None else {**t, 'q': q[(t['code'], t['day'])]} for t in r['trial']] for r in rows]
    vals = np.array([t['q'] for x in trial for t in x if t]); print('q 分佈', np.percentile(vals, [5, 25, 50, 75, 95]).round(3).tolist(), 'SD', vals.std().round(3))
    def xs(tr):
        return [np.hstack([b, [[t['q'], t['q'] * bool(h['debut'])] if t else [0., 0.] for h, t in zip(r['horses'], x)]]) for r, b, x in zip(rows, base, tr)]
    res, ll = walk(rows, xs(trial), 'rq'); _, l2 = walk(rows, base)
    with (W / 'trialtxt/rq.jsonl').open('w', encoding='utf-8') as f:
        for r in res:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    null = [walk(rows, xs(permute(rows, trial, np.random.default_rng(s))))[1] for s in range(20)]
    print('條件似然 R2', round(l2, 3), 'RQ', round(ll, 3), '調轉 20 次 平均', round(float(np.mean(null)), 3), '最高', round(max(null), 3), '真值贏', sum(ll > v for v in null), '／20')


if __name__ == '__main__':
    main()
