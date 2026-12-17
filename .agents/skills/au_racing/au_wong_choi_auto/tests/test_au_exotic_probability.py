import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import au_exotic_probability as exotic


def test_same_day_before_cutoff_and_power(tmp_path):
    path = tmp_path / 'Odds.json'
    def snap(at, odds):
        return {'captured_at': at, 'races': {'1': {str(i): {'Sportsbet-FixedWin': x} for i, x in enumerate(odds, 1)}}}
    path.write_text(json.dumps({'snapshots': [snap('2026-11-19T10:00:00+11:00', [2, 3, 4, 5]),
                         snap('2026-11-20T10:00:00+11:00', [2, 3, 4, 5]),
                         snap('2026-11-20T10:30:00+11:00', [2, 3, 4, 5])]}))
    actual = exotic.early_market(path, '2026-11-20', 1, [1, 2, 3, 4])
    assert actual == pytest.approx(exotic.devig.power([2, 3, 4, 5]).probabilities)
    assert exotic.early_market(path, '2026-11-21', 1, [1, 2, 3, 4]) is None
    assert exotic.early_market(path, '2026-11-20', 1, [1, 2, 3, 9]) is None


def test_probabilities_preserve_mass_and_fit_cutoff():
    fit = {'fit_until': '2026-11-19', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    dist = exotic.probabilities([1, 2, 3, 4, 5], [.3, .25, .2, .15, .1], None, fit, '2026-11-20')
    for rows in dist.values():
        assert sum(rows.values()) == pytest.approx(1)
    assert len(exotic.top_five(dist['quinella'])) == 5
    with pytest.raises(ValueError, match='strictly prior'):
        exotic.probabilities([1, 2, 3, 4, 5], [.3, .25, .2, .15, .1], None, fit, '2026-11-19')


def test_fit_excludes_same_day_and_dead_heats(monkeypatch):
    monkeypatch.setattr(exotic, 'early_market', lambda *args: np.array([.4, .3, .2, .1]))
    seen = []
    def fit(rows, beta, places):
        seen.extend(rows)
        return [.8, .7, .6]
    monkeypatch.setattr(exotic, 'fit_lambdas', fit)
    def race(day, positions):
        return {'date': day, 'meeting': day, 'race': 1,
                'field': [{'n': i, 'name': str(i)} for i in range(1, 5)],
                'results': [{'n': i, 'name': str(i), 'pos': p} for i, p in enumerate(positions, 1)]}
    races = [race('2026-11-18', [1, 2, 3, 4]), race('2026-11-19', [1, 2, 2, 4]),
             race('2026-11-20', [1, 2, 3, 4])]
    fit_result = exotic.fit_before(races, '2026-11-20', {r['meeting']: 'unused' for r in races})
    assert fit_result['n_races'] == 1 and fit_result['fit_until'] == '2026-11-18'
    assert fit_result['coverage']['invalid_result'] == 1
    assert len(seen) == 1


def test_identity_requires_number_and_normalized_name():
    field = [{'n': 1, 'name': 'Fast Horse (AUS)'}, {'n': 2, 'name': 'Other'}]
    results = [{'n': 1, 'name': 'FAST-HORSE', 'pos': 1}, {'n': 2, 'name': 'Other', 'pos': 2}]
    assert exotic.match_result(field, results)[0]['pos'] == 1
    results[0]['name'] = 'Other'
    assert exotic.match_result(field, results) is None
    results[0]['name'] = 'Wrong'
    assert exotic.match_result(field, results) is None


def test_cache_key_and_not_converged(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(exotic, 'historical_races', lambda *args: calls.append(1) or [])
    monkeypatch.setattr(exotic.early, 'odds_index', lambda *args: {})
    first = exotic.cached_fit('2026-11-20', tmp_path, tmp_path)
    assert first['status'] == 'not_converged' and first['n'] == 0
    assert exotic.cached_fit('2026-11-20', tmp_path, tmp_path) == first
    assert len(calls) == 1
    path = tmp_path / 'au_exotic_lambda' / '2026-11-20.json'
    first['key']['code_hash']['exotic_probability.py'] = 'stale'
    path.write_text(json.dumps(first))
    exotic.cached_fit('2026-11-20', tmp_path, tmp_path)
    assert len(calls) == 2


def test_ipf_iteration_limit_raises():
    order, base = exotic.joint(np.array([.4, .3, .2, .1]), .8)
    with pytest.raises(RuntimeError, match='did not converge'):
        exotic.ipf(order, base, np.array([.4, .3, .2, .1]), np.array([.7, .6, .4, .3]), max_iter=0)


def test_runtime_ipf_failure_discards_all_combinations(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import au_bsp
    day = '2026-12-19'
    meeting = tmp_path / (day + ' Venue Race 1-1')
    meeting.mkdir()
    odds = meeting / 'Odds.json'
    odds.write_text('{}')
    logs = tmp_path / day
    logs.mkdir()
    (logs / 'catalogue.jsonl').write_text('{}\n')
    monkeypatch.setattr(au_bsp, 'LOG_ROOT', tmp_path)
    monkeypatch.setattr(exotic.model_probability, 'default_root', lambda *_: tmp_path)
    monkeypatch.setattr(exotic.early, 'odds_index', lambda *_: {meeting.name: odds})
    monkeypatch.setattr(exotic.stage2, 'load_sb_evidence', lambda *_: {'document': {'date': day, 'venue': 'Venue'}})
    now = datetime(2026, 12, 19, 10, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(exotic.stage2, 'sb_race_start', lambda *_: now.replace(hour=12))
    rows = [{'horse_no': n, 'horse_name': str(n), 'ability_score': 1} for n in range(1, 9)]
    quote = {'captured_at': now, 'races': {'1': {str(n): {'Sportsbet-FixedWin': 5.} for n in range(1, 9)}}}
    monkeypatch.setattr(exotic.stage2, 'select_sb_quote', lambda *args, **kwargs: quote)
    monkeypatch.setattr(exotic.stage2, 'select_sb_scoring_snapshot', lambda *args: (meeting, now, {1: rows}))
    class Core:
        def select_prerace_snapshot(self, *args):
            return meeting, now, now
    monkeypatch.setattr(exotic.model_probability, '_core', lambda: Core())
    monkeypatch.setattr(exotic.model_probability, 'collect', lambda *args, **kwargs: ([], {}))
    monkeypatch.setattr(exotic.model_probability, 'current_model_races', lambda *args: [])
    monkeypatch.setattr(exotic.model_probability, 'model_id', lambda *args: 'test')
    monkeypatch.setattr(exotic.model_probability, 'au_model_epoch', lambda: None)
    monkeypatch.setattr(exotic.model_probability, 'params_before', lambda *args, **kwargs: {})
    monkeypatch.setattr(exotic.stage2, '_read_rows', lambda *args: [])
    monkeypatch.setattr(exotic.stage2, 'compute_stage2', lambda arm, *args: {'p': ({str(n): 3/8 for n in range(1, 9)} if arm == 'sb_place_early' else {str(n): 1/8 for n in range(1, 9)}), 'k': 3})
    monkeypatch.setattr(exotic, 'cached_fit', lambda *args: {'status': 'ok', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6})
    def no_convergence(*args):
        raise RuntimeError('IPF did not converge')
    monkeypatch.setattr(exotic, 'ipf', no_convergence)
    result = exotic.race_exotics(meeting, 1, now)
    assert result['status'] == 'ipf_not_converged'
    assert all(result[name] is None for name in ('Q', 'Duet', 'Exacta', 'Trifecta', 'First4'))

@pytest.fixture
def market_race(tmp_path, monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import au_bsp
    exotic._DAILY.clear()
    exotic._FITS.clear()
    day = '2026-12-19'
    meeting = tmp_path / (day + ' Venue Race 1-1')
    meeting.mkdir()
    odds = meeting / 'Odds.json'
    odds.write_text('{}')
    logs = tmp_path / day
    logs.mkdir()
    (logs / 'catalogue.jsonl').write_text('{}\n')
    monkeypatch.setattr(au_bsp, 'LOG_ROOT', tmp_path)
    monkeypatch.setattr(exotic.model_probability, 'default_root', lambda *_: tmp_path)
    monkeypatch.setattr(exotic.early, 'odds_index', lambda *_: {meeting.name: odds})
    monkeypatch.setattr(exotic.stage2, 'load_sb_evidence', lambda *_: {'document': {'date': day, 'venue': 'Venue'}})
    now = datetime(2026, 12, 19, 10, tzinfo=ZoneInfo('Australia/Sydney'))
    monkeypatch.setattr(exotic.stage2, 'sb_race_start', lambda *_: now.replace(hour=12))
    quote = {'captured_at': now, 'races': {'1': {str(n): {'Sportsbet-FixedWin': 5., 'Sportsbet-FixedPlace': 2.} for n in range(1, 6)}}}
    monkeypatch.setattr(exotic.stage2, 'select_sb_quote', lambda *args, **kwargs: quote)
    class Core:
        def select_prerace_snapshot(self, *args):
            return meeting, now, now
    monkeypatch.setattr(exotic.model_probability, '_core', lambda: Core())
    monkeypatch.setattr(exotic.stage2, 'select_sb_scoring_snapshot', lambda *args: None)
    monkeypatch.setattr(exotic, 'cached_fit', lambda *args: {'status': 'ok', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6})
    return meeting, now, quote


def test_fallback_excludes_unpriced_and_missing_place(market_race):
    meeting, now, quote = market_race
    quote['races']['1']['5']['Sportsbet-FixedWin'] = None
    del quote['races']['1']['1']['Sportsbet-FixedPlace']
    result = exotic.race_exotics(meeting, 1, now)
    assert result['status'] == 'ok' and result['source'] == 'early_market'
    assert {r['no'] for r in result['runners']} == {'1', '2', '3', '4'}
    assert all(r['p_place'] is None for r in result['runners'])
    assert result['First4']


def test_fallback_too_few_priced(market_race):
    meeting, now, quote = market_race
    quote['races']['1']['4']['Sportsbet-FixedWin'] = 1
    quote['races']['1']['5']['Sportsbet-FixedWin'] = None
    result = exotic.race_exotics(meeting, 1, now)
    assert result['reason'] == 'too_few_priced'


def test_stage2_failure_falls_back_and_daily_memo(market_race, monkeypatch):
    meeting, now, quote = market_race
    rows = [{'horse_no': n, 'horse_name': str(n), 'ability_score': 1} for n in range(1, 6)]
    monkeypatch.setattr(exotic.stage2, 'select_sb_scoring_snapshot', lambda *args: (meeting, now, {1: rows}))
    calls = {'collect': 0, 'params': 0, 'fit': 0}
    def collect(*args, **kwargs):
        calls['collect'] += 1
        return [], {}
    def params(*args, **kwargs):
        calls['params'] += 1
        return {}
    def fit(*args):
        calls['fit'] += 1
        return {'status': 'ok', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    monkeypatch.setattr(exotic.model_probability, 'collect', collect)
    monkeypatch.setattr(exotic.model_probability, 'current_model_races', lambda *args: [])
    monkeypatch.setattr(exotic.model_probability, 'model_id', lambda *args: 'test')
    monkeypatch.setattr(exotic.model_probability, 'au_model_epoch', lambda: None)
    monkeypatch.setattr(exotic.model_probability, 'params_before', params)
    monkeypatch.setattr(exotic.stage2, '_read_rows', lambda *args: [])
    monkeypatch.setattr(exotic.stage2, 'compute_stage2', lambda *args: {'p': None})
    monkeypatch.setattr(exotic, 'cached_fit', fit)
    for _ in range(2):
        result = exotic.race_exotics(meeting, 1, now)
        assert result['status'] == 'ok' and result['source'] == 'early_market'
        assert all(r['p_place'] is not None for r in result['runners'])
    assert calls == {'collect': 1, 'params': 1, 'fit': 1}
