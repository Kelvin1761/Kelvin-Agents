import importlib.util
from pathlib import Path
import pytest

p = Path(__file__).with_name('simulate.py')
spec = importlib.util.spec_from_file_location('portfolio_sim', p)
sim = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sim)


def test_joint_analytical_and_invalid():
    assert sim.joint(.5,.5,0)['joint'] == .25
    assert sim.joint(.5,.5,.2)['fair_odds'] == pytest.approx(1/.3)
    assert sim.joint(.01,.99,.3) is None


def test_certain_win_and_loss():
    win = sim.simulate([[2],[2]],2,30,1,100,123)
    assert win['roi'] == [1,1,1]
    assert win['drawdown_u'] == [0,0,0]
    loss = sim.simulate([[0],[0]],2,365,1,100,123)
    assert loss['ruin_probability'] == 1
    assert loss['drawdown_u'] == [100,100,100]
    assert loss['losing_streak'] == [100,100,100]


def test_seed_and_cap_and_refund():
    days = [[20,.7],[0,0]]
    a = sim.simulate(days,2,30,.5,200,77)
    assert a == sim.simulate(days,2,30,.5,200,77)
    assert sim.simulate([[.7],[.7]],2,30,1,20,12,10)['roi'][1] == pytest.approx(-.3)
    assert sim.simulate([[20],[20]],2,30,1,20,12,10)['roi'][1] == pytest.approx(9)


def test_power_known_variance():
    result = sim.power([[0],[2]])
    assert result['0'] is None
    assert result['0.1'] == 1570
    assert result['-0.1'] == result['0.1']
