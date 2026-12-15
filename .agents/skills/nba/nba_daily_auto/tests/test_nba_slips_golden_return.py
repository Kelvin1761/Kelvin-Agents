"""Bet Return's recorded games: candidate selection, prices, settlement and ROI.

This does not replay day-level EV ranking: unselected game quotes were not frozen.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/skills/nba'))
from nba_daily_auto import nba_bonus_sgm as bonus
from nba_engine.legs import MARKET

GOLDEN = ROOT / 'docs/experiments/patches/nba_slips/golden'
CASES = json.loads((GOLDEN / 'bet_return_selection.json').read_text())
RECORDS = {c['record']['target_date']: c for c in json.loads((GOLDEN / 'bet_return.json').read_text())}


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['day'] + '-' + c['platform'])
def test_recorded_game_selection(case):
    assert case['matched']
    pool = [SimpleNamespace(**leg) for leg in case['legs']]
    frozen = {(x['player'], x['market'], x['line']): x['p'] for x in case['frozen']}
    record = RECORDS[case['day']]
    pick = next(p for p in record['record']['picks'] if p['platform'] == case['platform'])
    combo = bonus.choose(pool, pick['leg_count'], case['phase'], frozen)
    payload = bonus._payload(combo, frozen, case['platform'], lambda leg: leg.price)
    assert len(payload) == len(pick['legs'])
    for actual, expected in zip(payload, pick['legs']):
        assert actual.keys() == expected.keys()
        for key in actual:
            if isinstance(expected[key], float):
                assert actual[key] == pytest.approx(expected[key], abs=1e-9, rel=0)
            else:
                assert actual[key] == expected[key]
    metrics = bonus.probabilities([leg['p_final'] for leg in payload], pick['odds'])
    for key, value in metrics.items():
        assert value == pytest.approx(pick[key], abs=1e-9, rel=0)
    state = bonus.settle_pick(pick, record['settlements'])
    index = record['record']['picks'].index(pick)
    assert state == record['expected_states'][index]
    settled = [{**p, 'state': bonus.settle_pick(p, record['settlements'])}
               for p in record['record']['picks']]
    assert bonus.roi(settled) == record['expected_roi']


def test_six_days_per_platform():
    assert all(sum(c['platform'] == platform for c in CASES) == 6
               for platform in ('Sportsbet', 'Ladbrokes'))
