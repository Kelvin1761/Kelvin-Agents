"""Exact legacy arithmetic and missing/unfinished slip boundaries."""
import importlib.util
from pathlib import Path

from nba_engine.slips.payout import expected_value, profit
from nba_daily_auto.nba_bonus_sgm import REFUND, roi

LEGACY = Path(__file__).resolve().parents[5] / 'docs/experiments/patches/nba_slips/legacy_payout.py'
spec = importlib.util.spec_from_file_location('legacy_payout', LEGACY)
legacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(legacy)


def test_payout_exact_legacy():
    for odds in (1.01, 1.9, 2.3, 7.11):
        for win, one in ((0.12, 0.42), (0.8, 0.1), (0., 1.)):
            for refund in (REFUND, 1):
                assert expected_value(win, odds, one, refund).hex() == legacy.expected(win, odds, one, refund).hex()
        for state in ('won', 'one_miss', 'lost'):
            assert tuple(profit(state, odds, r) for r in (0, 1, REFUND)) == legacy.bonus_returns(state, odds, REFUND)
        for state in ('won', 'lost', 'void', 'pending'):
            p = profit(state, odds)
            assert (round(p, 2) if state == 'won' else p) == legacy.tracking_profit(state, odds)
        for state in ('win', 'loss'):
            assert profit(state, odds) == legacy.combo_profit(state, odds)


def test_payout_roi_and_boundaries():
    rows = [{'state': s, 'odds': o, 'leg_count': 3, 'platform': 'Sportsbet'}
            for s, o in [('won', 2.33), ('one_miss', 2.11), ('lost', 4.2), ('void', 3), ('pending', 3)]]
    actual = roi(rows)['3_Sportsbet']
    prior = [legacy.bonus_returns(r['state'], r['odds'], REFUND) for r in rows[:3]]
    for index, key in enumerate(('pure', 'cash', 'bonus')):
        total = 0.
        for values in prior:
            total += values[index]
        assert actual[key].hex() == (total / 3).hex()
    for state in ('won', 'win', 'pending', 'void', 'void_refund', 'unpriced'):
        assert profit(state, None, REFUND) is None
    # Legacy counted a loss as -1 (and a one-miss as -1+r) without needing a price.
    assert profit('lost', None) == -1 and profit('loss', None) == -1
    assert profit('one_miss', None, REFUND) == legacy.bonus_returns('one_miss', 9.9, REFUND)[2]
    for state in ('pending', 'void', 'void_refund', 'unpriced'):
        assert profit(state, 2.0, REFUND) is None
    assert expected_value(.5, None) is None


def test_roi_counts_losses_without_odds_key():
    rows = [{'state': 'lost', 'leg_count': 3, 'platform': 'Sportsbet'},
            {'state': 'one_miss', 'leg_count': 3, 'platform': 'Sportsbet'}]
    bucket = roi(rows)['3_Sportsbet']
    assert bucket['bets'] == 2 and bucket['pure'] == -1.0 and bucket['cash'] == -0.5
    assert bucket['bonus'] == (-1 + (-1 + REFUND)) / 2


def test_losses_stay_float():
    assert isinstance(float(profit('loss', 2.0)), float)
    assert sum(float(profit(s, 2.0)) for s in ('loss', 'loss')) == -2.0
