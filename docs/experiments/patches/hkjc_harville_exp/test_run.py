import importlib.util
from pathlib import Path
import numpy as np

spec = importlib.util.spec_from_file_location('harville_experiment', Path(__file__).with_name('run.py'))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_uniform_and_standard_harville():
    x = np.array([-2., 0., 1., 3., 5.])
    assert np.allclose(mod.top3(x, 0., .2, 1.8), np.full(5, .6))
    p = np.exp(.15*x); p /= p.sum()
    assert np.allclose(mod.top3(x, .15, 1., 1.), mod.harville_top3(p))
    assert np.isclose(mod.top3(x, .15, .7, 1.5).sum(), 3.)


def test_fit_on_synthetic_races():
    rng = np.random.default_rng(42)
    races = []
    for _ in range(300):
        x = rng.normal(size=8)
        x -= x.mean()
        order = np.argsort(-(x * .3 + rng.gumbel(size=8)))[:3].tolist()
        races.append(dict(n=8, x=x, order=order))
    coefficients, beta, gamma2, gamma3 = mod.fit(races)
    assert np.isfinite(coefficients).all()
    assert 0 <= beta <= 5
    assert 0 <= gamma2 <= 2 and 0 <= gamma3 <= 2
