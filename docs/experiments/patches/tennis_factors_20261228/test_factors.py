import importlib.util
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def engine(job=None):
    ns = {'__name__': 'factor_engine'}
    prep = module(HERE / 'prep.py', 'factor_prep_exec')
    exec(compile(prep.script(job or dict(arms=['V', 'A'], rounds=3, phase=1, extra_groups=[])), 'factor_engine', 'exec'), ns)
    ns['GRID'] = (3, 6)
    return ns


def synth_table(ns, seed=0, days=50, per=40, with_ext=False):
    import numpy as np
    import pandas as pd
    rng, n = np.random.default_rng(seed), days * per
    cols = sorted({c for leaves, raws in ns['DIMS'].values() for c in (*leaves, *raws)} | {'z_rating_surface', 'z_rating_overall', 'z_h2h_edge', 'z_rest_edge'})
    t = pd.DataFrame(rng.normal(size=(n, len(cols))), columns=cols)
    t.loc[rng.random(n) < .15, 'z_serve_first'] = np.nan
    t.loc[rng.random(n) < .10, 'z_form_edge'] = np.nan
    t.loc[rng.random(n) < .10, 'z_rating_rank_gap'] = np.nan
    t.loc[rng.random(n) < .20, 'z_pressure_tiebreak'] = np.nan
    t.loc[rng.random(n) < .90, 'z_h2h_edge'] = 0.0
    skill = t.z_rating_overall.to_numpy() + .5 * t.z_form_edge.fillna(0).to_numpy()
    t = t.assign(
        match_id=np.arange(n),
        date=np.repeat(pd.date_range('2022-01-03', periods=days, freq='3D').strftime('%Y-%m-%d'), per),
        tour=rng.choice(['ATP', 'WTA'], n),
        surface=rng.choice(['hard', 'clay'], n),
        tier=rng.choice(['CHALLENGER', 'ATP250'], n),
        y=(rng.random(n) < 1 / (1 + np.exp(-skill))).astype(float),
        z_rating_model=.9 * skill + rng.normal(0, .3, n),
        z_h2h_n=rng.integers(0, 5, n),
    )
    t.loc[n - 7:, 'y'] = np.nan
    if with_ext:
        for grp, ecols in ns['EXTRA_COLS'].items():
            for c in ecols:
                t[c] = rng.normal(size=n)
                t.loc[rng.random(n) < .15, c] = np.nan
    return t


# ---------- prep ----------

def test_prep_reuses_upstream_and_splits_by_rounds():
    prep = module(HERE / 'prep.py', 'factor_prep')
    text = prep.script(dict(arms=['V', 'A', 'drop_serve'], rounds=300, phase=1, extra_groups=[]))
    compile(text, 'factor_job', 'exec')
    assert text.count('def setup(') == 1
    assert text.count('def alone_inputs(') == 1
    assert 'JOB_FACTOR = json.loads' in text
    assert 'JOB_ALONE = json.loads' not in text
    assert 'JOB_TREE = json.loads' not in text

    jobs_300 = prep.plan_jobs(prep.PHASE1_ARMS, 300)
    assert jobs_300[0]['arms'][:2] == ['V', 'A']
    assert sorted(a for j in jobs_300 for a in j['arms'][1:]) == sorted(('A', *prep.PHASE1_ARMS))

    jobs_1200 = prep.plan_jobs(prep.PHASE1_ARMS, 1200)
    assert len(jobs_1200) == 1 + len(prep.PHASE1_ARMS)
    assert all(j['arms'][0] == 'V' for j in jobs_1200)
    assert jobs_1200[0]['arms'] == ['V', 'A']


# ---------- remote ----------

def test_factor_columns_ownership_and_no_v2():
    ns = engine()
    raw = synth_table(ns, seed=1, with_ext=True)
    s = ns['setup'](ns['prepare'](raw))
    _, _, _, names_a, rem_a, add_a = ns['factor_inputs'](raw, s, 'A')
    assert len(names_a) == 28 and not rem_a and not add_a

    # 共用欄保留規則（對齊 EXP-20261226-11）
    _, _, _, n_rat, r_rat, _ = ns['factor_inputs'](raw, s, 'drop_rating')
    assert 'z_rating_rank_gap' in n_rat and 'z_rating_n' in n_rat
    assert set(r_rat) == {'m_rating', 'z_rating_overall', 'z_rating_surface', 'z_rating_has_rank'}

    _, _, _, n_srv, r_srv, _ = ns['factor_inputs'](raw, s, 'drop_serve')
    assert set(r_srv) == {'z_serve_edge', 'z_serve_first', 'z_serve_second', 'z_serve_return', 'z_serve_ace'}
    assert len(n_srv) == 23

    _, _, _, n_rnd, r_rnd, _ = ns['factor_inputs'](raw, s, 'drop_round')
    assert 'z_rating_n' in n_rnd and 'z_form_n90' in n_rnd and set(r_rnd) == {'m_round', 'z_round_edge'}

    _, Z_h2h, d_h2h, n_h2h, _, a_h2h = ns['factor_inputs'](raw, s, 'add_h2h')
    assert a_h2h == ['z_h2h_edge'] and 'z_h2h_n' not in n_h2h and d_h2h[-1]

    _, Z_pr, d_pr, n_pr, _, a_pr = ns['factor_inputs'](raw, s, 'add_pressure')
    assert len(a_pr) == 5 and all(d_pr[-5:]) and not {'b1', 'b2', 'z_rating_model'} & set(n_pr)
    import numpy as np
    for c in ns['BASE_PRESSURE_FILL']:
        assert not np.isnan(Z_pr[:, n_pr.index(c)]).any()
    assert np.isnan(Z_pr[:, n_pr.index('z_pressure_tiebreak')]).any()

    for grp in ('switch', 'fatigue', 'extra'):
        _, Z_ex, d_ex, n_ex, _, a_ex = ns['factor_inputs'](raw, s, f'add_{grp}')
        assert a_ex == ns['EXTRA_COLS'][grp]
        assert all(d_ex[-len(a_ex):]) and not {'b1', 'b2', 'z_rating_model'} & set(n_ex)
        assert np.isnan(Z_ex[:, -len(a_ex):]).any()


def test_factors_ignore_v2_and_run_end_to_end(tmp_path):
    pytest.importorskip('lightgbm')
    import numpy as np
    ns = engine()
    raw = synth_table(ns, seed=2)
    base_dir = tmp_path / 'in'
    base_dir.mkdir()
    job = dict(arms=['V', 'A', 'drop_serve', 'add_h2h', 'add_pressure'], rounds=3, phase=1, extra_groups=[])
    results = []
    for i, z in enumerate((raw.z_rating_model, raw.z_rating_model.sample(frac=1, random_state=1).to_numpy())):
        raw.assign(z_rating_model=z).to_csv(base_dir / 'tennis.00.csv', index=False)
        out = tmp_path / f'out{i}.json'
        ns['main_factors'](job, base_dir, out)
        results.append(json.loads(out.read_text(encoding='utf-8')))
    for arm in ('A', 'drop_serve', 'add_h2h', 'add_pressure'):
        assert results[0]['sums'][arm] == results[1]['sums'][arm]
    assert max(abs(a - b) for a, b in zip(results[0]['sums']['V'], results[1]['sums']['V'])) > .01
    assert np.isfinite(results[0]['wiring_base_loss_6fold'])


def test_load_tables_checks_sidecar_alignment(tmp_path):
    ns = engine()
    raw = synth_table(ns, seed=4, with_ext=True)
    raw.drop(columns=[c for e in ns['EXTRA_COLS'].values() for c in e]).to_csv(tmp_path / 'tennis.00.csv', index=False)
    ext_cols = ['match_id', 'date', 'tour', *ns['EXTRA_COLS']['switch']]
    raw[ext_cols].to_csv(tmp_path / 'tennis_ext.0.csv', index=False)
    merged = ns['load_tables'](tmp_path, ['switch'])
    assert set(ns['EXTRA_COLS']['switch']) <= set(merged.columns)
    bad = raw[ext_cols].copy()
    bad.loc[0, 'match_id'] = 999999
    bad.to_csv(tmp_path / 'tennis_ext.0.csv', index=False)
    with pytest.raises(ValueError):
        ns['load_tables'](tmp_path, ['switch'])


# ---------- judge ----------

def make_docs(deltas, *, phase=1, extra_groups=(), noise=.02, k=40, n=10, rounds=300):
    j = module(HERE / 'judge.py', 'factor_judge_mk')
    family, _ = j.expected_family(phase, extra_groups)
    days, part = list(range(k)), [d * 4 // k for d in range(k)]
    all_arms = ('V', 'A', *family)
    sums = {}
    for idx, a in enumerate(all_arms):
        amp = 0.0 if a == 'V' else (0.2 if a == 'A' else (0.2 + 0.05 * ((idx % 3) + 1)))
        sums[a] = [6.5 + n * deltas.get(a, 0.0) + amp * noise * (1 if i % 2 else -1) for i in days]
    rep = dict(loss=.65, auc=.7, groups=dict(ATP=dict(n=5, loss=.6)), calib=[dict(bin=5, p=.55, y=.56)])
    common = dict(
        wiring_base_loss_6fold=j.BASE_6FOLD,
        days=days, n=[n] * k, part=part, rounds=rounds,
        columns=dict(M=['c'], A={'c': True}),
    )
    mid = len(family) // 2
    d0 = dict(common, job=dict(arms=['V', 'A', *family[:mid]]), sums={x: sums[x] for x in ('V', 'A', *family[:mid])}, report={x: rep for x in ('V', 'A', *family[:mid])})
    d1 = dict(common, job=dict(arms=['V', *family[mid:]]), sums={x: sums[x] for x in ('V', *family[mid:])}, report={x: rep for x in ('V', *family[mid:])})
    ref = dict(days=days, n=[n] * k, part=part, rounds=dict(A=rounds), columns=dict(A={'c': True}), sums=dict(V=sums['V'], A=sums['A']))
    return d0, d1, ref


def write_docs(tmp_path, *xs):
    out = []
    for i, x in enumerate(xs):
        p = tmp_path / f'{i}.json'
        p.write_text(json.dumps(x))
        out.append(str(p))
    return out


def test_judge_unified_sign_holm_and_verdict(tmp_path, capsys):
    j = module(HERE / 'judge.py', 'factor_judge')
    nextsteps = module(ROOT / '.agents/scripts/colab_next_steps.py', 'factor_nextsteps')
    # drop_serve 有幫助 => loss(drop_serve) 較高 (+0.02)，所以 A - drop_serve = -0.02
    # add_pressure 有幫助 => loss(add_pressure) 較低 (-0.02)，所以 add_pressure - A = -0.02
    d0, d1, ref = make_docs(dict(A=0.0, drop_serve=0.02, add_pressure=-0.02))
    paths = write_docs(tmp_path, d0, d1, ref)
    v = j.judge(paths[:2], ref)
    assert len(v['family']) == 8
    assert v['st']['drop_serve']['delta'] < 0 and v['good']['drop_serve']
    assert v['st']['add_pressure']['delta'] < 0 and v['good']['add_pressure']
    assert v['new_good'] == ['add_pressure'] and v['keep_good'] == ['drop_serve']

    j.main([*paths[:2], f'--ref={paths[2]}'])
    out = capsys.readouterr().out
    assert '家族分母 8' in out and nextsteps.verdict(out) == 'confirm'

    shutil.copy(HERE / 'judge.py', tmp_path / 'judge.py')
    p = subprocess.run([sys.executable, str(tmp_path / 'judge.py'), *paths[:2], f'--ref={paths[2]}'],
                       env=dict(os.environ, WC_REPO_ROOT=str(ROOT)), capture_output=True, text=True)
    assert p.returncode == 0 and nextsteps.verdict(p.stdout) == 'confirm', p.stderr


def test_judge_phase2_and_fail_verdict(tmp_path, capsys):
    j = module(HERE / 'judge.py', 'factor_judge_p2')
    nextsteps = module(ROOT / '.agents/scripts/colab_next_steps.py', 'factor_nextsteps_p2')
    d0, d1, ref = make_docs(dict(A=0.0, drop_rating=0.03), phase=2, extra_groups=('switch', 'fatigue', 'extra'))
    paths = write_docs(tmp_path, d0, d1, ref)
    v = j.judge(paths[:2], ref, phase=2, extra_groups=('switch', 'fatigue', 'extra'))
    assert len(v['family']) == 11 and v['keep_good'] == ['drop_rating'] and not v['new_good']
    j.main([*paths[:2], f'--ref={paths[2]}', '--phase=2', '--extra-groups=switch,fatigue,extra'])
    out = capsys.readouterr().out
    assert '家族分母 11' in out and nextsteps.verdict(out) == 'drop'


def test_judge_refuses_bad_inputs(tmp_path):
    j = module(HERE / 'judge.py', 'factor_judge_bad')
    d0, d1, ref = make_docs(dict(A=0.0))
    bad = [
        ([d0], ref),
        ([dict(d0, wiring_base_loss_6fold=.64), d1], ref),
        ([d0, dict(d1, rounds=600)], ref),
        ([d0, dict(d1, sums=dict(d1['sums'], V=[x + 1e-6 for x in d1['sums']['V']]))], ref),
        ([d0, d1], dict(ref, sums=dict(ref['sums'], A=[x + 1e-6 for x in ref['sums']['A']]))),
        ([d0, d1], dict(ref, columns=dict(A={'other': True}))),
    ]
    for docs_case, ref_case in bad:
        with pytest.raises(SystemExit):
            j.judge(write_docs(tmp_path, *docs_case), ref_case)


# ---------- 主體方向同 tennis2 重播一致（I467） ----------

# (行號, canonical_event_key, provider_match_id, player_id, opponent_id, won)
ORIENT_CASES = {
    # 行號細嗰行 player_id 字串都細（'10' < '9'）
    'row_order_same': [(11, None, 'm1-winner', '10', '9', 1), (12, None, 'm1-loser', '9', '10', 0)],
    # 行號細嗰行 player_id 字串反而大；數字次序會同行號一樣，所以順便驗字串比較
    'row_order_opposite': [(11, None, 'm1-winner', '9', '10', 1), (12, None, 'm1-loser', '10', '9', 0)],
    # 行 canonical_event_key 共用欄嗰條配對路，次序相反
    'shared_canonical_key': [(11, 'ck-1', 'x-7', '9', '10', 0), (12, 'ck-1', 'y-8', '10', '9', 1)],
}


@pytest.mark.parametrize('case', sorted(ORIENT_CASES))
def test_pair_orientation_matches_replay(tmp_path, case):
    import hashlib
    import sqlite3
    ext = module(HERE / 'build_extra_table.py', 'factor_extra_orient')
    audit = module(HERE / 'audit_tennis_db.py', 'factor_audit_orient')
    import tennis_replay  # build_extra_table 已將 dimension_pair_20261224 放上 sys.path

    c = sqlite3.connect(tmp_path / 'm.db')
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE player_match_history (id INTEGER PRIMARY KEY, source_provider TEXT, canonical_event_key TEXT,
                 provider_match_id TEXT, match_date TEXT, tour TEXT, player_id TEXT, opponent_id TEXT, won INTEGER, history_status TEXT)""")
    c.executemany('INSERT INTO player_match_history VALUES (?,?,?,?,?,?,?,?,?,?)',
                  [(i, 'jeff_sackmann', ck, ref, '2024-05-01', 'ATP', pid, opp, won, 'ACTIVE')
                   for i, ck, ref, pid, opp, won in ORIENT_CASES[case]])

    pairs, _ = tennis_replay.paired([dict(r) for r in c.execute('SELECT * FROM player_match_history')])
    assert len(pairs) == 1
    a, b = pairs[0]
    mid = min(a['id'], b['id'])
    if hashlib.sha256(str(mid).encode()).digest()[0] & 1:
        a, b = b, a
    expect = (a['id'], b['id'], a['won'])

    p, q = ext.find_pair(c, mid)
    assert (p['id'], q['id'], p['won']) == expect
    p, q = audit.pair_for_match_id(c, mid)
    assert (p['id'], q['id'], p['won']) == expect


# ---------- build_extra_table pure logic ----------

def test_extra_facts_and_antisymmetry():
    ext = module(HERE / 'build_extra_table.py', 'factor_extra')
    recent = [
        dict(match_date='2024-05-10', surface='clay', service_games_played=10, deciding_set_won=1),
        dict(match_date='2024-05-05', surface='clay', service_games_played=12, deciding_set_won=None),
        dict(match_date='2024-04-20', surface='hard', service_games_played=9, deciding_set_won=0),
    ]
    strict = [
        dict(double_fault_count=2, service_games_played=10, hold_rate=.8, break_rate=.2,
             break_points_converted=3, break_points_chances=6, deciding_set_won=1, lost_first_set=1, comeback_after_losing_first_set=1)
        for _ in range(5)
    ]
    a = ext.extra_facts(strict, recent, 'hard', '2024-05-15', 1000)
    b = ext.extra_facts([], [], 'hard', '2024-05-15', 500)
    assert a['z_switch_diff'] == 1.0
    assert a['z_switch_surface_streak'] == 0.0
    assert math.isclose(a['z_switch_n30_surface'], math.log1p(1))
    assert math.isclose(a['z_fatigue_days_gap'], math.log1p(5))
    assert math.isclose(a['z_fatigue_m30'], math.log1p(3))
    assert math.isclose(a['z_fatigue_svg30'], math.log1p(31))
    assert math.isclose(a['z_extra_bp_conv'], 0.5)
    assert b['z_switch_diff'] is None and b['z_fatigue_days_gap'] is None and b['z_fatigue_svg30'] == 0.0

    # 反對稱：掉轉主體所有差值反號
    c = ext.extra_facts(strict, recent[:1], 'clay', '2024-05-15', 2000)
    d1 = ext.pair_extra(a, c)
    d2 = ext.pair_extra(c, a)
    for k in ext.ALL_NEW_COLS:
        if d1[k] is None:
            assert d2[k] is None
        else:
            assert math.isclose(d1[k], -d2[k], abs_tol=1e-12)
