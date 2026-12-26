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


def test_archived_judge_imports(tmp_path):
    shutil.copy(HERE / 'judge.py', tmp_path / 'judge.py')
    env = dict(os.environ, WC_REPO_ROOT=str(ROOT))
    p = subprocess.run([sys.executable, '-c', "import runpy,sys; runpy.run_path(sys.argv[1])", str(tmp_path / 'judge.py')], env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr


def test_wiring_and_reduced_baseline(tmp_path):
    j = module(HERE / 'judge.py', 'tree_judge')
    stat = dict(delta=-.1, lo=-.2, hi=-.01, p=.00001, parts=[-1]*4)
    r = dict(job=dict(part='main', drop=[]), base_loss=.65, columns=['a'], wiring_base_loss_6fold=.9,
             primary=stat, ship=stat, check=dict(same_as_walk_forward=0, python_vs_lightgbm=0),
             ablation={k: dict(stat, hi=1 if k == 'round' else -.01) for k in j.ARMS}, frozen={})
    n = dict(job=dict(part='null',drop=[]), base_loss=.65, columns=['a'], nulls={str(i): 0 for i in range(200)})
    def write(name, x):
        p = tmp_path / name; p.write_text(json.dumps(x)); return str(p)
    full = [write('main.json',r), write('null.json',n)]
    with pytest.raises(SystemExit): j.judge(full)
    r['wiring_base_loss_6fold'] = .6419944689441873
    full[0] = write('main.json',r)
    assert j.judge(full)['verdict'] == '等簡化版'
    q = dict(r, job=dict(part='main',drop=['round']), base_loss=.66)
    qn = dict(n, job=dict(part='null',drop=['round']), base_loss=.66)
    with pytest.raises(SystemExit): j.judge(full,[write('reduced.json',q),write('reduced_null.json',qn)])


def test_queue_command_and_verdict_labels():
    prep = (HERE / 'prep.py').read_text()
    assert '--job-json' in prep and 'shlex.quote' in prep
    nextsteps = module(ROOT / '.agents/scripts/colab_next_steps.py', 'nextsteps')
    assert nextsteps.verdict('判決：過關（全模型）') == 'confirm'
    assert nextsteps.verdict('判決：FAIL（放低）') == 'drop'


def test_real_verdict_output_classification(monkeypatch, capsys):
    j = module(HERE / 'judge.py', 'tree_judge_output')
    nextsteps = module(ROOT / '.agents/scripts/colab_next_steps.py', 'nextsteps_output')
    stat = dict(delta=-.1, lo=-.2, hi=-.01, p=.00001, parts=[-1] * 4)
    full = dict(primary=stat, ship=stat, ablation={k: stat for k in j.ARMS}, wiring_base_loss_6fold=j.BASE_6FOLD)
    for verdict, why, expected in [('過關：全模型', '', 'confirm'), ('過關：簡化版', '', 'confirm'),
                                   ('放低', '六條都拆唔出貢獻', 'drop'), ('等簡化版', '', 'read')]:
        monkeypatch.setattr(j, 'judge', lambda *args: dict(full=full, adj={k: .001 for k in ('primary', *j.ARMS)}, weak=[], verdict=verdict, why=why))
        j.main([])
        assert nextsteps.verdict(capsys.readouterr().out) == expected


def test_archived_judge_rejects_changed_dependency(tmp_path):
    dep = tmp_path / 'docs/experiments/patches/dim_confirm_20261226/judge.py'
    dep.parent.mkdir(parents=True)
    dep.write_text('def holm(p): return p\n')
    env = dict(os.environ, WC_REPO_ROOT=str(tmp_path))
    p = subprocess.run([sys.executable, str(HERE / 'judge.py')], env=env, capture_output=True, text=True)
    assert '依賴' in p.stderr


def test_serve_only_is_rejected_before_training(tmp_path):
    remote = module(HERE / 'remote.py', 'tree_remote')
    with pytest.raises(ValueError, match='發球'):
        remote.main_tree(dict(part='main', drop=list(remote.PARTS)), tmp_path, tmp_path / 'out.json')


def test_fold_fourteen_day_boundary_and_rerun():
    import numpy as np
    remote = module(HERE / 'remote.py', 'tree_remote_dates')
    remote.np = np
    remote.START_DAY = np.array(['2025-01-01', '2025-01-02', '2025-01-15'], dtype='datetime64[D]')
    day = np.array([0, 1, 2])
    first, folds = remote.daily_folds(day, np.ones(3, dtype=bool))
    assert first == 1
    assert folds[-1][0].tolist() == [True, False, False]
    assert np.array_equal(folds[-1][0], remote.daily_folds(day, np.ones(3, dtype=bool))[1][-1][0])


def test_missing_and_duplicate_nulls_refuse_judgment(tmp_path):
    j = module(HERE / 'judge.py', 'tree_judge_nulls')
    main = dict(job=dict(part='main', drop=[]), base_loss=.65, columns=['a'], wiring_base_loss_6fold=j.BASE_6FOLD)
    null = dict(job=dict(part='null', drop=[]), base_loss=.65, columns=['a'], nulls={str(i): 0 for i in range(200)})
    a, b = tmp_path / 'main.json', tmp_path / 'null.json'
    a.write_text(json.dumps(main)); b.write_text(json.dumps(null))
    assert j.load([a, b]) == j.load([a, b])
    with pytest.raises(SystemExit): j.load([a])
    with pytest.raises(SystemExit): j.load([a, b, b])
