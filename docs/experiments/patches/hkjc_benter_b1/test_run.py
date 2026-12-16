import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location('benter_b1', Path(__file__).with_name('run.py'))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


@pytest.mark.parametrize('debut', [True, False])
def test_offset_reproduces_original_score(debut):
    weights = module.DEBUT_MATRIX_WEIGHTS if debut else module.MATRIX_WEIGHTS
    h = {'debut': debut, 'm': {k: 57.25 + i for i, k in enumerate(weights)}, 'raw': 62.1234}
    assert module.offset_error(h) < 1e-6


def test_sha_mismatch_fails_closed(tmp_path):
    path = tmp_path / 'base.jsonl'
    path.write_text('{"date":"2020-09-06","horses":[]}\n')
    with pytest.raises(ValueError, match='SHA256'):
        module.inspect(path)


def test_outside_dev_rejected(tmp_path):
    path = tmp_path / 'base.jsonl'
    path.write_text('{"date":"2025-09-01","horses":[]}\n')
    with pytest.raises(ValueError, match='dev window'):
        module.inspect(path)


def test_objective_gradient_and_simplex_fit():
    import sys
    import numpy as np
    from scipy.optimize._numdiff import approx_derivative
    sys.path.insert(0, str(Path(__file__).parent))
    import fit
    rows = []
    for day in range(1, 7):
        horses = []
        for i in range(4):
            horses.append({'n': i, 'pos': i+1, 'debut': i == 3, 'raw': 55+i,
                           'm': {k: 50+((i+1)*(j+day)%9) for j,k in enumerate(fit.DIMS)}})
        rows.append({'date':f'2021-01-{day:02d}', 'horses':horses})
    data=fit.build(rows)
    p=np.r_[fit.W0[fit.FREE], .1]
    analytical=fit.objective(p,data,.1)[1]
    numeric=approx_derivative(lambda x: fit.objective(x,data,.1)[0],p,method='3-point')
    assert np.allclose(analytical,numeric,atol=1e-6)
    opt,_=fit.fit(data,.1)
    assert np.all(opt[:-1]>=-1e-8)
    assert sum(opt[:-1]) == pytest.approx(fit.BUDGET,abs=1e-7)
    assert opt[-1]>0


def test_debut_unchanged_and_original_weights_reproduce_raw():
    import sys
    sys.path.insert(0,str(Path(__file__).parent))
    import fit
    hs=[{'n':i,'pos':i,'raw': 60+i,'debut':i==1,
         'm':{k: 40+i for k in fit.DIMS}} for i in range(1,5)]
    row={'horses':hs}
    assert [h['raw'] for h in fit.rescore(row,fit.W0)['horses']] == [h['raw'] for h in hs]
    changed=fit.W0.copy(); changed[fit.FREE[0]]+=.1; changed[fit.FREE[1]]-=.1
    assert fit.rescore(row,changed)['horses'][0]['raw']==hs[0]['raw']
