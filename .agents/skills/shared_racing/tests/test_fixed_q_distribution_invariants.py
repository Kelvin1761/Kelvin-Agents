"""Synthetic Q/QP distribution invariants; no odds or production inputs."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from ticket_preview import distribution
from fixed_q_diagnostic import quote_math


@pytest.mark.parametrize('n', [4, 8, 16])
def test_tied_full_field_is_order_invariant_and_pool_totals_are_distinct(n):
    numbers = list(range(1, n + 1))
    fit = {'fit_until': '2026-12-18', 'lambda2': 1, 'lambda3': 1}
    def build(order):
        return distribution(order, [1 / n] * n, [3 / n] * n, fit, '2026-12-19')
    a, b = build(numbers), build(numbers[::-1])
    assert sum(a['Q'].values()) == pytest.approx(1)
    assert sum(a['QP'].values()) == pytest.approx(3)
    assert sum(a['Trifecta'].values()) == pytest.approx(1)
    assert a['Q'] == pytest.approx(b['Q'])
    assert a['QP'] == pytest.approx(b['QP'])
    assert a['Trifecta'] == pytest.approx(b['Trifecta'])
    assert all(p == pytest.approx(2 / (n * (n - 1))) for p in a['Q'].values())


def test_snr_and_cash_are_different_and_pair_is_unordered():
    odds = {1: 2.5, 2: 3.0, 3: 4.0, 4: 6.0}
    forward = quote_math(odds, 7.0, (1, 2))
    reverse = quote_math(odds, 7.0, (2, 1))
    assert forward == reverse
    assert forward['snr'] == pytest.approx(forward['harville'] * 6)
    assert forward['cash'] == pytest.approx(forward['harville'] * 7 - 1)
    assert forward['snr'] - forward['cash'] == pytest.approx(1 - forward['harville'])
    assert forward['stress5'] == pytest.approx(.95 * (1 + forward['cash']) - 1)
    assert forward['stress8'] == pytest.approx(.92 * (1 + forward['cash']) - 1)
