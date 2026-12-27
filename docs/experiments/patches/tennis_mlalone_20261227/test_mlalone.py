import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


def engine(job=None):
    """同 Colab 一樣砌單檔程式再執行（唔行 __main__）。樹數名單縮細只為測試快。"""
    ns = {'__name__': 'alone_engine'}
    exec(compile(module(HERE / 'prep.py', 'alone_prep').script(job or dict(arms=['V', 'A'])), 'alone_engine', 'exec'), ns)
    ns['GRID'] = (3, 6)
    return ns


def table(ns, seed=0, days=50, per=40):
    import numpy as np
    import pandas as pd
    rng, n = np.random.default_rng(seed), days * per
    cols = sorted({c for leaves, raws in ns['DIMS'].values() for c in (*leaves, *raws)} | {'z_rating_surface', 'z_rating_overall', 'z_h2h_edge', 'z_rest_edge'})
    t = pd.DataFrame(rng.normal(size=(n, len(cols))), columns=cols)
    t.loc[rng.random(n) < .15, 'z_serve_first'] = np.nan                       # 缺資料
    t.loc[rng.random(n) < .1, 'z_form_edge'] = np.nan
    t.loc[rng.random(n) < .1, 'z_rating_rank_gap'] = np.nan
    skill = t.z_rating_overall.to_numpy() + .5 * t.z_form_edge.fillna(0).to_numpy()
    t = t.assign(match_id=np.arange(n), date=np.repeat(pd.date_range('2022-01-03', periods=days, freq='3D').strftime('%Y-%m-%d'), per),
                 tour=rng.choice(['ATP', 'WTA'], n), surface=rng.choice(['hard', 'clay'], n), tier=rng.choice(['CHALLENGER', 'ATP250'], n),
                 y=(rng.random(n) < 1 / (1 + np.exp(-skill))).astype(float), z_rating_model=.9 * skill + rng.normal(0, .3, n), z_h2h_n=rng.integers(0, 5, n))
    t.loc[n - 7:, 'y'] = np.nan                                                # 未有賽果
    return t


def predict_alone(ns, raw, with_b1=False):
    s = ns['setup'](ns['prepare'](raw))
    y, Z, diff, names = ns['alone_inputs'](raw, s, with_b1)
    first = int(s['day'].max() * .4) + 1
    rounds, val = ns['pick_rounds'](y, Z, diff, s['day'], first)
    return ns['alone'](y, Z, diff, s['folds'], rounds), (rounds, val), (Z, diff, names, s)


def test_alone_ignores_v2_direction(tmp_path):
    """將 z_rating_model 全部反號或者打亂：A 嘅預測逐位不變（V 就會變，證明真係擾動咗）。"""
    pytest.importorskip('lightgbm')
    import numpy as np
    ns = engine()
    raw = table(ns)
    base, sel, _ = predict_alone(ns, raw)
    assert np.isfinite(base).sum() > 500 and np.abs(base[np.isfinite(base)]).std() > .05    # 樹真係有分裂，唔係全部 0 先至「不變」
    for z in (-raw.z_rating_model, raw.z_rating_model.sample(frac=1, random_state=1).to_numpy()):
        again, sel2, _ = predict_alone(ns, raw.assign(z_rating_model=z))
        assert np.array_equal(base, again, equal_nan=True) and sel == sel2
    sums = []
    for i, z in enumerate((raw.z_rating_model, raw.z_rating_model.sample(frac=1, random_state=1).to_numpy())):
        folder = tmp_path / f'in{i}'
        folder.mkdir()
        raw.assign(z_rating_model=z).to_csv(folder / 'tennis.00.csv', index=False)
        ns['main_alone'](dict(arms=['V', 'A']), folder, tmp_path / f'out{i}.json')
        sums.append(json.loads((tmp_path / f'out{i}.json').read_text())['sums'])
    assert sums[0]['A'] == sums[1]['A'] and max(abs(a - b) for a, b in zip(sums[0]['V'], sums[1]['V'])) > .01


def test_antisymmetric_columns_and_rerun():
    pytest.importorskip('lightgbm')
    import numpy as np
    ns = engine()
    raw = table(ns, seed=3)
    z, _, (Z, diff, names, s) = predict_alone(ns, raw)
    z2, _, _ = predict_alone(ns, raw)
    assert np.array_equal(z, z2, equal_nan=True)                                # 重跑一模一樣
    flags = dict(zip(names, diff))
    assert [c for c, d in flags.items() if not d] == ns['CONTEXT']             # 賽事條件唔係差值，唔反號
    assert not {'b1', 'b2', 'z_rating_model', 'z_h2h_n', 'm_serve'} & set(names) and set(ns['SERVE']) <= set(names)
    assert names[:len(s['cols'])] == s['cols']                                  # -11 樹嘅欄全部喺度
    assert not np.isnan(Z[:, [names.index(c) for c in (*s['fill'], 'z_serve_edge')]]).any()
    assert np.isnan(Z[:, names.index('z_rating_rank_gap')]).any()
    assert np.isnan(Z[:, names.index('z_serve_first')]).any()                   # 原始資料缺就留空
    tr = np.isfinite(s['y']) & (s['day'] < 30)
    m = ns['booster'](s['y'], Z, diff, tr, 6)
    assert np.array_equal(ns['odd'](m, ns['mirror'](Z, diff), diff), -ns['odd'](m, Z, diff))
    _, _, (Zs, ds, ns_names, _) = predict_alone(ns, raw, with_b1=True)
    assert ns_names[-1] == 'b1' and ds[-1] and np.array_equal(Zs[:, -1], raw.z_rating_model.to_numpy())


def test_tree_count_only_from_earliest_segment():
    pytest.importorskip('lightgbm')
    import numpy as np
    ns = engine()
    raw = table(ns, seed=5)
    _, sel, (_, _, _, s) = predict_alone(ns, raw)
    first = int(s['day'].max() * .4) + 1
    late = ns['START_DAY'] > ns['START_DAY'][s['day'] >= first].min() - np.timedelta64(14, 'D')
    _, sel2, _ = predict_alone(ns, raw.assign(y=np.where(late, 1 - raw.y, raw.y)))    # 之後嘅賽果全部掉轉，揀法唔變
    assert sel == sel2 and sel[0] in ns['GRID']


def test_selection_split_fourteen_day_boundary():
    import numpy as np
    ns = engine()
    ns['START_DAY'] = np.arange(np.datetime64('2025-01-01'), np.datetime64('2025-04-11'))
    day = np.arange(100)
    y = np.ones(100)
    y[70] = np.nan
    tr, va = ns['selection_split'](y, day, 100 - 1)
    assert not (tr | va)[86:].any()  # 首個計分日 99，只可用到第 85 日
    assert va[85] and not va[86] and not (tr | va)[70]
    vfirst = np.flatnonzero(va)[0]
    assert tr[vfirst - 14] and not tr[vfirst - 13]
    assert all(np.array_equal(a, b) for a, b in zip((tr, va), ns['selection_split'](y, day, 99)))


# ---------- 判決 ----------

def docs(delta, noise=.05, k=40, n=10):
    """每日總和 = 底 ＋ 差值 ＋ 交替正負嘅噪音（每段剛好抵銷，實現差值 = 設定差值）；M／A／S 噪音唔同，兩兩差值都有標準誤。"""
    days, part = list(range(k)), [d * 4 // k for d in range(k)]
    amp = dict(V=0, M=1, A=-1, S=2)
    sums = {a: [6.5 + n * delta.get(a, 0.) + amp[a] * noise * (1 if i % 2 else -1) for i in days] for a in 'VMAS'}
    rep = dict(loss=.65, auc=.7, groups=dict(ATP=dict(n=5, loss=.6)), calib=[dict(bin=5, p=.55, y=.56)])
    common = dict(wiring_base_loss_6fold=0.6419944689441873, days=days, n=[n] * k, part=part, columns=dict(M=['c']))
    a = dict(common, job=dict(arms=['V', 'M', 'A']), sums={x: sums[x] for x in 'VMA'}, rounds=dict(A=300), report={x: rep for x in 'VMA'})
    s = dict(common, job=dict(arms=['V', 'S']), sums={x: sums[x] for x in 'VS'}, rounds=dict(S=600), report={x: rep for x in 'VS'})
    ref = dict(job=dict(part='main', drop=[]), columns=['c'], rows=n * k, base_loss=.65, primary=dict(delta=(sum(sums['M']) - sum(sums['V'])) / (n * k)))
    return a, s, ref


def write(tmp_path, *xs):
    out = []
    for i, x in enumerate(xs):
        p = tmp_path / f'{i}.json'
        p.write_text(json.dumps(x))
        out.append(str(p))
    return out


@pytest.mark.parametrize('delta,noise,best', [
    (dict(M=-.01, A=-.012, S=-.03), .05, 'S'),           # v2 做輸入最好
    (dict(M=-.01, A=-.03, S=-.02), .05, 'A'),            # 單獨用最好（S−M 過但 S 唔好過 A）
    (dict(M=-.01, A=-.0098, S=-.01), .01, 'A'),          # 分唔開、A 不劣（A−M +0.0002，上界約 +0.0008）
    (dict(M=-.01, A=-.0098, S=-.01), .05, 'M'),          # 分唔開、但 A−M 上界約 +0.0033 超過 +0.0010
    (dict(M=-.01, A=-.002, S=-.01), .05, 'M'),           # A 明顯差過 M（S−M 跨零都唔救到 A）
])
def test_verdict_branches_and_rerun(tmp_path, delta, noise, best):
    j = module(HERE / 'judge.py', 'alone_judge')
    a, s, ref = docs(delta, noise)
    paths = write(tmp_path, a, s)
    v = j.judge(paths, ref)
    assert v['best'] == best and j.judge(paths, ref)['best'] == best


def test_judge_refuses_bad_inputs(tmp_path):
    j = module(HERE / 'judge.py', 'alone_judge_bad')
    a, s, ref = docs(dict(M=-.01, A=-.03, S=-.02))
    assert j.judge(write(tmp_path, a, s), ref)['best'] == 'A'                   # 正常資料唔會被誤拒
    bad = [
        [a],                                                                     # 缺 S
        [a, s, s],                                                               # 重複
        [a, dict(s, sums=dict(s['sums'], V=[x + 1e-6 for x in s['sums']['V']]))],  # 兩張單嘅 V 唔一樣
        [a, dict(s, days=[d + 1 for d in s['days']])],                           # 唔同開始日
        [dict(a, wiring_base_loss_6fold=.64), s],                                # 接線唔過
        [a, dict(s, rounds=dict(S=500))],
        [a, dict(s, sums=dict(s['sums'], S=s['sums']['S'][:-1]))],                                        # 樹數唔喺名單
    ]
    for case in bad:
        with pytest.raises(SystemExit):
            j.judge(write(tmp_path, *case), ref)
    with pytest.raises(SystemExit):
        j.judge(write(tmp_path, a, s), dict(ref, primary=dict(delta=ref['primary']['delta'] + 1e-6)))   # M 同 -11 唔一致
    with pytest.raises(SystemExit):
        j.judge(write(tmp_path, a, s), dict(ref, rows=ref['rows'] - 1))


@pytest.mark.parametrize('delta,expected,best', [(dict(M=-.01, A=-.012, S=-.03), 'confirm', 'S'), (dict(M=-.01, A=-.03, S=-.02), 'confirm', 'A'), (dict(M=-.01, A=-.002, S=-.01), 'drop', 'M')])
def test_verdict_line_and_archived_copy(tmp_path, capsys, delta, expected, best):
    j = module(HERE / 'judge.py', 'alone_judge_line')
    nextsteps = module(ROOT / '.agents/scripts/colab_next_steps.py', 'alone_nextsteps')
    a, s, ref = docs(delta)
    paths = write(tmp_path, a, s, ref)
    j.main([*paths[:2], f'--ref={paths[2]}'])
    out = capsys.readouterr().out
    assert f'按規則選用：{best}' in out and nextsteps.verdict(out) == expected
    assert 'se=' in out
    shutil.copy(HERE / 'judge.py', tmp_path / 'judge.py')                       # 封存資料夾單獨執行：經 WC_REPO_ROOT 搵共用檔
    p = subprocess.run([sys.executable, str(tmp_path / 'judge.py'), *paths[:2], f'--ref={paths[2]}'], env=dict(os.environ, WC_REPO_ROOT=str(ROOT)), capture_output=True, text=True)
    assert p.returncode == 0 and nextsteps.verdict(p.stdout) == expected, p.stderr


def test_prep_script_reuses_minus11_and_queue_format():
    prep = module(HERE / 'prep.py', 'alone_prep_text')
    text = prep.script(prep.JOBS['a'])
    compile(text, 'a', 'exec')
    assert text.count('def setup(') == 1 and text.count('def trees(') == 1 and 'JOB_ALONE = json.loads' in text and 'JOB_TREE = json.loads' not in text
    assert set(prep.JOBS['a']['arms']) | set(prep.JOBS['s']['arms']) == {'V', 'M', 'A', 'S'}
    src = (HERE / 'prep.py').read_text()
    assert '--job-json' in src and 'shlex.quote' in src and 'timeout=14000' in src


def test_verdict_explains_selection_and_lowest_mean(tmp_path, capsys):
    j = module(HERE / 'judge.py', 'alone_judge_explanation')
    a, s, ref = docs(dict(M=-.01, A=-.0107, S=-.0116), noise=.03)
    paths = write(tmp_path, a, s, ref)
    v = j.judge(paths[:2], ref)
    assert v['best'] == 'M' and v['good']['S-M'] and v['st']['S-A']['hi'] >= 0
    j.main([*paths[:2], f'--ref={paths[2]}'])
    out = capsys.readouterr().out
    assert 'S−M 過關' in out and 'S−A' in out and '不劣' in out
    assert '最低平均 log-loss：S' in out and '按規則選用：M' in out
    assert '單獨用同 v2 做輸入都未證實' not in out


def test_noninferiority_selection_is_not_claimed_lowest(tmp_path, capsys):
    j = module(HERE / 'judge.py', 'alone_judge_noninferiority')
    a, s, ref = docs(dict(M=-.01, A=-.0098, S=-.01), noise=.01)
    paths = write(tmp_path, a, s, ref)
    j.main([*paths[:2], f'--ref={paths[2]}'])
    out = capsys.readouterr().out
    assert '最低平均 log-loss：M' in out and '按規則選用：A' in out
