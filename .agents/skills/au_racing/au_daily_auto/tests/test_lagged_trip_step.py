import importlib.util
from datetime import date
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location('au_daily_schedule_lagtest', HERE / 'au_daily_schedule.py')
m = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = m
spec.loader.exec_module(m)


def test_failure_is_isolated(monkeypatch):
    class Log:
        def __init__(self): self.steps = []
        def step(self, *args, **kwargs): self.steps.append((args, kwargs))
    log = Log()
    def fail(*args, **kwargs):
        assert kwargs['timeout'] == 120
        raise TimeoutError('timed out')
    monkeypatch.setattr(m, 'run_cmd', fail)
    assert m.step_lagged_trip(log, date(2026, 12, 24)) is False
    assert log.steps[0][0] == ('lagged-trip', 'failed')


def test_missing_review_is_recorded_as_skipped(monkeypatch):
    steps = []
    log = type('Log', (), {'step': lambda self, *a, **k: steps.append(a)})()
    monkeypatch.setattr(m, 'run_cmd', lambda *a, **k: (0, '{"status": "skipped", "date": "2026-12-03"}'))
    assert m.step_lagged_trip(log, date(2026, 12, 24)) is True
    assert steps == [('lagged-trip', 'skipped')]
