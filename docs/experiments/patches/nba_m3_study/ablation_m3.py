"""Revision 7 dev ablation. Historical features are box-score proxies, not live Out.

Only dev caches are opened. This script never reads holdout or writes production data.
"""
import argparse
import json
import pickle
from datetime import date
import numpy as np
import fit_m3 as F

S, R, HERE = F.S, F.R, F.HERE
NAMES = ['first_game_out_pool', 'multi_out', 'first_x_bench', 'multi_x_bench', 'returning_pool', 'returning_x_bench']
GROUPS = {'first': (0, 2), 'multi': (1, 3), 'returning': (4, 5)}


def compare(rows, left, right, seed=20261204):
    """Paired day bootstrap of absolute error left minus right."""
    if not rows:
        return {'n': 0, 'days': 0, 'mean': None, 'ci': None}
    delta = [abs(r['y']-r[left])-abs(r['y']-r[right]) for r in rows]
    days = [r['day'] for r in rows]
    boot = R.day_boot(days, delta, [1.] * len(rows), np.random.default_rng(seed)) if len(set(days)) > 1 else []
    return {'n': len(rows), 'days': len(set(days)), 'mean': float(np.mean(delta)),
            'ci': [float(v) for v in np.percentile(boot, [2.5, 97.5])] if len(boot) else None}


def drop_rule(metric):
    ci, mean = metric['ci'], metric['mean']
    if ci is None or mean is None:
        return None
    return ci[1] <= 0 or (ci[0] <= 0 <= ci[1] and mean <= 0)


def evaluate(rows, edges):
    full, full_coefs = F.forward_fit(rows, edges)
    result = {'full_folds': full_coefs, 'groups': {}}
    affected = lambda r: any(r['x'])
    result['full_vs_m2'] = {key: compare(sub, 'm3', 'm2') for key, sub in
                            [('all', full), ('affected', [r for r in full if affected(r)])]}
    for group, removed in GROUPS.items():
        keep = [i for i in range(len(NAMES)) if i not in removed]
        reduced, coefs = F.forward_fit([{**r, 'x': [r['x'][i] for i in keep]} for r in rows], edges)
        if len(reduced) != len(full):
            raise ValueError('fold populations differ')
        paired = [{**a, 'reduced': b['m3']} for a, b in zip(full, reduced)]
        subsets = {'all': paired, 'affected': [r for r in paired if affected(r)]}
        metrics = {name: {'reduced_vs_full': compare(rs, 'reduced', 'm3'),
                          'reduced_vs_m2': compare(rs, 'reduced', 'm2')} for name, rs in subsets.items()}
        result['groups'][group] = {'folds': coefs, 'metrics': metrics,
                                    'drop': drop_rule(metrics['affected']['reduced_vs_full'])}
    return result


def refit_r8(rows, edges):
    names = [NAMES[i] for i in (0, 2, 4, 5)]
    rows = [{**r, 'x': [r['x'][i] for i in (0, 2, 4, 5)]} for r in rows]
    predicted, folds = F.forward_fit(rows, edges)
    train = [r for r in rows if 1 <= S.fold_of(r['day'], edges) <= 3]
    x = np.array([r['x'] for r in train], dtype=float)
    coef = np.linalg.lstsq(x, np.array([r['y'] - r['m2'] for r in train]), rcond=None)[0]
    freeze = {'features': names, 'coef': coef.tolist(),
              'fit_window': {'folds': [1, 2, 3], 'start': str(min(r['day'] for r in train)),
                             'end': str(max(r['day'] for r in train)), 'n': len(train)},
              'bench_definition': 'starter_minority_last5', 'rule': 'EXP-20261203-01 r8'}
    result = {'seed': 20261204, 'bootstrap_reps': 2000, 'fold_edges': list(map(str, edges)),
              'folds': folds, 'all': compare(predicted, 'm3', 'm2'),
              'affected': compare([r for r in predicted if any(r['x'])], 'm3', 'm2'),
              'affected_definition': 'any of the four features nonzero', 'refit': freeze,
              'limitations': ['Historical absence is a box-score proxy, not 21:00 Out; unlisted may use future return.',
                              'M2 fitted on all dev; fold 0 has no rows and fold 1 has no prior training.',
                              'Bench requires at least three prior appearances; otherwise interaction is zero.',
                              'Bench is evaluated strictly before each absence or return event; with multiple events all must qualify.',
                              'OLS without intercept; no ablation repeated.']}
    (HERE / 'coef_m3.json').write_text(json.dumps(freeze, indent=2) + '\n')
    out = HERE / 'results'
    (out / 'refit_m3.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    (out / 'refit_m3.md').write_text('# EXP-20261203-01 修訂 8：dev 重擬合\n\n'
        'MAE 差為 M3 − M2；負數代表 M3 較低。歷史缺陣屬箱面代理，不能代替上線判決。\n\n```json\n'
        + json.dumps(result, indent=2, ensure_ascii=False) + '\n```\n')
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--revision', choices=('r7', 'r8'), default='r7')
    args = parser.parse_args()
    games, tl = S.build_timeline(S.in_dev)
    edges = S.make_folds([d for d, _ in games])
    with (R.ROOT / '.scratch/m3_study/m2_corpus.pkl').open('rb') as f:
        corpus = pickle.load(f)['dev']
    if any(not S.in_dev(date.fromisoformat(r['day'])) for r in corpus):
        raise ValueError('non-dev corpus row')
    idx = R.corpus_index(corpus)
    by_key = {(g['eid'], pid): (abbr, g) for abbr, gs in tl.teams.items() for g in gs for pid in g['players']}
    rows = []
    for key, c in idx.items():
        if key in by_key:
            abbr, g = by_key[key]
            rows.append({'day': g['day'], 'y': c['y'], 'm2': R.predict(c)[0],
                         'x': F.features(tl, abbr, g, c['pid'], True,
                                         'starter_minority_last5' if args.revision == 'r8' else 'legacy')})
    if args.revision == "r8":
        print(json.dumps(refit_r8(rows, edges), ensure_ascii=False))
        return
    result = evaluate(rows, edges)
    result.update({'seed': 20261204, 'bootstrap_reps': 2000, 'fold_edges': list(map(str, edges)),
                   'affected_definition': 'any full-model feature nonzero, same population for every comparison',
                   'season_b': {'status': 'NOT EVALUATED', 'reason': 'Production Out and as-of S inputs not yet reconstructed; no proxy substitution.'},
                   'limitations': ['Historical Out uses box-score proxy; M2 fitted on all dev.', 'OLS without intercept as prior diagnostic.', 'folds indexed 0–3; fold 0 has no eligible rows.']})
    if any(v['drop'] is None for v in result['groups'].values()):
        result['freeze_status'] = 'not evaluable: at least one group rule lacks CI'
    else:
        dropped = [g for g,v in result['groups'].items() if v['drop']]
        keep = [i for i in range(len(NAMES)) if not any(i in GROUPS[g] for g in dropped)]
        train = [r for r in rows if 1 <= S.fold_of(r['day'], edges) <= 3]
        coef = np.linalg.lstsq(np.array([[r['x'][i] for i in keep] for r in train]),
                               np.array([r['y']-r['m2'] for r in train]), rcond=None)[0]
        freeze = {'features': [NAMES[i] for i in keep], 'coef': coef.tolist(),
                  'fit_window': {'folds': [1,2,3], 'start': str(min(r['day'] for r in train)),
                                 'end': str(max(r['day'] for r in train)), 'n': len(train)},
                  'rule': 'EXP-20261203-01 r7'}
        (HERE / 'coef_m3.json').write_text(json.dumps(freeze, indent=2)+'\n')
        result['freeze_status'] = 'written'; result['dropped'] = dropped
    out = HERE / 'results'
    (out/'ablation_m3.json').write_text(json.dumps(result, indent=2, ensure_ascii=False)+'\n')
    (out/'ablation_m3.md').write_text('# EXP-20261203-01 修訂 7：dev 消融\n\n剷走版減全組；負數代表剷走後 MAE 較低。受影響子集固定用全組任一特徵非零。歷史缺陣為箱面代理；今季 (b) 未完成，不作判決。\n\n```json\n'+json.dumps(result, indent=2, ensure_ascii=False)+'\n```\n')
    print(json.dumps(result, ensure_ascii=False))

if __name__ == '__main__':
    main()
