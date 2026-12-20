import pytest
from drop_stress import influence


def test_drawdown_and_leave_out_whole_cluster():
    rows = [('A','1','x',0.),('A','2','y',0.),('B','1','x',5.),('C','3','x',0.)]
    got = influence(rows)
    assert got['day_end_drawdown'] == 2 and got['longest_active_dates_without_win'] == 1
    assert got['influences']['horse']['best_n'] == 2
    assert got['without']['1'] == -1
    assert got['influences']['date']['without_best'] == -1
    with pytest.raises(ValueError):
        influence([('A','1','x',float('nan'))])
