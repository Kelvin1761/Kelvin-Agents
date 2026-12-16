import numpy as np
import pytest
from run import ipf, joint, project_top3, score


def test_joint_and_ipf_marginals():
    f=np.array([.4,.3,.2,.1]); order, p=joint(f,.8,.7)
    target=project_top3(np.array([.9,.75,.7,.6]),f)
    adjusted=ipf(order,p,f,target)
    assert np.isclose(adjusted.sum(),1)
    assert np.allclose(np.bincount(order[:,0],weights=adjusted,minlength=4),f,atol=1e-8)
    assert np.allclose(np.bincount(order.ravel(),weights=np.repeat(adjusted,3),minlength=4),target,atol=1e-8)
    assert np.isfinite(score(order,adjusted,[0,1,2],4)[0]).all()


def test_uniform_probabilities():
    order,p=joint(np.ones(4)/4,1,1)
    assert p == pytest.approx(np.ones(24)/24)
    (q,tri,tce,brier), triggered=score(order,p,[0,1,2],4)
    assert not triggered
    assert q == pytest.approx(np.log(6))
    assert tri == pytest.approx(np.log(4))
    assert tce == pytest.approx(np.log(24))
    assert brier == pytest.approx(.25)


def test_projection_interior_and_floor():
    f=np.array([.4,.3,.2,.1]); order, p=joint(f,.8,.7)
    target=project_top3(np.array([0.,.9,.9,.9]),f)
    assert np.all(target >= f + 1e-4 - 1e-12)
    assert np.all(target <= 1 - 1e-4 + 1e-12)
    assert target.sum() == pytest.approx(3)
    p[0] = 0
    p /= p.sum()
    values, triggered = score(order,p,order[0],4)
    assert triggered
    assert np.isfinite(values).all()


def test_floor_normalizes_each_log_loss_market():
    order, p = joint(np.ones(4) / 4, 1, 1)
    p[0] = 0
    p /= p.sum()
    (q, tri, tce, brier), triggered = score(order, p, order[0], 4)
    assert triggered
    assert tce == pytest.approx(-np.log(1e-9 / (1 + 1e-9)))
    assert np.isfinite([q, tri, brier]).all()
