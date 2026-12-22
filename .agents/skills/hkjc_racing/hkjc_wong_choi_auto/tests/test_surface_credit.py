import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import dimensions, surface_credit as sc
from hkjc_racing_engine.scoring import compute_grade, to_display_scale


def horse(surfaces, stability=80):
    venue = {'泥地': '沙田全天候跑道', '谷草': '跑馬地草地', '田草': '沙田草地'}
    history = [{'date': f'2023-01-{20-i:02}', 'surface': sf, 'venue_track': venue.get(sf, sf), 'placing': 1} for i, sf in enumerate(surfaces)]
    score = round(to_display_scale(70), 2)
    return {'hkjc_horse_id': 'H227', '_data': {'hk_history': history}, 'python_auto': {'ability_score_raw': 70.0,
            'ability_score': score, 'grade': compute_grade(score), 'matrix_scores': {'stability': stability}}}


def context(track='草地'):
    return {'race_date': '2023-02-01', 'venue': '沙田', 'track': track}


def test_disabled_is_exact_noop(monkeypatch):
    h = {'1': horse(['泥地'])}; before = copy.deepcopy(h)
    monkeypatch.setattr(sc, 'ENABLED', False)
    assert sc.apply(h, context()) == 0
    assert h == before


@pytest.mark.parametrize('surfaces,track,expected', [(['泥地'] * 6, '草地', 1), (['泥地'] * 6, 'Turf', 1), (['谷草'] * 6, '全天候', 1), (['泥地', '谷草'] * 3, '草地', .5)])
def test_both_directions_and_mixture(monkeypatch, surfaces, track, expected):
    monkeypatch.setattr(sc, 'SCORED_TODAY', ('turf', 'awt'))   # 公式兩個方向都啱；live 只開草地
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


@pytest.mark.parametrize('code', ['UR', 'PU', 'FE', 'DNF', 'DISQ'])
def test_unfinished_starts_use_raw_placing(code):
    h = horse(['谷草'])
    h['_data']['hk_history'].append({'date': '2023-01-19', 'surface': '泥地', 'venue_track': '沙田全天候跑道',
                                     'placing': 0, 'placing_raw': code})
    assert sc.fraction(h, context()) == .5


@pytest.mark.parametrize('code', ['TNP', 'SCR', 'WV', 'WX', 'WR', 'VOID', '退出'])
def test_nonstarters_do_not_occupy_six(code):
    h = horse(['谷草'] * 6)
    h['_data']['hk_history'].insert(0, {'date': '2023-01-30', 'venue_track': '沙田全天候跑道', 'placing_raw': code})
    assert sc.fraction(h, context()) == 0


@pytest.mark.parametrize('raw', ['海外全天候跑道', '東京草地', '沙田未知', '', '跑馬地全天候跑道'])
def test_unknown_and_overseas_excluded(raw):
    h = horse(['谷草'])
    h['_data']['hk_history'].insert(0, {'date': '2023-01-30', 'surface': '泥地', 'venue_track': raw, 'placing': 1})
    assert sc.fraction(h, context()) == 0


@pytest.mark.parametrize('ctx', [context(''), context('未知'), {'race_date': '2023-02-01', 'venue': '東京', 'track': '全天候'}])
def test_unknown_today_is_exact_noop(monkeypatch, ctx):
    monkeypatch.setattr(sc, 'ENABLED', True)
    h = {'1': horse(['泥地'])}; before = copy.deepcopy(h)
    assert sc.apply(h, ctx) == 0
    assert h == before


@pytest.mark.parametrize('change', [{'hkjc_horse_id': None}, {'import_category': 'VIS'}, {'import_category': 'PP', '_data': {'hk_history': [], 'hk_starts': 0}}])
def test_missing_identity_and_foreign_are_exact_noop(monkeypatch, change):
    monkeypatch.setattr(sc, 'ENABLED', True)
    h = horse(['泥地']); h.update(change); before = copy.deepcopy(h)
    assert sc.apply({'1': h}, context()) == 0
    assert h == before


def test_transparency_includes_surface_credit_only_when_nonzero():
    import hkjc_auto_orchestrator as orch
    h = {'1': {'python_auto': {'ability_score_raw': 58, 'matrix_scores': {},
          'grade_transparency': {'rows': []}}}}
    orch._refresh_grade_transparency(h)
    assert h['1']['python_auto']['grade_transparency']['adjustments'] == []
    h['1']['python_auto']['surface_credit_delta'] = -2
    orch._refresh_grade_transparency(h)
    assert h['1']['python_auto']['grade_transparency']['adjustments'] == [
        {'key': 'surface_credit', 'label': '異場地穩定性折扣', 'raw': -2.0}]
    t = h['1']['python_auto']['grade_transparency']
    assert t['impact_baseline'] + sum(x['impact'] for x in t['rows']) + sum(x['raw'] for x in t['adjustments']) == 58


def test_live_history_enrichment_preserves_nonfinisher_placing(monkeypatch):
    monkeypatch.setattr(sc, "ENABLED", True)
    from datetime import date
    import hkjc_auto_orchestrator as orch
    horses = {'1': {'hkjc_horse_id': 'H227'}}
    def reader(_):
        return {'entries': [
            {'date': '20/01/2024', 'venue_track': '沙田全天候跑道', 'placing_raw': 'PU', 'placing': 0},
            {'date': '01/01/2024', 'venue_track': '跑馬地草地', 'placing_raw': '1', 'placing': 1}]}
    orch._enrich_profile_history(horses, as_of_date=date(2024, 1, 24), reader=reader)
    assert horses['1']['_data']['hk_history'][0]['placing_raw'] == 'PU'
    assert sc.fraction(horses['1'], {'race_date': '2024-01-24', 'venue': '沙田', 'track': '草地'}) == .5


def _card(monkeypatch, notice, stability=80.0, runs=('泥地',) * 6):
    from hkjc_racing_engine import surface_notice, tags
    monkeypatch.setattr(surface_notice, 'notice', lambda *a, **k: notice)
    h = horse(list(runs), stability)
    h['horse_name'] = '測試'
    ctx = context()
    sc.apply({'1': h}, ctx)
    out = tags.race_tags({'race_analysis': {'race_number': 1}, 'race_context': ctx, 'horses': {'1': h}})
    return h, [t for group in out.get('1', {}).values() for t in group]


@pytest.mark.parametrize('notice', [None, {'label': '泥地轉沙田草地', 'tone': 'bad',
                                           'why': '近 6 仗：泥地 6 仗。未入分：扣分試過，證據未夠（EXP-20261222-02），請自行留意。'}])
def test_scored_discount_and_notice_share_one_chip(monkeypatch, notice):
    monkeypatch.setattr(sc, 'ENABLED', True)
    h, tags = _card(monkeypatch, notice)
    chips = [t for t in tags if t['key'] in ('surface_notice', 'venue_notice', 'surface_credit')]
    assert len(chips) == 1
    chip = chips[0]
    assert chip['scored'] and chip['impact'] == round(h['python_auto']['surface_credit_delta'], 2) < 0
    assert '試上線・forward 監察中' in chip['why'] and '6 仗喺泥地' in chip['why'] and '未入分' not in chip['why']


def test_no_discount_keeps_old_unscored_notice(monkeypatch):
    monkeypatch.setattr(sc, 'ENABLED', True)
    notice = {'label': '泥地轉沙田草地', 'tone': 'bad', 'why': '未入分：請自行留意。'}
    _, tags = _card(monkeypatch, notice, stability=55.0)
    chips = [t for t in tags if t['key'] == 'surface_notice']
    assert len(chips) == 1 and not chips[0].get('scored') and '未入分' in chips[0]['why']


def test_disabled_has_no_new_wording(monkeypatch):
    monkeypatch.setattr(sc, 'ENABLED', False)
    _, tags = _card(monkeypatch, None)
    assert not any('試上線' in t['why'] and '異場' in t['why'] for t in tags)


@pytest.mark.parametrize('ctx', [{'race_date': '2023-02-01', 'venue': '沙田AWT', 'track': 'AWT'}, context('全天候')])
def test_live_dirt_card_is_recognised_but_not_scored(monkeypatch, ctx):
    monkeypatch.setattr(sc, 'ENABLED', True)
    h = {'1': horse(['谷草'] * 6)}; before = copy.deepcopy(h)
    assert sc.fraction(h['1'], ctx) == 1   # 正式抽取器寫 沙田AWT，要認得
    assert sc.apply(h, ctx) == 0 and h == before


def test_other_move_facts_are_reference_only(monkeypatch):
    from hkjc_racing_engine import tags as tag_module
    monkeypatch.setattr(sc, 'ENABLED', True)
    monkeypatch.setattr(tag_module, '_unscored_venue_notice',
                        lambda *a: {'label': '跑馬地轉沙田草地', 'why': '提示未入分。'})
    _, tags = _card(monkeypatch, None, runs=('谷草',) + ('泥地',) * 5)
    chip, = [t for t in tags if t['key'] == 'surface_notice']
    assert '跑馬地轉' not in chip['label'] and '冇加減分' in chip['why']
