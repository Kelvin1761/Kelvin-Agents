import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import exotic_probability as shared
import hkjc_exotic_probability as hkjc


def test_hkjc_compatibility_exports_same_functions():
    for name in ('fit_lambdas', 'ipf', 'joint', 'project_top3'):
        assert getattr(hkjc, name) is getattr(shared, name)


def test_top2_projection_and_marginals():
    win = np.array([.35, .25, .2, .12, .08])
    target = shared.project_top2(np.array([.60, .52, .40, .30, .18]), win)
    order, base = shared.joint(win, .8)
    p = shared.ipf(order, base, win, target)
    assert p.sum() == pytest.approx(1)
    assert np.bincount(order[:, 0], weights=p, minlength=5) == pytest.approx(win, abs=1e-9)
    assert np.bincount(order.ravel(), weights=np.repeat(p, 2), minlength=5) == pytest.approx(target, abs=1e-9)


def test_fourth_position_preserves_top_three_joint():
    win = np.array([.35, .25, .2, .12, .08])
    order, p = shared.joint(win, .8, .7)
    order4, p4 = shared.joint(win, .8, .7, .6)
    assert p4.sum() == pytest.approx(1)
    assert np.array_equal(order4[::2, :3], order)
    assert p4.reshape(-1, 2).sum(axis=1) == pytest.approx(p)


def test_fit_failure_is_not_hidden(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(shared, 'minimize_scalar', lambda *a, **kw: SimpleNamespace(success=False, message='failed'))
    with pytest.raises(RuntimeError, match='failed'):
        shared.fit_lambdas([{'x': np.log([.5, .3, .15, .05]), 'n': 4, 'order': [0, 1, 2, 3]}], 1, places=4)


def test_hkjc_baseline_twenty_seeded_fields():
    import subprocess
    import types

    root = Path(__file__).resolve().parents[4]
    source = subprocess.check_output(['git', 'show', 'HEAD~1:.agents/skills/shared_racing/scripts/hkjc_exotic_probability.py'], cwd=root, text=True)
    baseline = types.ModuleType('old_hkjc_exotic_probability')
    exec(compile(source, 'HEAD~1:hkjc_exotic_probability.py', 'exec'), baseline.__dict__)
    rng = np.random.default_rng(20261217)
    for case in range(20):
        n = 5 + case % 5
        win = rng.dirichlet(np.full(n, 2.0))
        raw_order, raw_joint = baseline.joint(win, .9, .85)
        raw = np.bincount(raw_order.ravel(), weights=np.repeat(raw_joint, 3), minlength=n)
        old_target = baseline.project_top3(raw, win)
        new_target = shared.project_top3(raw, win)
        np.testing.assert_allclose(new_target, old_target, rtol=0, atol=1e-12)
        old_order, old_base = baseline.joint(win, .81, .75)
        new_order, new_base = shared.joint(win, .81, .75)
        np.testing.assert_array_equal(new_order, old_order)
        np.testing.assert_allclose(new_base, old_base, rtol=0, atol=1e-12)
        np.testing.assert_allclose(shared.ipf(new_order, new_base, win, new_target),
                                   baseline.ipf(old_order, old_base, win, old_target),
                                   rtol=0, atol=1e-12)
