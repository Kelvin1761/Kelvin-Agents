"""Synthetic, mutually exclusive Q outcomes; illustrative settlement assumptions only.

No prices, accounts, bets, or bookmaker terms are accessed. All amounts are
cash winnings, excluding any returned Bonus stake. Two interpretations of a
single multi-leg ticket are deliberately shown as hypothetical alternatives.
"""
from __future__ import annotations

import json
import math


def _positive(x):
    return type(x) in (int, float) and math.isfinite(x) and x > 0


def weights(odds, total, mode):
    """Divisible stake: equal stake or equal net cash if a leg wins."""
    if not odds or not _positive(total) or any(not _positive(o) or o <= 1 for o in odds):
        raise ValueError('invalid odds or total')
    if mode == 'equal':
        raw = [1.0] * len(odds)
    elif mode == 'equal_net':
        raw = [1 / (o - 1) for o in odds]
    else:
        raise ValueError('unknown allocation')
    return [total * x / sum(raw) for x in raw]


def settle(odds, probabilities, tickets):
    """tickets: one allocation vector per voucher; each voucher settles separately.

    Each outcome is a mutually exclusive Q combination; residual probability
    is no winning leg. Assumption A deducts the winning leg's Bonus stake.
    Assumption B deducts the whole voucher face value, floored at zero cash.
    Vouchers are independent settlement units, even when on the same race.
    """
    n = len(odds)
    if n == 0 or len(probabilities) != n or not tickets or any(not _positive(o) or o <= 1 for o in odds):
        raise ValueError('invalid outcomes')
    if any(type(p) not in (int, float) or not math.isfinite(p) or p < 0 or p > 1 for p in probabilities) or sum(probabilities) > 1:
        raise ValueError('outcomes must be mutually exclusive probabilities')
    if any(len(t) != n or any(type(s) not in (int, float) or not math.isfinite(s) or s < 0 for s in t) or sum(t) <= 0 for t in tickets):
        raise ValueError('invalid ticket allocations')
    leg = [sum(t[i] * (odds[i] - 1) for t in tickets) for i in range(n)]
    whole = [sum(max(0.0, t[i] * odds[i] - sum(t)) if t[i] else 0.0 for t in tickets) for i in range(n)]
    def summary(payouts):
        mean = sum(p * x for p, x in zip(probabilities, payouts))
        variance = sum(p * x * x for p, x in zip(probabilities, payouts)) - mean * mean
        return {'win_cash': payouts, 'no_win_cash': 0.0, 'expected_cash': mean,
                'variance': max(0.0, variance), 'sd': math.sqrt(max(0.0, variance))}
    return {'face_value': sum(map(sum, tickets)), 'leg_deduction': summary(leg),
            'whole_ticket_deduction': summary(whole)}


def indivisible(denominations, assignment, outcomes):
    """Assign each entire voucher to one outcome; no recommendation or optimisation."""
    if len(denominations) != len(assignment) or not denominations or outcomes < 1:
        raise ValueError('invalid voucher assignment')
    tickets = []
    for value, target in zip(denominations, assignment):
        if not _positive(value) or type(target) is not int or not 0 <= target < outcomes:
            raise ValueError('invalid voucher or outcome')
        tickets.append([value if i == target else 0 for i in range(outcomes)])
    return tickets


def scenarios():
    odds, p, face = [4.0, 6.0, 10.0], [0.20, 0.13, 0.07], 12.0
    examples = {
        'single': [[12., 0., 0.]],
        'one_ticket_equal_stakes': [weights(odds, face, 'equal')],
        'one_ticket_equal_net': [weights(odds, face, 'equal_net')],
        'separate_equal_face': indivisible([4, 4, 4], [0, 1, 2], 3),
        'separate_mixed_face': indivisible([5, 4, 3], [0, 1, 2], 3),
        'same_leg_three_vouchers': indivisible([5, 4, 3], [0, 0, 0], 3),
    }
    return {'odds': odds, 'probabilities': p, 'no_win_probability': 1 - sum(p),
            'scenarios': {name: {'allocations': tickets, **settle(odds, p, tickets)}
                          for name, tickets in examples.items()}}


if __name__ == '__main__':
    print(json.dumps(scenarios(), indent=2, allow_nan=False))
