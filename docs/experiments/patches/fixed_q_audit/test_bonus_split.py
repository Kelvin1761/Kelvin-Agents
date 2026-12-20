import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[4] / '.agents/skills/shared_racing/scripts'))
import bonus_split as b
from fixed_q_diagnostic import quote_math


def test_single_leg_reuses_existing_snr_definition():
    odds = {1: 2.0, 2: 3.0, 3: 5.0}
    old = quote_math(odds, 4.0, (1, 2))
    p = old['harville']
    new = b.settle([4.0], [p], [[1.0]])
    assert new['leg_deduction']['expected_cash'] == pytest.approx(old['snr'])
    assert old['cash'] == pytest.approx(p * 4.0 - 1)
    assert old['snr'] == pytest.approx(p * 3.0)


def test_equal_net_is_balanced_only_when_winning_leg_stake_is_deducted():
    odds, probabilities = [4., 6., 10.], [.2, .13, .07]
    allocation = b.weights(odds, 12, 'equal_net')
    result = b.settle(odds, probabilities, [allocation])
    assert sum(allocation) == pytest.approx(12)
    assert max(result['leg_deduction']['win_cash']) == pytest.approx(min(result['leg_deduction']['win_cash']))
    assert len(set(result['whole_ticket_deduction']['win_cash'])) == 3
    assert result['leg_deduction']['expected_cash'] == pytest.approx(7.448275862)
    assert result['whole_ticket_deduction']['expected_cash'] == pytest.approx(4.518620690)


def test_indivisible_vouchers_each_settle_separately_and_extremes():
    tickets = b.indivisible([5, 4, 3], [0, 1, 2], 3)
    result = b.settle([4., 6., 10.], [.2, .13, .07], tickets)
    assert result['leg_deduction'] == result['whole_ticket_deduction']
    assert result['leg_deduction']['win_cash'] == [15, 20, 27]
    assert result['leg_deduction']['expected_cash'] == pytest.approx(7.49)
    empty = b.settle([2, 10], [0, 0], [[1, 11]])
    assert empty['whole_ticket_deduction']['win_cash'] == [0, 98]
    assert empty['whole_ticket_deduction']['expected_cash'] == 0
    certain = b.settle([2], [1], [[4]])
    assert certain['leg_deduction']['expected_cash'] == 4 and certain['leg_deduction']['variance'] == 0


def test_outcomes_and_face_values_cannot_be_invalid():
    with pytest.raises(ValueError): b.settle([2, 3], [.6, .5], [[1, 1]])
    with pytest.raises(ValueError): b.settle([2], [math.nan], [[1]])
    with pytest.raises(ValueError): b.settle([2], [1], [[-1]])
    with pytest.raises(ValueError): b.indivisible([4, 3], [0], 2)
    with pytest.raises(ValueError): b.weights([1], 1, 'equal_net')
