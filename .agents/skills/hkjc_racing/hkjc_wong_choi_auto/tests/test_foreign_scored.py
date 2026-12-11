import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import foreign_scored, scoring, tags


def horse(code, raw, rank, matrix, score):
    return {'horse_code': code, 'foreign_assessment': {'score': score},
            'python_auto': {'ability_score_raw': raw, 'rank': rank,
                            'matrix_scores': matrix, 'reason_codes': []}}


def test_paper_replacement_and_official_unchanged():
    logic = {'horses': {
        '1': horse('J801', 60, 2, {'stability': 60.0, 'sectional': 61}, 80),
        '2': horse('J802', 59, 3, {'stability': 60}, None),
        '3': horse('J101', 61, 1, {'stability': 60}, 80),
    }, 'python_auto_verdict': {'ranking': ['3', '1', '2']}}
    before = copy.deepcopy(logic)
    arm = foreign_scored.build(logic)
    assert logic == before
    assert arm['horses']['1']['arm_raw'] == pytest.approx(60 + 20 * scoring.MATRIX_WEIGHTS['stability'])
    assert arm['horses']['1']['replaced_dimensions'] == ['stability']
    assert arm['horses']['1']['arm_rank'] == 1
    assert arm['horses']['2']['arm_raw'] == 59
    assert arm['horses']['2']['replaced_dimensions'] == []
    assert '3' not in arm['horses']
    assert tags._foreign_tag(logic['horses']['1'], arm['horses']['1'])[0]['why'].endswith('試計分第 1 名（正式第 2 名）')


def test_replay_identity_matches_name_and_day(tmp_path):
    import json
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'hkjc_reflector' / 'scripts'))
    from hkjc_history_foreign_identity import attach

    meeting = tmp_path / '2023-12-10_ShaTin'
    meeting.mkdir()
    (meeting / '全日賽果.json').write_text(json.dumps({'4': {'racedate': '2023-12-10', 'results': [
        {'horse_name': '真強(J816)'}, {'horse_name': '重名(J817)'}, {'horse_name': '重名(J818)'}]}}))
    logic = {'horses': {'1': {'horse_name': '真強'}, '2': {'horse_name': '重名'}, '3': {'horse_name': '缺席'}}}
    assert attach(logic, meeting) == 1
    assert logic['horses']['1']['horse_code'] == 'J816'
    assert 'horse_code' not in logic['horses']['2']


def test_sectional_clawback_is_recentred_for_whole_field():
    """Sol r1：表現數字組件會扣返 0.1285·(段速 − 場均)；外隊馬段速 60→80 之後全場要按新場均重計。"""
    from hkjc_racing_engine import performance_figure as pf
    def h(code, raw, sec, score):
        x = horse(code, raw, 1, {'sectional': sec}, score)
        x['python_auto']['performance_figure_delta'] = 0.0
        return x
    logic = {'horses': {'1': h('J801', 60.0, 60.0, 80), '2': h('J101', 61.0, 70.0, None)}}
    arm = foreign_scored.build(logic)
    w = scoring.MATRIX_WEIGHTS['sectional']
    # 外隊馬：+w·20 −0.1285·(20 − 10)；本地馬：−0.1285·(0 − 10)
    assert arm['horses']['1']['arm_raw'] == pytest.approx(60 + 20 * w - pf.SECTIONAL_WEIGHT * 10, abs=1e-6)
    local = next(r for r in arm['top4'] if r['horse_number'] == '2')
    assert local['arm_raw'] == pytest.approx(61 + pf.SECTIONAL_WEIGHT * 10, abs=1e-6)


def test_no_replacement_means_arm_equals_official():
    logic = {'horses': {'1': horse('J801', 60.5, 1, {'sectional': 62.0}, 80),
                        '2': horse('J101', 61.0, 2, {'sectional': 60.0}, None)}}
    for h in logic['horses'].values():
        h['python_auto']['performance_figure_delta'] = 0.0
    arm = foreign_scored.build(logic)
    for r in arm['top4']:
        assert r['arm_raw'] == pytest.approx(logic['horses'][r['horse_number']]['python_auto']['ability_score_raw'], abs=1e-9)


def test_live_replaces_neutral_and_preserves_local_without_clawback():
    horses = {'1': horse('J801', 60, 2, {'stability': 60.0}, 80),
              '2': horse('J802', 59, 3, {'stability': 60.0}, None),
              '3': horse('J101', 61, 1, {'stability': 60.0}, 80)}
    foreign_scored.apply_live(horses)
    assert horses['1']['python_auto']['matrix_scores']['stability'] == 80
    assert horses['1']['python_auto']['ability_score_raw'] == pytest.approx(60 + 20 * scoring.MATRIX_WEIGHTS['stability'])
    assert horses['2']['python_auto']['ability_score_raw'] == 59
    assert horses['3']['python_auto']['ability_score_raw'] == 61
    assert 'foreign_live' not in horses['2']['python_auto']


def test_live_bad_score_does_not_partially_update():
    horses = {'1': horse('J801', 60, 1, {'stability': 60}, 80),
              '2': horse('J802', 60, 2, {'stability': 60}, 'bad')}
    before = copy.deepcopy(horses)
    with pytest.raises(ValueError):
        foreign_scored.apply_live(horses)
    assert horses == before


def test_no_replaced_dimensions_tag_explains_neutral():
    h = horse('J801', 60, 1, {'distance_fit': 60}, 80)
    arm = {'neutral_rank': 1, 'official_rank': 1, 'score': 80, 'replaced_dimensions': []}
    tag = tags._foreign_tag(h, arm)[0]
    assert tag['label'] == '外隊馬評估（未入分）'
    assert '冇中性維度可換' in tag['why']
    foreign_scored.apply_live({'1': h})
    assert h['python_auto']['matrix_scores']['distance_fit'] == 60


def test_build_cleans_neutral_markers_on_error():
    horses = {'1': horse('J801', 60, 1, {'stability': 60}, 80)}
    foreign_scored.apply_live(horses)
    horses['1']['python_auto']['_foreign_neutral_raw'] = 'bad'
    with pytest.raises(TypeError):
        foreign_scored.build({'horses': horses})
    assert '_foreign_neutral_raw' not in horses['1']['python_auto']


def test_debut_sectional_not_replaced_and_no_clawback(monkeypatch):
    """Sol r2：初出馬段速權重唔喺 DEBUT 權重 → 唔換分，段速扣回都唔可以當佢換咗。"""
    from hkjc_racing_engine import performance_figure as pf
    monkeypatch.setattr(pf, 'ENABLED', True)
    a = horse('L801', 60.0, 1, {'sectional': 60.0}, 90)
    a['python_auto']['reason_codes'] = ['HKJC-DEBUT']
    a['python_auto']['performance_figure_delta'] = 0.0
    b = horse('J101', 59.5, 2, {'sectional': 60.0}, None)
    b['python_auto']['performance_figure_delta'] = 0.0
    rows = {r['horse_number']: r for r in foreign_scored._calculate({'1': a, '2': b})}
    assert rows['1']['replaced_dimensions'] == []
    assert rows['1']['arm_raw'] == pytest.approx(60.0)
    assert rows['2']['arm_raw'] == pytest.approx(59.5)


def test_zero_weight_dimension_is_not_reported_as_scored():
    a = horse('L802', 60.0, 1, {'trackwork': 60.0}, 90)
    rows = foreign_scored._calculate({'1': a})
    assert rows[0]['replaced_dimensions'] == []
    assert rows[0]['arm_raw'] == pytest.approx(60.0)


def test_live_carries_shift_into_shadow_profiles():
    """12-13 沙田國際賽：外隊馬上線改咗正式分，影子 arm 冇跟 → SHADOW-027 令四場評分失敗。"""
    horses = {'1': horse('J801', 60, 2, {'stability': 60.0}, 80),
              '3': horse('J101', 61, 1, {'stability': 60.0}, 80)}
    for h in horses.values():
        raw = h['python_auto']['ability_score_raw']
        h['python_auto']['ability_score'] = round(scoring.to_display_scale(raw), 2)
        h['python_auto']['shadow_profiles'] = {'arm': {
            'ability_score_raw': raw + 1, 'ability_score': round(scoring.to_display_scale(raw + 1), 2)}}
        sh = h['python_auto']['shadow_profiles']['arm']
        sh['ability_delta'] = round(sh['ability_score'] - h['python_auto']['ability_score'], 2)
        sh['grade'] = scoring.compute_grade(sh['ability_score'])
    foreign_scored.apply_live(horses)
    for h in horses.values():
        auto = h['python_auto']
        shadow = auto['shadow_profiles']['arm']
        assert shadow['ability_score_raw'] == pytest.approx(auto['ability_score_raw'] + 1)
        assert shadow['ability_delta'] == pytest.approx(shadow['ability_score'] - auto['ability_score'], abs=0.011)
        assert shadow['grade'] == scoring.compute_grade(shadow['ability_score'])
    assert horses['1']['python_auto']['shadow_profiles']['arm']['sip_flags'][0]['reason'] == 'foreign_live'
    assert 'sip_flags' not in horses['3']['python_auto']['shadow_profiles']['arm']
