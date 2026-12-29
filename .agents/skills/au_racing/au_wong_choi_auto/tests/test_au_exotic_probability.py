import json
from datetime import datetime
from zoneinfo import ZoneInfo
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
    path.write_text(json.dumps({'date': '2026-11-20', 'venue': 'Venue', 'snapshots': [snap('2026-11-19T10:00:00+11:00', [2, 3, 4, 5]),
                         snap('2026-11-20T10:00:00+11:00', [2, 3, 4, 5]),
                         snap('2026-11-20T10:30:00+11:00', [2, 3, 4, 5])]}))
    start = datetime(2026, 11, 20, 10, 35, tzinfo=ZoneInfo('Australia/Sydney'))
    actual = exotic.early_market(path, '2026-11-20', 1, [1, 2, 3, 4], start, 'Venue')
    assert actual == pytest.approx(exotic.devig.power([2, 3, 4, 5]).probabilities)
    assert exotic.early_market(path, '2026-11-21', 1, [1, 2, 3, 4], start, 'Venue') is None
    assert exotic.early_market(path, '2026-11-20', 1, [1, 2, 3, 9], start, 'Venue') is None


def test_probabilities_preserve_mass_and_fit_cutoff():
    fit = {'fit_until': '2026-11-19', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    dist = exotic.probabilities([1, 2, 3, 4, 5], [.3, .25, .2, .15, .1], None, fit, '2026-11-20')
    for name, rows in dist.items():
        assert sum(rows.values()) == pytest.approx(3 if name == 'duet' else 1)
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
                'race_start': datetime.fromisoformat(day + 'T12:00:00+11:00'),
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
    assert len(calls) == 2
    path = tmp_path / 'au_exotic_lambda' / '2026-11-20.json'
    first['key'][2] = 'stale'
    path.write_text(json.dumps(first))
    exotic.cached_fit('2026-11-20', tmp_path, tmp_path)
    assert len(calls) == 3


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
    monkeypatch.setattr(exotic, 'cached_fit', lambda *args: {'status': 'ok', 'fit_until': '2026-12-18', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6})
    def no_convergence(*args, **kwargs):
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
    monkeypatch.setattr(exotic, 'cached_fit', lambda *args: {'status': 'ok', 'fit_until': '2026-12-18', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6})
    return meeting, now, quote


def test_fallback_unpriced_quote_runner_is_incomplete(market_race):
    meeting, now, quote = market_race
    quote['races']['1']['5']['Sportsbet-FixedWin'] = None
    result = exotic.race_exotics(meeting, 1, now)
    assert result['status'] == 'incomplete_prices' and result['missing_prices'] == ['5']


def test_fallback_missing_place_still_prices_combos(market_race):
    meeting, now, quote = market_race
    del quote['races']['1']['5']
    del quote['races']['1']['1']['Sportsbet-FixedPlace']
    result = exotic.race_exotics(meeting, 1, now)
    assert result['status'] == 'ok' and result['source'] == 'early_market'
    assert {r['no'] for r in result['runners']} == {'1', '2', '3', '4'}
    assert all(r['p_place'] is None for r in result['runners'])
    assert result['First4']


def test_fallback_too_few_priced(market_race):
    meeting, now, quote = market_race
    del quote['races']['1']['4']
    del quote['races']['1']['5']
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
        return {'status': 'ok', 'fit_until': '2026-12-18', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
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
    assert calls == {'collect': 0, 'params': 1, 'fit': 1}


@pytest.mark.parametrize('k', [2, 3])
def test_joint_marginals_are_consistent(k):
    nums = [1, 2, 3, 4, 5]
    win = [.3, .25, .2, .15, .1]
    place = [.7, .6, .5, .4, .3] if k == 3 else [.55, .5, .4, .3, .25]
    fit = {'fit_until': '2026-11-19', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    dist = exotic.probabilities(nums, win, place, fit, '2026-11-20', place_k=k)
    for a in nums:
        assert sum(dist['exacta'][a, b] for b in nums if b != a) == pytest.approx(win[a-1], abs=1e-9)
        for b in nums:
            if b == a: continue
            assert dist['exacta'][a, b] == pytest.approx(sum(v for (x, y, z), v in dist['trifecta'].items() if (x, y) == (a, b)), abs=1e-9)
            assert dist['quinella'][tuple(sorted((a,b)))] == pytest.approx(dist['exacta'][a,b] + dist['exacta'][b,a], abs=1e-9)
    for triple, prob in dist['trifecta'].items():
        assert sum(v for combo, v in dist['first4'].items() if combo[:3] == triple) == pytest.approx(prob, abs=1e-9)


def test_incomplete_and_scratched_runners(market_race):
    import os
    meeting, now, quote = market_race
    card = meeting / '12-19 Race 1 Racecard.md'
    before = now.timestamp() - 1
    card.write_text('1. Horse One (2)\n2. Horse Two (3)\n3. Horse Three (4)\n4. Horse Four (5)\n5. Horse Five (1)\n')
    os.utime(card, (before, before))
    quote['races']['1']['5']['Sportsbet-FixedWin'] = None
    result = exotic.race_exotics(meeting, 1, now)
    assert result['status'] == 'incomplete_prices' and result['missing_prices'] == ['5']
    assert result['Exacta'] is None
    card.write_text('1. Horse One\n2. Horse Two\n3. Horse Three\n4. Horse Four\n5. Horse Five - status:Scratched\n')
    os.utime(card, (before, before))
    assert exotic.race_exotics(meeting, 1, now)['status'] == 'ok'


def test_fit_skips_missing_start(monkeypatch):
    race = {'date': '2026-11-19', 'meeting': 'x', 'race': 1,
            'field': [{'n': i, 'name': str(i)} for i in range(1, 5)],
            'results': [{'n': i, 'name': str(i), 'pos': i} for i in range(1, 5)]}
    result = exotic.fit_before([race], '2026-11-20', {})
    assert result['coverage']['missing_race_start'] == 1


def test_quote_respects_t_minus_ten(tmp_path):
    path = tmp_path / 'Odds.json'
    prices = {str(i): {'Sportsbet-FixedWin': i+1} for i in range(1, 5)}
    path.write_text(json.dumps({'snapshots': [{'captured_at': '2026-11-20T10:29:00+11:00', 'races': {'1': prices}}]}))
    start = datetime(2026, 11, 20, 10, 35, tzinfo=ZoneInfo('Australia/Sydney'))
    assert exotic.early_market(path, '2026-11-20', 1, [1,2,3,4], start) is None


def test_disk_cache_isolated_by_root_and_rejects_future_fit(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(exotic, 'historical_races', lambda *args: calls.append(1) or [])
    monkeypatch.setattr(exotic.early, 'odds_index', lambda *_: {})
    root1, root2, control = tmp_path / 'a', tmp_path / 'b', tmp_path / 'control'
    first = exotic.cached_fit('2026-11-20', root1, control)
    assert len(calls) == 1
    exotic.cached_fit('2026-11-20', root2, control)
    assert len(calls) == 2
    path = control / 'au_exotic_lambda/2026-11-20.json'
    stale = json.loads(path.read_text())
    stale.update(status='ok', fit_until='2026-11-20')
    path.write_text(json.dumps(stale))
    exotic.cached_fit('2026-11-20', root2, control)
    assert len(calls) == 3
    assert first['key'] != stale['key']


def test_memory_cache_rejects_future_fit(tmp_path, monkeypatch):
    day = '2026-11-20'
    exotic._FITS.clear()
    key = exotic._cache_key(day, tmp_path)
    exotic._FITS[key] = {'status': 'ok', 'fit_until': day}
    monkeypatch.setattr(exotic, 'cached_fit', lambda *args: {'status': 'not_converged'})
    assert exotic._daily_fit(day, tmp_path)['status'] == 'not_converged'


def test_card_scratch_extras_and_future(market_race):
    import os
    meeting, now, quote = market_race
    card = meeting / '12-19 Race 1 Racecard.md'
    card.write_text('1. One\n2. Two\n3. Three\n4. Four\n5. Five - STATUS:Late Scratching\n')
    os.utime(card, (now.timestamp() - 1, now.timestamp() - 1))
    result = exotic.race_exotics(meeting, 1, now)
    assert result['status'] == 'ok' and result['extra_quote_runners'] == ['5']
    assert {r['no'] for r in result['runners']} == {'1', '2', '3', '4'}
    os.utime(card, (now.timestamp() + 1, now.timestamp() + 1))
    result = exotic.race_exotics(meeting, 1, now)
    assert result['field_source'] == 'racecard_after_now'
    assert len(result['runners']) == 5 and result['runners'][-1]['name'] == 'Five'


def test_mismatch_rejected(tmp_path):
    path = tmp_path / 'Odds.json'
    path.write_text(json.dumps({'date': '2026-11-20', 'venue': 'Wrong', 'snapshots': []}))
    start = datetime.fromisoformat('2026-11-20T12:00:00+11:00')
    assert exotic.early_market(path, '2026-11-20', 1, [1, 2, 3, 4], start, 'Venue') is None


def test_wrong_odds_identity_is_reported_even_without_early_quote(market_race, monkeypatch):
    meeting, now, _ = market_race
    monkeypatch.setattr(exotic, '_odds_evidence', lambda *_: {'document': {'date': meeting.name[:10], 'venue': 'Elsewhere'}})
    monkeypatch.setattr(exotic.stage2, 'select_sb_quote', lambda *args, **kwargs: None)
    assert exotic.race_exotics(meeting, 1, now)['reason'] == 'odds_meeting_mismatch'


def test_one_priced_runner_does_not_devig(market_race):
    meeting, now, quote = market_race
    quote['races']['1'] = {'1': {'Sportsbet-FixedWin': 2}}
    result = exotic.race_exotics(meeting, 1, now)
    assert result['reason'] == 'too_few_priced'


def test_evidence_memo_invalidates_on_file_change(tmp_path, monkeypatch):
    path = tmp_path / 'odds.json'
    path.write_text('one')
    calls = []
    monkeypatch.setattr(exotic.stage2, 'load_sb_evidence', lambda p: calls.append(p.read_text()) or {'raw': p.read_text()})
    exotic._odds_evidence(path)
    exotic._odds_evidence(path)
    assert calls == ['one']
    path.write_text('changed')
    exotic._odds_evidence(path)
    assert calls == ['one', 'changed']


def test_history_core_reuses_snapshot_and_rows(tmp_path):
    class Core:
        def __init__(self):
            self.calls = []
        def select_prerace_snapshot(self, *args):
            self.calls.append('snapshot')
            return (tmp_path, 1, 2)
        def load_prediction_rows(self, *args):
            self.calls.append('rows')
            return {1: []}
    base = Core()
    core = exotic._HistoryCore(base)
    for _ in range(2):
        core.select_prerace_snapshot(tmp_path, 'au')
        core.load_prediction_rows(tmp_path, 'au')
    assert base.calls == ['snapshot', 'rows']


def test_displayed_place_matches_combination_marginal(market_race, monkeypatch):
    meeting, now, quote = market_race
    quote['races']['1'] = {str(n): {'Sportsbet-FixedWin': n + 2., 'Sportsbet-FixedPlace': n + 1.5} for n in range(1, 6)}
    fit = {'status': 'ok', 'fit_until': '2026-12-18', 'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    monkeypatch.setattr(exotic, 'cached_fit', lambda *args: fit)
    result = exotic.race_exotics(meeting, 1, now)
    runners = result['runners']
    assert result['status'] == 'ok'
    assert all(r['p_place_market'] is not None for r in runners)
    dist = exotic.probabilities([r['no'] for r in runners], [r['p_win'] for r in runners],
                                [r['p_place_market'] for r in runners], fit, '2026-12-19', place_k=2)
    for runner in runners:
        expected = sum(value for pair, value in dist['exacta'].items() if runner['no'] in pair)
        assert runner['p_place'] == pytest.approx(expected, abs=1e-9)


def test_sb_status_with_missing_and_future_racecard(market_race):
    meeting, now, quote = market_race
    quote['field'] = {'1': {'runners': [1, 2, 3, 4, 5], 'scratched': [5]}}
    del quote['races']['1']['4']
    result = exotic.race_exotics(meeting, 1, now)
    assert result['field_source'] == 'sb_status'
    assert result['status'] == 'incomplete_prices'
    assert result['missing_prices'] == ['4']
    quote['races']['1']['4'] = {'Sportsbet-FixedWin': 5.0}
    card = meeting / 'test Race 1 Racecard.md'
    card.write_text('1. A\n2. B\n3. C\n4. D\n5. E\n')
    import os
    os.utime(card, (now.timestamp() + 100, now.timestamp() + 100))
    result = exotic.race_exotics(meeting, 1, now)
    assert result['field_source'] == 'sb_status'
    assert result['status'] == 'ok'
    assert {r['no'] for r in result['runners']} == {'1', '2', '3', '4'}


def test_sb_field_is_authoritative_even_with_racecard(market_race, monkeypatch):
    meeting, now, quote = market_race
    quote['field'] = {'1': {'runners': [1, 2, 3, 4, 5, 6], 'scratched': [5]}}
    monkeypatch.setattr(exotic, '_racecard_field', lambda *_: ({str(n): str(n) for n in range(1, 6)}, 'racecard'))
    result = exotic.race_exotics(meeting, 1, now)
    assert result['field_source'] == 'sb_status'
    assert result['status'] == 'incomplete_prices'
    assert result['missing_prices'] == ['6']


@pytest.mark.parametrize('field,value', [
    ('lambda2', None), ('lambda2', True), ('lambda2', '1'), ('lambda2', float('nan')),
    ('lambda2', float('inf')), ('lambda2', -0.01), ('lambda2', 2.01),
    ('lambda3', None), ('lambda4', None), ('fit_until', '2026-11-20'),
    ('fit_until', 'invalid'), ('status', 'not_converged'),
])
def test_saved_fit_rejects_bad_lambda_and_temporal_fields(tmp_path, field, value):
    day = '2026-11-20'; key = (day, 'synthetic-root', 'synthetic-code')
    fit = {'key': list(key), 'status': 'ok', 'fit_until': '2026-11-19',
           'lambda2': .8, 'lambda3': .7, 'lambda4': .6}
    path = tmp_path / 'fit.json'; fit[field] = value
    path.write_text(json.dumps(fit))
    assert exotic._stored_fit(path, key) is None


def test_saved_fit_valid_legacy_and_malformed_json(tmp_path):
    day = '2026-11-20'; key = (day, 'synthetic-root', 'synthetic-code')
    fit = {'key': list(key), 'status': 'ok', 'fit_until': '2026-11-19',
           'lambda2': 0, 'lambda3': 2, 'lambda4': .6}
    path = tmp_path / 'fit.json'; path.write_text(json.dumps(fit))
    assert exotic._stored_fit(path, key) == fit
    assert exotic._valid_fit(fit, day)
    for raw in ('{', '[]', 'null', '{"status":"ok","status":"ok"}',
                json.dumps({**fit, 'extra': float('nan')})):
        path.write_text(raw)
        assert exotic._stored_fit(path, key) is None
    path.write_bytes(b'\xff')
    assert exotic._stored_fit(path, key) is None


def test_snapshot_verifier_changes_cache_and_program_fingerprints(tmp_path, monkeypatch):
    import au_registered_arm as arm
    original = Path.read_bytes
    target = exotic._SHARED / 'sealed_snapshot.py'
    cache_before = exotic._cache_key('2026-11-20', tmp_path)
    program_before = arm.program_sha256()
    monkeypatch.setattr(Path, 'read_bytes', lambda p: original(p) + b' changed' if p == target else original(p))
    assert exotic._cache_key('2026-11-20', tmp_path) != cache_before
    assert arm.program_sha256() != program_before
