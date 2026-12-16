from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_benter_stage2 as b
import au_early_prices as early


def test_place_probabilities_warmup_and_sum():
    market = b.place_market_probs({'a': 2, 'b': 2.5, 'c': 3, 'd': 4}, 2)
    model = {'a': .7, 'b': .6, 'c': .4, 'd': .3}
    assert sum(market.values()) == pytest.approx(2)
    assert b.place_combine(model, market, 0, 1, 2) == market
    assert sum(b.place_combine(model, market, .4, .8, 2).values()) == pytest.approx(2)
    with pytest.raises(ValueError):
        b.place_combine(model, market, 0, 1, 3)
    with pytest.raises(ValueError):
        b.place_market_probs({'a': 2, 'b': 2}, 2)


def test_betfair_place_pair_and_cutoff():
    start = datetime(2026, 12, 16, 3, tzinfo=timezone.utc)
    runners = [{'id': i, 'name': str(i)} for i in range(1, 5)]
    win = {'type': 'WIN', 'event_id': 'e', 'start': start.isoformat()}
    place = {'type': 'PLACE', 'event_id': 'e', 'market': 'p', 'start': start.isoformat(), 'runners': runners}
    snap = {'market': 'p', 'start': start.isoformat(), 'ts': (start - timedelta(minutes=11)).timestamp() * 1000,
            'status': 'OPEN', 'inplay': False, 'winners': 2,
            'runners': [{'id': i, 'status': 'ACTIVE', 'back': 2, 'lay': 2} for i in range(1, 5)]}
    result = b.betfair_place_quote(win, [place], [snap], [str(i) for i in range(1, 5)])
    assert result['status'] == 'ok'
    assert result['k'] == 2
    assert sum(result['pi'].values()) == pytest.approx(2)
    assert b.betfair_place_quote(win, [place, place], [snap], ['1', '2', '3', '4'])['status'] == 'no_match'
    assert b.betfair_place_quote(win, [place], [{**snap, 'winners': None}], ['1', '2', '3', '4'])['status'] == 'no_match'
    assert b.betfair_place_quote(win, [place], [{**snap, 'inplay': True}], ['1', '2', '3', '4'])['status'] == 'no_quote'


def test_early_place_uses_same_cutoff(tmp_path):
    p = tmp_path / 'Odds.json'
    p.write_text(json.dumps({'snapshots': [
        {'captured_at': '2026-12-15T23:29:00+00:00', 'races': {'1': {'1': {'Sportsbet-FixedPlace': 2}}}},
        {'captured_at': '2026-12-15T23:30:00+00:00', 'races': {'1': {'1': {'Sportsbet-FixedPlace': 9}}}},
    ]}))
    assert early.early_prices(p, '2026-12-16', market='Sportsbet-FixedPlace') == {'1': {'1': 2}}


def test_place_calibration_is_prior_only(monkeypatch):
    mp = b.model_probability
    monkeypatch.setattr(mp, 'eligible', lambda rows, platform: rows)
    seen = {}
    def fit(x, y):
        seen['x'], seen['y'] = x, y
        return 0., 1., 1.
    monkeypatch.setattr(mp.L, '_fit', fit)
    race = {'date': '2026-12-15', 'rows': [{'ability': i, 'pos': i + 1} for i in range(5)]}
    future = {**race, 'date': '2026-12-16'}
    result = mp.top2_params_before([race, future], '2026-12-16', 'au', warmup=1)
    assert result['fit_until'] == '2026-12-15'
    assert list(seen['y']) == [1, 1, 0, 0, 0]
    assert seen['x'][0, 1] == pytest.approx(__import__('math').log(2 / 3))
    assert len(mp.top2_probs([0, 1, 2, 3, 4], result)) == 5


def test_place_warmup_rejects_same_day():
    assert b.place_coefficients([], [], '2026-12-16')['version'] == 'warmup'
    with pytest.raises(ValueError):
        b.place_coefficients([], ['2026-12-16'], '2026-12-16')
