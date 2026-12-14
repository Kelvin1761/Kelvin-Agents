import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine import foreign_scored, scoring, tags


def horse(code, raw, rank, matrix, score):
    # 外隊馬逐維度（2026-12-12）：每個維度一個海外往績分；測試用同一個分。
    dims = {k: {'score': score, 'text': '測試'} for k in matrix} if score is not None else {}
    return {'horse_code': code, 'foreign_assessment': {'score': score, 'dimensions': dims},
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


def test_live_bad_dimension_score_is_ignored():
    horses = {'1': horse('J801', 60, 1, {'stability': 60}, 80),
              '2': horse('J802', 60, 2, {'stability': 60}, 'bad')}
    foreign_scored.apply_live(horses)
    assert horses['2']['python_auto']['ability_score_raw'] == 60
    assert horses['2']['python_auto']['matrix_scores']['stability'] == 60
    assert 'foreign_live' not in horses['2']['python_auto']


def test_no_replaced_dimensions_tag_explains_neutral():
    h = horse('J801', 60, 1, {'distance_fit': 60}, 80)
    arm = {'neutral_rank': 1, 'official_rank': 1, 'score': 80, 'replaced_dimensions': []}
    tag = tags._foreign_tag(h, arm)[0]
    assert tag['label'] == '外隊馬評估（未入分）'
    assert '冇中性維度可換' in tag['why']
    # 2026-12-12 起同程表現（centred）都可以用海外同程往績補（Kelvin：唔再當初出馬）。
    foreign_scored.apply_live({'1': h})
    assert h['python_auto']['matrix_scores']['distance_fit'] == 80


def test_build_cleans_neutral_markers_on_error():
    horses = {'1': horse('J801', 60, 1, {'stability': 60}, 80)}
    foreign_scored.apply_live(horses)
    horses['1']['python_auto']['_foreign_neutral_raw'] = 'bad'
    with pytest.raises(TypeError):
        foreign_scored.build({'horses': horses})
    assert '_foreign_neutral_raw' not in horses['1']['python_auto']


def test_debut_visitor_without_overseas_form_keeps_debut_weights():
    """冇海外往績維度（例如只有騎練分）嘅初出外隊馬：唔轉普通馬權重，段速零權重唔換。"""
    a = horse('L801', 60.0, 1, {'sectional': 60.0}, None)
    a['python_auto']['reason_codes'] = ['HKJC-DEBUT']
    a['foreign_assessment']['dimensions'] = {'sectional': {'score': 'x'}}
    rows = {r['horse_number']: r for r in foreign_scored._calculate({'1': a})}
    assert rows['1']['replaced_dimensions'] == []
    assert rows['1']['arm_raw'] == pytest.approx(60.0)


def test_debut_visitor_with_overseas_form_switches_to_normal_weights():
    """Kelvin 2026-12-12：有海外往績嘅外隊馬唔當初出馬 —— 改用普通馬權重，海外分取代初出馬佔位分。"""
    old = {'stability': 59.1, 'trainer_signal': 60.0, 'sectional': 60.0, 'race_shape': 62.8,
           'horse_health': 69.0, 'trackwork': 60.0, 'distance_fit': 60.0, 'form_line': 60.0, 'class_advantage': 63.1}
    raw = sum(old[k] * w for k, w in scoring.DEBUT_MATRIX_WEIGHTS.items()) + 1.5  # 1.5 = 其他固定調整
    a = horse('L801', raw, 1, dict(old), None)
    a['python_auto']['reason_codes'] = ['debut_class_unknown', 'debut_distance_unproven']
    a['foreign_assessment']['dimensions'] = {'stability': {'score': 70.0, 'text': 't'},
                                             'form_line': {'score': 90.0, 'text': 't'},
                                             'sectional': {'score': 72.0, 'text': 't'},
                                             'distance_fit': {'score': 70.0, 'text': 't'}}
    horses = {'1': a}
    foreign_scored.apply_live(horses)
    auto = horses['1']['python_auto']
    new = dict(old, stability=70.0, form_line=90.0, sectional=72.0, distance_fit=70.0)
    expected = sum(new[k] * w for k, w in scoring.MATRIX_WEIGHTS.items()) + 1.5
    expected += sum(w * (new[k] - 60.0) for k, w in scoring.CENTRED_MATRIX_WEIGHTS.items())
    assert auto['ability_score_raw'] == pytest.approx(expected, abs=1e-4)
    assert not any('debut' in c for c in auto['reason_codes'])
    assert auto['foreign_live']['switched_from_debut'] is True
    assert auto['distance_suitability_adjustment']['raw_adjustment'] == pytest.approx(
        scoring.CENTRED_MATRIX_WEIGHTS['distance_fit'] * 10.0)
    assert '外隊馬' in auto['matrix_reasoning']['form_line']['text'] if auto.get('matrix_reasoning') else True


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


def test_switched_visitor_drops_debut_trainer_and_field_recentres():
    """Sol r1：轉普通馬嘅外隊馬唔再食初出馬練馬師分；呢項全場置中，其他馬都要按新場均重計。"""
    from hkjc_racing_engine import debut_trainer as dt
    z_vis, z_deb = 0.86, -0.5
    mean = (z_vis + z_deb + 0.0) / 3
    old = {'stability': 60.0, 'sectional': 60.0, 'form_line': 60.0}
    a = horse('L801', 60.0 + dt.BETA * (z_vis - mean), 1, dict(old), None)
    a['python_auto']['reason_codes'] = ['debut_class_unknown']
    a['python_auto']['debut_trainer'] = {'z': z_vis}
    a['python_auto']['debut_trainer_delta'] = dt.BETA * (z_vis - mean)
    a['foreign_assessment']['dimensions'] = {'stability': {'score': 60.0, 'text': 't'}}
    b = horse('J102', 60.0 + dt.BETA * (z_deb - mean), 2, dict(old), None)
    b['python_auto']['debut_trainer'] = {'z': z_deb}
    b['python_auto']['debut_trainer_delta'] = dt.BETA * (z_deb - mean)
    c = horse('J103', 60.0 - dt.BETA * mean, 3, dict(old), None)
    c['python_auto']['debut_trainer_delta'] = -dt.BETA * mean
    shift = foreign_scored._debut_trainer_shift({'1': a, '2': b, '3': c}, ['1'])
    new_mean = (0.0 + z_deb + 0.0) / 3
    assert a['python_auto']['debut_trainer_delta'] + shift['1'] == pytest.approx(-dt.BETA * new_mean, abs=1e-9)
    assert b['python_auto']['debut_trainer_delta'] + shift['2'] == pytest.approx(dt.BETA * (z_deb - new_mean), abs=1e-9)
    assert c['python_auto']['debut_trainer_delta'] + shift['3'] == pytest.approx(-dt.BETA * new_mean, abs=1e-9)


def test_apply_live_syncs_provenance_and_clears_debut_flag_without_changing_feature_scores():
    """外隊馬入分後同步 provenance、清初出風險旗，唔改 feature_scores／derived_feature_scores。"""
    from hkjc_racing_engine import summary as race_summary
    old = {'stability': 60.0, 'trainer_signal': 60.0, 'sectional': 60.0, 'race_shape': 62.8,
           'horse_health': 69.0, 'trackwork': 60.0, 'distance_fit': 60.0, 'form_line': 60.0, 'class_advantage': 63.1}
    raw = sum(old[k] * w for k, w in scoring.DEBUT_MATRIX_WEIGHTS.items())
    a = horse('L801', raw, 1, dict(old), None)
    a['python_auto']['reason_codes'] = ['debut_class_unknown', 'debut_distance_unproven']
    a['python_auto']['risk_flags'] = ['debut_race_experience_unknown', 'draw_pressure']
    a['python_auto']['feature_scores'] = {'form_score': 60.0, 'consistency_score': 60.0, 'speed_score': 60.0, 'class_score': 60.0}
    a['python_auto']['derived_feature_scores'] = {'formline_strength_score': 60.0}
    a['python_auto']['score_provenance'] = {
        'form_score': 'missing_neutral',
        'consistency_score': 'missing_neutral',
        'formline_strength_score': 'missing_neutral',
        'distance_fit_score': 'missing_neutral',
        'speed_score': 'missing_neutral',
        'class_score': 'career_tag',
    }
    a['python_auto']['score_breakdown'] = {
        'form_score': {'score': 60.0, 'note': 'n', 'source': 'missing_neutral'},
        'class_score': {'score': 60.0, 'note': 'n', 'source': 'career_tag'},
    }
    a['foreign_assessment']['dimensions'] = {
        'stability': {'score': 74.0, 'text': '海外近4仗'},
        'form_line': {'score': 88.0, 'text': '海外賽事級別'},
        'distance_fit': {'score': 72.0, 'text': '海外 ±200 米往績 3 仗 2 次前三'},
    }
    before_features = copy.deepcopy(a['python_auto']['feature_scores'])
    before_derived = copy.deepcopy(a['python_auto']['derived_feature_scores'])
    foreign_scored.apply_live({'1': a})
    auto = a['python_auto']
    assert auto['feature_scores'] == before_features
    assert auto['derived_feature_scores'] == before_derived
    assert auto['score_provenance']['form_score'] == foreign_scored.FOREIGN_PROVENANCE
    assert auto['score_provenance']['consistency_score'] == foreign_scored.FOREIGN_PROVENANCE
    assert auto['score_provenance']['formline_strength_score'] == foreign_scored.FOREIGN_PROVENANCE
    assert auto['score_provenance']['distance_fit_score'] == foreign_scored.FOREIGN_PROVENANCE
    assert auto['score_provenance']['speed_score'] == 'missing_neutral'
    assert auto['score_provenance']['class_score'] == 'career_tag'
    assert auto['score_breakdown']['form_score']['source'] == foreign_scored.FOREIGN_PROVENANCE
    assert auto['score_breakdown']['form_score']['score'] == 60.0
    assert auto['score_breakdown']['class_score']['source'] == 'career_tag'
    assert 'debut_race_experience_unknown' not in auto['risk_flags']
    assert 'draw_pressure' in auto['risk_flags']
    assert race_summary._gaps(auto) == []


def test_apply_live_keeps_debut_flag_when_not_switched():
    """只換騎練（冇海外往績維度）仍保留初出權重同 debut_race_experience_unknown。"""
    a = horse('L802', 60.0, 1, {'trainer_signal': 60.0, 'stability': 60.0}, None)
    a['python_auto']['reason_codes'] = ['debut_class_unknown']
    a['python_auto']['risk_flags'] = ['debut_race_experience_unknown']
    a['python_auto']['score_provenance'] = {'jockey_score': 'jockey', 'trainer_score': 'trainer', 'form_score': 'missing_neutral'}
    a['foreign_assessment']['dimensions'] = {'trainer_signal': {'score': 66.0, 'text': '騎練國際賽'}}
    foreign_scored.apply_live({'1': a})
    auto = a['python_auto']
    assert auto['foreign_live']['switched_from_debut'] is False
    assert 'debut_race_experience_unknown' in auto['risk_flags']
    assert auto['score_provenance']['jockey_score'] == foreign_scored.FOREIGN_PROVENANCE
    assert auto['score_provenance']['trainer_score'] == foreign_scored.FOREIGN_PROVENANCE
    assert auto['score_provenance']['form_score'] == 'missing_neutral'
