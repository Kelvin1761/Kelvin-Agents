"""EXP-20261203-01 rev 5 then rev 4: dev-only research; no live writes.

Historical absence is a box-score proxy, not 21:00 Out. Results are diagnostic
and cannot establish the preregistered production-feature verdict.
"""
import argparse
import json
import pickle
from collections import defaultdict
from datetime import date
from pathlib import Path
import numpy as np
import residual as R

S = R.study
HERE = Path(__file__).resolve().parent
SEED = 20261204


def return_rows(tl, rows):
    """Complete study.build_rows' omitted bench return cells using its matching rules."""
    out = [r for r in rows if r['keys'][0][0] == 'ret' and r['keys'][0][1] != '本人']
    cache = {}
    for abbr, gs in tl.teams.items():
        for sp in tl.spells[abbr]:
            if sp['typ'] != 'inj':
                continue
            m, s, e = sp['m'], sp['s'], sp['e']
            lock = tl.lock_roles(abbr, m, s)
            for k in range(e + 1, min(len(gs), e + 1 + S.RETURN_WINDOW)):
                g = gs[k]
                if g['players'].get(m, {}).get('status') != 'played':
                    break
                if not g['clean'] or g['spread'] is None:
                    continue
                for pid, p in g['players'].items():
                    if pid == m or p['status'] != 'played' or pid in g['absent'] or len(tl.prior(abbr, pid, k)) < 5:
                        continue
                    if pid == lock['takeover'] or pid in lock['starters']:
                        continue
                    key = (abbr, pid)
                    if key not in cache:
                        cache[key] = S._control_pool(tl, abbr, pid, 'std')
                    controls = S.pick_controls(cache[key], g['day'], g['bucket'], g['spread'])
                    if controls:
                        out.append(S.make_row(abbr, pid, g, controls, [('ret', '板凳', S.phase_ret(k-e))],
                                              (abbr, m, s, 'ret'), {'mid': None, 'len': 'len<=2' if e-s+1 <= 2 else 'len3+'}))
    return out


def rate_summary(rows, stat, edges, rng):
    num = [r[stat] - r['min'] * r['S_'+stat] for r in rows]
    den = [r['min'] for r in rows]
    mean = sum(num) / sum(den)
    boot = R.day_boot([r['day'] for r in rows], num, den, rng) if len({r['day'] for r in rows}) > 1 else []
    ci = [float(x) for x in np.percentile(boot, [2.5, 97.5])] if len(boot) else None
    folds = []
    for f in range(4):
        sub = [(n, d) for n, d, r in zip(num, den, rows) if S.fold_of(r['day'], edges) == f]
        folds.append(sum(n for n, _ in sub) / sum(d for _, d in sub) if len(sub) >= 3 else None)
    same = sum(v is not None and v != 0 and mean != 0 and (v > 0) == (mean > 0) for v in folds)
    spells = len({r['spell'] for r in rows})
    return {'mean': mean, 'ci': ci, 'fold_means': folds, 'folds_same_dir': same, 'spells': spells,
            'player_games': len(rows), 'days': len({r['day'] for r in rows}),
            'candidate': bool(ci and (ci[0] > 0 or ci[1] < 0) and spells >= S.MIN_SPELLS and same >= 3)}


def forward_fit(rows, edges):
    """Unregularized residual regression; first fold has no prior training, so is excluded."""
    out, coefs = [], []
    for fold in range(4):
        test = [r for r in rows if S.fold_of(r['day'], edges) == fold]
        train = [r for r in rows if S.fold_of(r['day'], edges) < fold]
        if not train or not test:
            coefs.append({'fold': fold, 'train': len(train), 'test': len(test), 'coef': None})
            continue
        assert max(r['day'] for r in train) < min(r['day'] for r in test)
        x = np.array([r['x'] for r in train], dtype=float)
        y = np.array([r['y'] - r['m2'] for r in train])
        coef = np.linalg.lstsq(x, y, rcond=None)[0]
        coefs.append({'fold': fold, 'train': len(train), 'test': len(test), 'train_end': str(max(r['day'] for r in train)),
                      'test_start': str(min(r['day'] for r in test)), 'rank': int(np.linalg.matrix_rank(x)), 'coef': coef.tolist()})
        for r in test:
            out.append({**r, 'm3': r['m2'] + float(np.dot(r['x'], coef))})
    return out, coefs


def metrics(rows, rng):
    if not rows:
        return {'n': 0, 'days': 0, 'mean': None, 'ci': None}
    delta = [abs(r['y']-r['m3']) - abs(r['y']-r['m2']) for r in rows]
    days = [r['day'] for r in rows]
    b = R.day_boot(days, delta, [1.0]*len(rows), rng) if len(set(days)) > 1 else []
    return {'n': len(rows), 'days': len(set(days)), 'mean': float(np.mean(delta)),
            'ci': [float(x) for x in np.percentile(b, [2.5,97.5])] if len(b) else None}


def features(tl, abbr, g, pid, returning, bench_definition="legacy"):
    """Box-score proxy only; role frozen at the beginning of each active spell."""
    if bench_definition not in ("legacy", "starter_minority_last5"):
        raise ValueError("unknown bench definition")
    k = g['k']; gs = tl.teams[abbr]
    active = [sp for sp in tl.spells[abbr] if sp['s'] <= k <= sp['e']]
    first = [sp for sp in active if sp['s'] == k and k > 0 and gs[k-1]['players'].get(sp['m'], {}).get('status') == 'played']
    def avg(sp):
        p = tl.prior(abbr, sp['m'], sp['s'])[-S.MAIN_WINDOW:]
        return sum(a[1] for a in p)/len(p) if p else 0
    pool = sum(avg(sp) for sp in first)
    multi = float(len(g['absent']) >= 2)
    # For multi-out, the study gives precedence to takeover, then starter.
    roles = [tl.role_of(tl.lock_roles(abbr, sp['m'], sp['s']), pid) for sp in active]
    bench = bool(roles) and all(role == S.ROLE_BENCH for role in roles)
    def minority(event_k):
        prior = tl.prior(abbr, pid, event_k)[-5:]
        # Fewer than three appearances cannot establish a role.
        return len(prior) >= 3 and not S.started_majority([a[2] for a in prior])
    if bench_definition == "starter_minority_last5":
        bench = bool(first) and all(minority(sp["s"]) for sp in first)
    x = [pool, multi, pool * bench, multi * bench]
    if returning:
        ret = [sp for sp in tl.spells[abbr] if sp['e'] == k-1 and sp['e']-sp['s']+1 >= 3
               and g['players'].get(sp['m'], {}).get('status') == 'played']
        # Conservative interaction coding: baseline + bench only; role-specific coding is ambiguous.
        rp = sum(avg(sp) for sp in ret)
        rbench = bool(ret) and all(tl.role_of(tl.lock_roles(abbr, sp['m'], sp['s']), pid) == S.ROLE_BENCH for sp in ret)
        if bench_definition == "starter_minority_last5":
            rbench = bool(ret) and all(minority(sp["e"] + 1) for sp in ret)
        x += [rp, rp * rbench]
    return x


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--bench-definition', choices=('legacy', 'starter_minority_last5'), default='legacy')
    args = parser.parse_args()
    games, tl = S.build_timeline(S.in_dev)
    rows, exclusions = S.build_rows(tl)
    edges = S.make_folds([d for d, _ in games])
    # Existing local research cache, constructed by residual.py from the dev cutoff.
    with (R.ROOT / '.scratch/m3_study/m2_corpus.pkl').open('rb') as f:
        corpus = pickle.load(f)['dev']
    if any(not S.in_dev(date.fromisoformat(r['day'])) for r in corpus):
        raise ValueError('non-dev corpus row')
    idx = R.corpus_index(corpus)
    rng = np.random.default_rng(S.SEED)
    ret = return_rows(tl, rows)
    cells = []
    for role in ('前接手人', '原正選', '板凳'):
        for phase in ('1', '2-3', '4+'):
            sub = [r for r in ret if r['keys'][0][1:] == (role, phase)]
            joined = []
            for r in sub:
                c = idx.get((r['eid'], r['pid']))
                if c:
                    joined.append({**r, 'res_m2': r['min'] - R.predict(c)[0]})
            cell = {'role': role, 'phase': phase, 'rows_total': len(sub), 'rows_joined': len(joined)}
            if joined:
                cell['minutes'] = R.summarize(joined, 'res_m2', rng, edges)
            for stat, code in [('pts','PTS'), ('reb','REB'), ('ast','AST'), ('fg3m','FG3M')]:
                rated = []
                for r in sub:
                    rate = R.s_per_minute(tl, r, code)
                    if rate is not None:
                        rated.append({**r, 'S_'+stat: rate})
                if rated:
                    cell[stat] = rate_summary(rated, stat, edges, rng)
            cells.append(cell)
    returning = any(v.get('candidate', False) for c in cells for v in c.values() if isinstance(v, dict))
    # Save rev 5 before any model fitting.
    result_dir = HERE / 'results'; result_dir.mkdir(exist_ok=True)
    (result_dir / 'return_residual.json').write_text(json.dumps({'cells': cells, 'returning_candidate': returning}, ensure_ascii=False, indent=2, default=str)+'\n')
    lines = ['# 修訂 5：復出隊友殘差（dev）', '', '沿用研究配對；每分鐘殘差為分鐘加權；CI 按日 bootstrap 2,000、seed 20261203。', '', '|角色|階段|指標|場次|段|日|殘差|95% CI|同向 fold|候選|', '|---|---|---|---:|---:|---:|---:|---|---:|---|']
    for c in cells:
        for stat in ('minutes','pts','reb','ast','fg3m'):
            v = c.get(stat)
            if v:
                lines.append(f"|{c['role']}|{c['phase']}|{stat}|{v['player_games']}|{v['spells']}|{v['days']}|{v['mean']:.4f}|{v['ci']}|{v['folds_same_dir']}|{v['candidate']}|")
    (result_dir / 'return_residual.md').write_text('\n'.join(lines)+'\n')
    # All eligible corpus players, not only matched study cells.
    games_by_key = {(g['eid'], pid): (abbr, g) for abbr, gs in tl.teams.items() for g in gs for pid in g['players']}
    fitrows = []
    for key, c in idx.items():
        if key not in games_by_key:
            continue
        abbr, g = games_by_key[key]
        fitrows.append({'day': g['day'], 'y': c['y'], 'm2': R.predict(c)[0], 'x': features(tl, abbr, g, c['pid'], returning, args.bench_definition)})
    predicted, coefs = forward_fit(fitrows, edges)
    rng = np.random.default_rng(SEED)
    res = {'returning_candidate': returning, 'fold_edges': [str(x) for x in edges], 'folds': coefs,
           'all': metrics(predicted, rng), 'affected': metrics([r for r in predicted if any(r['x'])], rng),
           'ms2': {'n': 0, 'ci': None, 'status': 'unavailable: no dev ledger production legs'},
           'verdict': 'NOT EVALUABLE: historical Out is a proxy; no dev market ledger legs',
           'limitations': ['First fold has no prior season training and is excluded.', 'Box-score DNP/unlisted is not 21:00 Out; unlisted uses future return.', 'M2 was fit on all dev.', 'No spec for coefficient estimator or role interaction encoding; OLS without intercept, bench interaction assumed.']}
    (HERE/'coef_m3.json').write_text(json.dumps({'diagnostic_only': True, 'features': ['first_game_out_pool','multi_out','first_x_bench','multi_x_bench'] + (['returning_pool','returning_x_bench'] if returning else []), 'folds': coefs}, indent=2)+'\n')
    (result_dir/'fit_m3.json').write_text(json.dumps(res, indent=2, ensure_ascii=False)+'\n')
    (result_dir/'fit_m3.md').write_text('# 修訂 4：M3 dev 診斷\n\n**不能判決**：歷史缺陣係箱面代理而非 21:00 Out；dev 沒有市場 ledger 腿，MS2 無法計算。\n\n```json\n'+json.dumps(res,indent=2,ensure_ascii=False)+'\n```\n')
    print(json.dumps(res, ensure_ascii=False, default=str))

if __name__ == '__main__':
    main()
