"""Frozen arithmetic from origin/main 8ff94958eec6431e3633daed0f250d3f39374954.

Sources: nba_bonus_sgm.probabilities/roi, nba_combo_roi._bucket,
backend/services/nba_tracking.py. Kept independent of the new payout module.
"""


def expected(win, odds, one, refund):
    return win * odds - 1 + refund * one


def bonus_returns(state, odds, refund):
    base = odds - 1 if state == 'won' else -1
    return base, base + (state == 'one_miss'), base + refund * (state == 'one_miss')


def tracking_profit(state, odds):
    return round(odds - 1, 2) if state == 'won' else -1 if state == 'lost' else None


def combo_profit(state, price):
    return (price - 1.0) if state == 'win' else -1.0
