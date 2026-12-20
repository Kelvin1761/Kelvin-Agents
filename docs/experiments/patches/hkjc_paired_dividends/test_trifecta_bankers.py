import sys
from pathlib import Path
import pytest
sys.path.insert(0, str(Path(__file__).parent))
import trifecta_bankers as mod


def test_cards_are_fixed_and_equal_total_stake():
    cards = mod.cards([1, 2, 3, 4, 5])
    assert [len(cards[x]) for x in mod.METHODS] == [6, 6, 12]
    assert set(cards['swap_two']) == {(a, b, c) for a, b in ((1, 2), (2, 1)) for c in (3, 4, 5)}
    assert mod.replay.returns({(2, 1, 4): 120}, cards['swap_two']) == 2
    assert mod.replay.returns({(2, 1, 4): 120}, cards['first_one']) == 0
    assert mod.replay.returns({(1, 2, 3): 120}, cards['top_three_box']) == 2
    with pytest.raises(ValueError):
        mod.cards([1, 1, 2, 3, 4])


def test_daily_reconciliation_and_anonymous_risk(monkeypatch):
    day = '2022-09-01'
    race = {'date': day, 'race': 1, 'picks': [1, 2, 3, 4, 5], 'finish': [2, 1, 4]}
    pack = {(day, 1): ({i: 1. for i in range(1, 6)}, race)}
    monkeypatch.setattr(mod.replay.base, 'payout_tables', lambda *args: {'TCE': {(2, 1, 4): 120}})
    result = mod.evaluate([day, '2022-09-02'], pack, None, None)
    assert result['matrix'] == [[1, 2, 0, 1, 2, 0], [0, 0, 0, 0, 0, 0]]
    assert result['finish_rank_order'] == {'2-1-4': 1}
    assert result['summary']['all']['swap_two']['profit'] == 1
    assert result['summary']['all']['swap_two']['largest_payout'] == 2
    assert result['counts']['forecast'] == 1
    monkeypatch.setattr(mod.replay.base, 'payout_tables', lambda *args: {})
    result = mod.evaluate([day], pack, None, None)
    assert result['counts']['unpriced_or_unmatched_TCE'] == 1
    assert result['matrix'] == [[0] * 6]
    with pytest.raises(ValueError):
        mod.evaluate([], pack, None, None)
