import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('handicap_analysis', Path(__file__).with_name('analyse.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def test_last_placed_is_strictly_before_and_within_365_days():
    runs = [dict(date='03/06/2024', pos='2', actual_wt='140', rating='50'),
            dict(date='01/06/2024', pos='3', actual_wt='130', rating='50'),
            dict(date='01/01/2024', pos='1', actual_wt='140', rating='50')]
    assert m.flag_a(runs, '2024-06-03', 122, 45) is True
    assert m.flag_a(runs, '2024-06-03', 123, 45) is False
    assert m.flag_a(runs, '2024-06-03', 122, 44) is False
    assert m.flag_a(runs, '2025-07-01', 122, 45) is None

def test_missing_latest_placed_rating_is_not_replaced_with_older_run():
    runs = [dict(date='01/06/2024', pos='2', actual_wt='130', rating=''),
            dict(date='01/01/2024', pos='1', actual_wt='140', rating='50')]
    assert m.flag_a(runs, '2024-06-03', 120, 50) is None

def test_day_bootstrap_uses_group_residual_difference():
    rows = [dict(date=f'2024-01-{i:02d}', flag=f, y=y, model=.2) for i in range(1, 8)
            for f, y in ((True, 1), (False, 0))]
    est, lo, hi, p = m.boot(rows, 'model')
    assert abs(est-1) < 1e-12
    assert abs(lo-1) < 1e-12 and abs(hi-1) < 1e-12
    assert p < .01
