from datetime import date, timedelta
from pathlib import Path
import importlib.util

spec = importlib.util.spec_from_file_location('au_tabicl', Path(__file__).with_name('run_tabicl.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_folds_are_strictly_forward_and_test_days_disjoint():
    days = [(date(2026, 8, 5) + timedelta(days=i)).isoformat() for i in range(130)]
    seen = set()
    for train, test in m.folds(days):
        assert max(train) < min(test)
        assert not seen.intersection(test)
        seen.update(test)


def test_future_days_do_not_change_previous_fold():
    days = [(date(2026, 8, 5) + timedelta(days=i)).isoformat() for i in range(102)]
    before = list(m.folds(days))
    after = list(m.folds(days + [(date(2026, 8, 5) + timedelta(days=i)).isoformat() for i in range(102, 130)]))
    # Only completed 14-day folds are invariant; a previously incomplete fold expands.
    assert before[:3] == after[:3]
