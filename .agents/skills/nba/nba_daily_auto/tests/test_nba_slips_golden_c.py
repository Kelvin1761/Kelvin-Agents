"""Replay recorded C pool choices and their evidence-backed settlements."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(ROOT / '.agents/skills/nba'), str(ROOT / 'Horse_Racing_Dashboard/backend')]
from nba_engine import banker
from nba_engine.legs import MARKET
from services.nba_tracking import settle_sgm

DATA = json.loads((ROOT / 'docs/experiments/patches/nba_slips/golden/banker_c_selection.json').read_text())


@pytest.mark.parametrize('day', DATA['days'], ids=lambda d: d['day'])
def test_c_replay(day):
    profits = {'SB': [], 'LB': []}
    for case in day['cases']:
        pool = [SimpleNamespace(**leg) for leg in case['pool']]
        chosen, rule = banker.select_c(pool, case['phase'])
        assert rule == case['selection_rule']
        assert [(x.player, x.team, MARKET[x.stat], x.line) for x in chosen] == [
            (x['player'], x['team'], x['market'], x['line']) for x in case['selection']]
        for leg, expected in zip(chosen, case['selection']):
            key = 'lb_price' if case['book'] == 'LB' else 'price'
            assert leg.price == pytest.approx(expected[key], abs=1e-9, rel=0)
        states = [{'hit': 'won', 'miss': 'lost', 'void': 'void'}.get(row.get('outcome'), 'pending')
                  for row in case['settlements']]
        state, profit = settle_sgm(case['price'], states)
        assert state == case['state']
        assert profit == pytest.approx(case['profit'], abs=1e-9, rel=0) if profit is not None else case['profit'] is None
        if state in ('won', 'lost'):
            profits[case['book']].append(profit)
    for book, values in profits.items():
        if values:
            assert sum(values) / len(values) == pytest.approx(day['roi'][book], abs=1e-9, rel=0)
        else:
            assert day['roi'][book] is None
