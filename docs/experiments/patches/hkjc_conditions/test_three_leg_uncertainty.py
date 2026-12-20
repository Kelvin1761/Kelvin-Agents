from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0,str(Path(__file__).parent))
import three_leg_uncertainty as tool


def test_hit_counts_and_independence_are_separate():
    assert tool.moments([1,0,1]) == (2/3,1/3,0,0)
    assert tool.moments([0,0,0]) == (0,0,0,1)
    assert tool.moments([1,1,1]) == (1,1,1,0)
    assert tool.moments([.5,.5,.5]) == (.5,.25,.125,.125)
    for wrong in ([.4,.3],[.2,.3,1.1],[.4,.2,False],[.3,.2,float('nan')]):
        with pytest.raises(ValueError):
            tool.moments(wrong)


def test_never_join_across_a_missing_day_or_a_summer_break():
    days = [f'2022-05-0{i}' for i in range(1,7)]+['2022-09-01','2022-09-08']
    values = [0.,1.,np.nan,1.,0.,1.,0.,1.]
    result = tool.series(days,values)
    assert result['pairs']==4
    assert result['lag_one']==pytest.approx(-1.)
    assert tool.series(days,[1.]*8)['lag_one'] is None
    with pytest.raises(ValueError):
        tool.series(days[::-1],values)


def test_common_day_mask_required_for_every_measure(monkeypatch):
    monkeypatch.setattr(tool,'DRAWS',512)
    x = np.full((352,8),np.nan)
    x[:209,:] = -.375
    v = tool.intervals(x)
    assert v['1']==v['8']==[[-.375,-.375]]*8
    for bad in (np.inf, np.nan, 1.01):
        x[0,6] = bad
        with pytest.raises(ValueError):
            tool.intervals(x)
