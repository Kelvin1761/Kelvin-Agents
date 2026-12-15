"""Frozen forward publications: exact replay, including voids and daily ROI."""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[5]
sys.path[:0] = [str(ROOT / '.agents/skills/nba'), str(ROOT / 'Horse_Racing_Dashboard/backend')]
from nba_engine import featured
from nba_daily_auto import nba_featured_availability
from services import nba_tracking

DATA = json.loads((ROOT / 'docs/experiments/patches/nba_slips/golden/featured_ou.json').read_text())


@pytest.mark.parametrize('case', DATA['cases'], ids=lambda c: c['day'])
def test_featured_replay(case, monkeypatch, tmp_path):
    monkeypatch.setattr(nba_tracking, '_withdrawn',
                        lambda *args, **kwargs: (nba_featured_availability, case['withdrawn']))
    day_picks = []
    for game in case['games']:
        selected = featured.game_pick(game['odds'], [SimpleNamespace(**leg) for leg in game['legs']])
        assert selected == game['expected']
        if selected:
            day_picks.append((selected, game['game_tag'], tmp_path / 'report', {}, ''))
    actuals = {tuple(item['key']): item['row'] for item in case['settlements']}
    rows = nba_tracking._featured_records(case['day'], day_picks, actuals)
    projected = []
    for row in rows:
        leg = row['legs'][0]
        projected.append({'game_tag': row['game_tag'], 'player': leg['player'], 'market': leg['market'],
                          'ou_line': leg['ou_line'], 'side': leg['side'], 'price': row['odds'],
                          'state': row['state'], 'profit': row['profit'], 'actual': leg['actual'],
                          'void_reason': row.get('void_reason')})
    assert projected == case['expected']
    profits = [row['profit'] for row in projected if row['state'] in ('won', 'lost')]
    roi = sum(profits) / len(profits) if profits else None
    assert roi == pytest.approx(case['roi'], abs=1e-9) if roi is not None else case['roi'] is None


def test_fixture_coverage():
    assert len(DATA['cases']) >= 10
    assert any(row['state'] == 'void' for c in DATA['cases'] for row in c['expected'])
    assert any(row['void_reason'] == 'market_withdrawn' for c in DATA['cases'] for row in c['expected'])
