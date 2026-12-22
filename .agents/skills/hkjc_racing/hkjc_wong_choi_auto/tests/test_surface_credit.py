import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import dimensions, surface_credit as sc
from hkjc_racing_engine.scoring import compute_grade, to_display_scale


def horse(surfaces, stability=80):
    history = [{'date': f'2023-01-{20-i:02}', 'surface': sf, 'placing': 1} for i, sf in enumerate(surfaces)]
    score = round(to_display_scale(70), 2)
    return {'_data': {'hk_history': history}, 'python_auto': {'ability_score_raw': 70.0,
            'ability_score': score, 'grade': compute_grade(score), 'matrix_scores': {'stability': stability}}}


def context(track='草地'):
    return {'race_date': '2023-02-01', 'venue': '沙田', 'track': track}


def test_disabled_is_exact_noop(monkeypatch):
    h = {'1': horse(['泥地'])}; before = copy.deepcopy(h)
    monkeypatch.setattr(sc, 'ENABLED', False)
    assert sc.apply(h, context()) == 0
    assert h == before


@pytest.mark.parametrize('surfaces,track,expected', [(['泥地'] * 6, '草地', 1), (['谷草'] * 6, '全天候', 1), (['泥地', '谷草'] * 3, '草地', .5)])
def test_both_directions_and_mixture(monkeypatch, surfaces, track, expected):
    monkeypatch.setattr(sc, 'ENABLED', True)
    h = {'1': horse(surfaces)}
    sc.apply(h, context(track))
    assert h['1']['python_auto']['surface_credit_s'] == expected
    assert h['1']['python_auto']['surface_credit_delta'] == round(-dimensions.weights()['stability'] * .5 * expected * 20, 4)


def test_low_debut_missing_and_temporal(monkeypatch):
    monkeypatch.setattr(sc, 'ENABLED', True)
    h = horse(['泥地'], 59)
    sc.apply({'1': h}, context())
    assert h['python_auto']['surface_credit_delta'] == 0
    h = horse(['泥地']); h['is_debut'] = True
    assert sc.fraction(h, context()) == 0
    assert sc.fraction(horse([]), context()) == 0
    h = horse(['谷草']); h['_data']['hk_history'] += [
        {'date': '2023-02-01', 'surface': '泥地', 'placing': 1},
        {'date': '2023-02-02', 'surface': '泥地', 'placing': 1},
        {'date': '2023-01-30', 'surface': '泥地', 'placing': 'WV'}]
    assert sc.fraction(h, context()) == 0


def test_shadow_adjustment(monkeypatch):
    monkeypatch.setattr(sc, 'ENABLED', True)
    h = horse(['泥地']); auto = h['python_auto']
    auto['shadow_profiles'] = {'x': {'ability_score_raw': 72.0}}
    sc.apply({'1': h}, context())
    shadow = auto['shadow_profiles']['x']
    assert shadow['ability_score_raw'] == round(72 + auto['surface_credit_delta'], 4)
    assert shadow['sip_flags'][-1]['boost'] == auto['surface_credit_delta']
    assert shadow['ability_delta'] == round(shadow['ability_score'] - auto['ability_score'], 2)


def test_validation_accounts_for_main_and_shadow(monkeypatch):
    from hkjc_racing_engine.scoring import MATRIX_KEYS_ALL, MATRIX_WEIGHTS
    from hkjc_racing_engine.validation import _validate_auto_namespace
    monkeypatch.setattr(sc, 'ENABLED', True)
    h = horse(['泥地'])
    auto = h['python_auto']
    matrix = {k: 60.0 for k in MATRIX_KEYS_ALL}
    matrix['stability'] = 80.0
    raw = sum(matrix[k] * w for k, w in MATRIX_WEIGHTS.items())
    score = round(to_display_scale(raw), 2)
    auto.update(matrix_scores=matrix, ability_score_raw=raw, ability_score=score, grade=compute_grade(score))
    auto['shadow_profiles'] = {'weight_refit_t02': {
        'profile': 'weight_refit_t02', 'matrix_scores': dict(matrix), 'weights': dict(MATRIX_WEIGHTS),
        'ability_score_raw': raw, 'ability_score': score, 'grade': compute_grade(score),
        'ability_delta': 0, 'evidence_status': 'prospective_shadow_only'}}
    sc.apply({'1': h}, context())
    errors = _validate_auto_namespace('1', auto)
    assert not any(x.startswith(('SCORE-004', 'SHADOW-024', 'SHADOW-025', 'SHADOW-026', 'SHADOW-027')) for x in errors)
    auto['surface_credit_delta'] = 0
    assert any(x.startswith('SCORE-004') for x in _validate_auto_namespace('1', auto))
