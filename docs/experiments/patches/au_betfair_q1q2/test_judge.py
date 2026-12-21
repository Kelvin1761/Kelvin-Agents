"""Checks of Betfair price validation and tick ladder boundaries."""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location('au_betfair_judge', Path(__file__).with_name('judge.py'))
judge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(judge)


def test_tick_ladder_boundaries():
    ticks = judge.ladder()
    assert len(ticks) == 350
    assert ticks[2.02] - ticks[1.99] == 2
    assert ticks[10.5] - ticks[9.8] == 2
    assert ticks[1000.0] - ticks[990.0] == 1


def test_prices_require_finite_decimal_odds():
    assert judge.odds('2.1') == 2.1
    for value in (None, 'NaN', 'inf', 1, 0, 'bad'):
        assert judge.odds(value) is None
