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


def test_centred_distance_fit_can_be_replaced():
    h = horse('J801', 60, 1, {'distance_fit': 60}, 80)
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


def test_adapt_formsheet_row_maps_fields_and_missing_to_none():
    full = {
        'date': '2026-08-19', 'rank': '2/8', 'finish_position': 2, 'runners': 8,
        'beaten_lengths': 0.2, 'distance': 2051, 'class_level': 'G1', 'going': '好',
        'draw': 4, 'weight': 134, 'venue': '英約克', 'odds': '14/1',
    }
    row = foreign_scored.adapt_formsheet_row(full)
    assert row['date'] == '2026-08-19' and row['date_dmy'] == '19/08/2026'
    assert (row['rank'], row['placing'], row['runners'], row['margin']) == (2, 2, 8, 0.2)
    assert (row['distance'], row['race_class'], row['going'], row['draw'], row['weight']) == (2051, 'G1', '好', 4, 134.0)
    for hk_only in ('venue', 'course', 'l400', 'splits', 'finish_time', 'odds',
                    'run_position', 'consumption', 'medical'):
        assert row[hk_only] is None

    minimal = foreign_scored.adapt_formsheet_row({'finish_position': 4, 'date': '17/10/2026'})
    assert minimal['rank'] == 4 and minimal['date'] == '2026-10-17' and minimal['date_dmy'] == '17/10/2026'
    assert all(minimal[k] is None for k in ('runners', 'margin', 'distance', 'race_class', 'going', 'draw', 'weight'))

    bad = foreign_scored.adapt_formsheet_row({'finish_position': 0, 'date': '-', 'distance': 'bad', 'beaten_lengths': -1})
    assert all(bad[k] is None for k in ('rank', 'date', 'distance', 'margin'))


def test_hk_standard_oracle_matches_local_horse_exact():
    """Oracle：同一組往績經海外 adapter + hk_standard_dimensions 同砌一匹本地馬跑 RacingEngine 出完全同一個分。"""
    from hkjc_racing_engine.engine_core import RacingEngine

    overseas_rows = [
        {'date': '2026-11-20', 'finish_position': 2, 'runners': 12, 'beaten_lengths': 0.5, 'distance': 2000, 'class_level': 'G1', 'going': '好', 'draw': 4, 'weight': 126},
        {'date': '2026-10-18', 'finish_position': 4, 'runners': 10, 'beaten_lengths': 2.0, 'distance': 2000, 'class_level': 'G1', 'going': '好', 'draw': 7, 'weight': 126},
        {'date': '2026-09-12', 'finish_position': 1, 'runners': 9, 'beaten_lengths': 0.0, 'distance': 1600, 'class_level': 'G2', 'going': '好快', 'draw': 2, 'weight': 128},
        {'date': '2026-08-05', 'finish_position': 9, 'runners': 14, 'beaten_lengths': 6.5, 'distance': 2400, 'class_level': 'G1', 'going': '黏', 'draw': 11, 'weight': 126},
        {'date': '2026-06-15', 'finish_position': 3, 'runners': 8, 'beaten_lengths': 1.25, 'distance': 2000, 'class_level': 'G2', 'going': '好', 'draw': 5, 'weight': 125},
        {'date': '2026-05-01', 'finish_position': 11, 'runners': 14, 'beaten_lengths': 9.0, 'distance': 1800, 'class_level': 'G3', 'going': '好', 'draw': 12, 'weight': 122},
    ]
    race_ctx = {'distance': '2000m', 'race_date': '2026-12-13', 'venue': 'ST'}
    local_horse = {
        'horse_name': '本地對照馬',
        'career_tag': 'ESTABLISHED',
        'last_6_finishes': '2-4-1-9-3-11',
        'season_stats': '季內 (0-0-0-0) | 同程 (0-1-1-1)',
        '_data': {
            'recent_6_detail': (
                '第1仗(20/11/2026 G1): 2名 0.5 | 第2仗(18/10/2026 G1): 4名 2 | '
                '第3仗(12/09/2026 G2): 1名 0 | 第4仗(05/08/2026 G1): 9名 6.5 | '
                '第5仗(15/06/2026 G2): 3名 1.25 | 第6仗(01/05/2026 G3): 11名 9'
            ),
            'season_stats_line': '季內 (0-0-0-0) | 同程 (0-1-1-1)',
            'pdf_overseas_races': [],
        },
    }
    local_auto = RacingEngine(local_horse, race_ctx).analyze_horse()
    vis_dims = foreign_scored.hk_standard_dimensions(
        {'horse_code': 'M901', 'import_category': 'VIS'},
        rows=overseas_rows, race_distance='2000m', race_date='2026-12-13',
    )
    assert vis_dims['stability']['score'] == local_auto['matrix_scores']['stability']
    assert vis_dims['stability']['form_score'] == local_auto['feature_scores']['form_score']
    assert vis_dims['stability']['consistency_score'] == local_auto['feature_scores']['consistency_score']
    assert vis_dims['distance_fit']['score'] == local_auto['matrix_scores']['distance_fit']
    assert vis_dims['distance_fit']['raw_adjustment'] == pytest.approx(
        local_auto['distance_suitability_adjustment']['raw_adjustment'])

    # 同程未上名（2000m 跑 5、8 名）亦同本地馬完全一致
    unplaced_rows = [
        {'date': '2026-11-01', 'finish_position': 5, 'runners': 10, 'beaten_lengths': 3.5, 'distance': 2000, 'class_level': 'G1'},
        {'date': '2026-10-01', 'finish_position': 8, 'runners': 12, 'beaten_lengths': None, 'distance': 2000, 'class_level': 'G2'},
    ]
    local_unplaced = {
        'horse_name': '本地未上名對照',
        'career_tag': 'ESTABLISHED',
        'last_6_finishes': '5-8',
        'season_stats': '季內 (0-0-0-0) | 同程 (0-0-0-2)',
        '_data': {
            'recent_6_detail': '第1仗(01/11/2026 G1): 5名 3.5 | 第2仗(01/10/2026 G2): 8名 -',
            'season_stats_line': '季內 (0-0-0-0) | 同程 (0-0-0-2)',
            'pdf_overseas_races': [],
        },
    }
    local_u_auto = RacingEngine(local_unplaced, race_ctx).analyze_horse()
    vis_u_dims = foreign_scored.hk_standard_dimensions(
        {'horse_code': 'M902', 'import_category': 'VIS'},
        rows=unplaced_rows, race_distance='2000m', race_date='2026-12-13',
    )
    assert vis_u_dims['stability']['score'] == local_u_auto['matrix_scores']['stability']
    assert vis_u_dims['distance_fit']['score'] == local_u_auto['matrix_scores']['distance_fit']

    # 冇跑過今場路程（全部 1200m）→ distance_fit 唔出（保持中性 60）
    sprint_rows = [{'date': '2026-11-01', 'finish_position': 1, 'runners': 12, 'beaten_lengths': 0.0, 'distance': 1200, 'class_level': 'G1'}]
    vis_s_dims = foreign_scored.hk_standard_dimensions(
        {'horse_code': 'M903', 'import_category': 'VIS'},
        rows=sprint_rows, race_distance='2000m', race_date='2026-12-13',
    )
    assert 'stability' in vis_s_dims and 'distance_fit' not in vis_s_dims


def test_hk_standard_excludes_future_and_hk_rows():
    rows = [
        {'date': '2026-12-13', 'finish_position': 1, 'beaten_lengths': 0.0, 'distance': 2000, 'venue': '英雅士谷'},
        {'date': '2026-12-20', 'finish_position': 1, 'beaten_lengths': 0.0, 'distance': 2000, 'venue': '英雅士谷'},
        {'date': '2026-11-01', 'finish_position': 1, 'beaten_lengths': 0.0, 'distance': 2000, 'venue': '港沙田'},
        {'date': '2026-10-01', 'finish_position': 6, 'beaten_lengths': 4.0, 'distance': 2000, 'venue': '英雅士谷'},
    ]
    _hk, _ctx, adapted = foreign_scored.adapt_overseas_to_hk_horse(rows, race_distance=2000, race_date='2026-12-13')
    assert len(adapted) == 1 and adapted[0]['date'] == '2026-10-01' and adapted[0]['rank'] == 6


def _full_matrix(overrides=None):
    base = {
        'stability': 60.0, 'trainer_signal': 60.0, 'sectional': 60.0, 'race_shape': 62.0,
        'horse_health': 69.0, 'trackwork': 60.0, 'distance_fit': 60.0, 'form_line': 60.0,
        'class_advantage': 64.0,
    }
    if overrides:
        base.update(overrides)
    return base


def _scored_horse(name, code, cat, hk_n, matrix, debut=False, overseas=None):
    w = scoring.DEBUT_MATRIX_WEIGHTS if debut else scoring.MATRIX_WEIGHTS
    raw = sum(matrix[k] * wt for k, wt in w.items())
    raw += sum(wt * (matrix[k] - 60.0) for k, wt in scoring.CENTRED_MATRIX_WEIGHTS.items())
    raw = round(raw, 6)
    disp = round(scoring.to_display_scale(raw), 2)
    return {
        'horse_name': name,
        'horse_code': code,
        'hk_starts': hk_n,
        'career_race_starts': hk_n,
        'last_6_finishes': '3-5-2-4' if hk_n else 'N/A',
        'foreign_assessment': {'import_category': cat, 'international_rating': 115},
        '_data': {
            'hk_starts': hk_n,
            'pdf_overseas_races': overseas or [],
        },
        'python_auto': {
            'ability_score_raw': raw,
            'ability_score': disp,
            'grade': scoring.compute_grade(disp),
            'rank': 1,
            'matrix_scores': dict(matrix),
            'matrix_scores_display': {k: round(scoring.to_dimension_display(k, v), 2) for k, v in matrix.items()},
            'matrix': {k: scoring.score_band(round(scoring.to_dimension_display(k, v), 2)) for k, v in matrix.items()},
            'matrix_reasoning': {k: {'text': '本地基準推理文字足夠十二字以上。', 'components': []} for k in matrix},
            'feature_scores': {k: 60.0 for k in scoring.FEATURE_KEYS},
            'distance_suitability_adjustment': {'raw_adjustment': 0.0, 'same_distance_starts': 0, 'same_distance_places': 0},
            'reason_codes': ['debut_class_unknown'] if debut else [],
        },
    }


SAMPLE_PDF_OVERSEAS = """1 旋律套曲 韋嘉 宋文赫 (6) 126 磅
1/7 24/5/26 124 G1 達德素金盃 愛卻拉 2100 右 好 131宋文赫 7 24.36 24.23 23.342.06.80 - 2 1 1 12 13/2名樂隊
2/8 19/8/26 125 G1 國際錦標 英約克 2051 左 好 134宋文赫 4 24.98 24.08 25.512.08.44 - 4 2 2 2頭 14/1重大事項
4/8 12/9/26 115 G1 愛爾蘭冠軍錦標 愛李奧柏 2000 左 好 135宋文赫 8 24.40 24.28 24.382.02.53 - 4 5 4 42 9/2熱似驕陽
4/6 17/10/26 120 G1 英國冠軍錦標 英雅士谷 1993 右 好 133宋文赫 1 - - - 2.04.22 - - - - 46 12/1監察官
2 港邊小區 游孝廉 薛凱華 (1) 126 磅
1/10 15/5/26 118 G1 女皇安妮錦標 英雅士谷 1600 右 好 126薛凱華 3 - - - 1.38.10 - 3 2 1 11 5/1對手
3/12 10/8/26 116 G1 薩塞克斯錦標 英古活 1600 右 好 126薛凱華 5 - - - 1.37.50 - 5 4 3 32 7/1對手
"""


def test_visitor_with_hk_starts_is_bit_identical_to_origin_main(tmp_path, monkeypatch):
    """Opus 拍板鎖定：有香港往績嘅外隊馬（例港邊小區 4 場）喺開關 True／False 下一個 bit 都唔變。"""
    from hkjc_racing_engine import foreign_shadow

    (tmp_path / '12-13 全日出賽馬匹資料 (PDF).md').write_text(SAMPLE_PDF_OVERSEAS, encoding='utf-8')
    base = {
        '2': _scored_horse('港邊小區', 'K902', 'VIS', 4, _full_matrix({'stability': 68.5, 'form_line': 60.0}), debut=False),
        '3': _scored_horse('本地馬', 'J101', 'PPG', 12, _full_matrix({'stability': 70.0}), debut=False),
    }

    def run(flag):
        horses = copy.deepcopy(base)
        monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', flag)
        foreign_shadow.apply(horses, '2026-12-13', history_path=tmp_path / 'none.csv', meeting_dir=tmp_path, race_distance='1600m')
        foreign_scored.apply_live(horses)
        built = foreign_scored.build({'horses': horses})
        return horses, built

    horses_on, built_on = run(True)
    horses_off, built_off = run(False)
    assert horses_on == horses_off
    assert built_on == built_off
    assert 'hk_standard' not in horses_on['2']['python_auto'].get('foreign_live', {})


def test_hk_standard_switch_false_matches_origin_main_for_vis_and_pp(tmp_path, monkeypatch):
    """開關 FOREIGN_HK_STANDARD = False：VIS 用舊 EXP-20261212-01、零港績 PP 完全唔郁。"""
    from hkjc_racing_engine import foreign_shadow

    (tmp_path / '12-13 全日出賽馬匹資料 (PDF).md').write_text(SAMPLE_PDF_OVERSEAS, encoding='utf-8')
    pp_overseas = [
        {'date': '15/10/2026', 'distance': '2000', 'class_level': 'G2', 'rank': '1/10', 'placing': '1', 'field_size': '10', 'margin': '0'},
        {'date': '10/09/2026', 'distance': '2000', 'class_level': 'G3', 'rank': '2/12', 'placing': '2', 'field_size': '12', 'margin': '1'},
    ]
    horses = {
        '1': _scored_horse('旋律套曲', 'L801', 'VIS', 0, _full_matrix({'stability': 59.1}), debut=True),
        '3': _scored_horse('新入口PP', 'L301', 'PP', 0, _full_matrix({'stability': 74.0, 'trainer_signal': 73.0}), debut=False, overseas=pp_overseas),
    }
    pp_before = copy.deepcopy(horses['3'])

    monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', False)
    foreign_shadow.apply(horses, '2026-12-13', history_path=tmp_path / 'none.csv', meeting_dir=tmp_path, race_distance='2000m')
    old_dims = copy.deepcopy(horses['1']['foreign_assessment']['dimensions'])
    foreign_scored.apply_live(horses)
    built = foreign_scored.build({'horses': horses})

    assert horses['1']['python_auto']['matrix_scores']['stability'] == old_dims['stability']['score']
    assert horses['1']['python_auto']['matrix_scores']['distance_fit'] == old_dims['distance_fit']['score']
    assert 'shadow_old' not in horses['1']['python_auto']['foreign_live']
    assert 'shadow_neutral' not in horses['1']['python_auto']['foreign_live']
    assert 'formsheet_rows' not in horses['1']['foreign_assessment']
    assert set(built['horses']) == {'1'}
    # 零港績 PP 在開關 False 下完全唔受影響（只剔除臨時標記後一致）
    assert horses['3'] == pp_before


def test_hk_standard_live_and_shadows_for_zero_hk_vis_and_pp(tmp_path, monkeypatch):
    """開關 True：香港 0 場 VIS 與 PP 用香港標準 stability／distance_fit、賽績線維持 CLASS_LINE、
    段速中性、shadow_old 與 shadow_neutral 寫入 foreign_live 唔入分；有港績 PP 唔受影響。"""
    from hkjc_racing_engine import foreign_shadow

    (tmp_path / '12-13 全日出賽馬匹資料 (PDF).md').write_text(SAMPLE_PDF_OVERSEAS, encoding='utf-8')
    pp_overseas = [
        {'date': '15/10/2026', 'distance': '2000', 'class_level': 'G2', 'rank': '1/10', 'placing': '1', 'field_size': '10', 'margin': '0'},
        {'date': '10/09/2026', 'distance': '2000', 'class_level': 'G3', 'rank': '2/12', 'placing': '2', 'field_size': '12', 'margin': '1'},
    ]
    horses = {
        '1': _scored_horse('旋律套曲', 'L801', 'VIS', 0, _full_matrix({'stability': 59.1}), debut=True),
        '3': _scored_horse('新入口PP', 'L301', 'PP', 0, _full_matrix({'stability': 74.0, 'trainer_signal': 73.0}), debut=False, overseas=pp_overseas),
        '4': _scored_horse('舊入口PP', 'K201', 'PP', 8, _full_matrix({'stability': 65.0, 'trainer_signal': 71.0}), debut=False, overseas=pp_overseas),
        '5': _scored_horse('本地馬', 'J101', 'PPG', 15, _full_matrix({'stability': 66.0}), debut=False),
    }
    pp_local_before = copy.deepcopy(horses['4'])

    monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', True)
    foreign_shadow.apply(horses, '2026-12-13', history_path=tmp_path / 'none.csv', meeting_dir=tmp_path, race_distance='2000m')
    vis_old_dims = copy.deepcopy(horses['1']['foreign_assessment']['dimensions'])
    vis_hk = foreign_scored.hk_standard_dimensions(horses['1'])
    pp_hk = foreign_scored.hk_standard_dimensions(horses['3'])

    foreign_scored.apply_live(horses)
    built = foreign_scored.build({'horses': horses})

    # 1. VIS (0 HK starts)
    vis_auto = horses['1']['python_auto']
    assert vis_auto['matrix_scores']['stability'] == vis_hk['stability']['score']
    assert vis_auto['matrix_scores']['distance_fit'] == vis_hk['distance_fit']['score'] == 81.42
    assert vis_auto['matrix_scores']['form_line'] == vis_old_dims['form_line']['score']
    assert vis_auto['matrix_scores']['sectional'] == 60.0
    assert vis_auto['feature_scores']['form_score'] == vis_hk['stability']['form_score']
    assert vis_auto['feature_scores']['consistency_score'] == vis_hk['stability']['consistency_score']
    assert vis_auto['distance_suitability_adjustment']['raw_adjustment'] == pytest.approx(0.4284, abs=1e-5)
    assert vis_auto['foreign_live']['hk_standard'] is True
    assert vis_auto['foreign_live']['shadow_old']['dimensions']['stability'] == vis_old_dims['stability']['score']
    assert vis_auto['foreign_live']['shadow_old']['dimensions']['distance_fit'] == vis_old_dims['distance_fit']['score']
    assert vis_auto['foreign_live']['shadow_neutral']['raw'] == pytest.approx(vis_auto['foreign_live']['neutral_raw'])
    assert vis_auto['foreign_live']['shadow_old']['raw'] != pytest.approx(vis_auto['ability_score_raw'])

    # 2. PP (0 HK starts)
    pp_auto = horses['3']['python_auto']
    assert pp_auto['matrix_scores']['stability'] == pp_hk['stability']['score']
    assert pp_auto['matrix_scores']['distance_fit'] == pp_hk['distance_fit']['score'] == 81.42
    assert pp_auto['matrix_scores']['trainer_signal'] == 73.0   # 本地騎練分唔被蓋走
    assert pp_auto['matrix_scores']['sectional'] == 60.0
    assert pp_auto['foreign_live']['hk_standard'] is True
    assert 'shadow_old' in pp_auto['foreign_live'] and 'shadow_neutral' in pp_auto['foreign_live']
    assert pp_auto['foreign_live']['shadow_neutral']['raw'] < pp_auto['foreign_live']['shadow_old']['raw']
    assert '1' in built['horses'] and '3' in built['horses']
    assert '4' not in built['horses'] and '5' not in built['horses']

    # 3. PP (8 HK starts) 完全唔受影響
    assert horses['4'] == pp_local_before


def test_local_horse_with_undated_overseas_rows_matches_origin_main(tmp_path, monkeypatch):
    """Opus 規則 1：本地馬（包括有港績 PP／PPG 帶冇日期 pdf_overseas_races）行為同 origin/main 完全一樣。"""
    from hkjc_racing_engine import foreign_shadow
    from hkjc_racing_engine.engine_core import RacingEngine

    race_ctx = {'distance': '2000m', 'race_date': '2026-12-13', 'venue': 'ST'}

    def make_local():
        return {
            'horse_name': '本地舊入口PP',
            'horse_code': 'K205',
            'jockey': '未知騎師ABC',
            'trainer': '未知練馬師ABC',
            'hk_starts': 2,
            'career_race_starts': 2,
            'is_debut': False,
            'career_tag': 'ESTABLISHED',
            'last_6_finishes': '5-6',
            'foreign_assessment': {'import_category': 'PP'},
            '_data': {
                'hk_starts': 2,
                'pdf_overseas_races': [
                    {'date': '', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
                ],
            },
        }

    direct = make_local()
    direct_auto = RacingEngine(direct, race_ctx).analyze_horse()
    # 冇日期 row 喺本地馬照舊被 FormScorer／JockeyScorer／TrainerScorer 讀取（唔受外隊馬截點影響）
    assert direct_auto['feature_scores']['jockey_score'] == 85.0
    assert direct_auto['feature_scores']['trainer_score'] == 85.0
    assert direct_auto['feature_scores']['form_score'] > 60.0

    for flag in (False, True):
        monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', flag)
        local_h = make_local()
        field = {'1': local_h}
        foreign_shadow.truncate_foreign_overseas_rows(field, '2026-12-13')
        assert len(local_h['_data']['pdf_overseas_races']) == 1
        local_h['python_auto'] = RacingEngine(local_h, race_ctx).analyze_horse()
        foreign_shadow.apply(field, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
        foreign_scored.apply_live(field)
        assert local_h['python_auto']['feature_scores'] == direct_auto['feature_scores']
        assert local_h['python_auto']['matrix_scores'] == direct_auto['matrix_scores']
        assert local_h['python_auto']['ability_score_raw'] == direct_auto['ability_score_raw']


def test_same_day_and_future_g1_rows_do_not_leak_into_any_dimension(tmp_path, monkeypatch):
    """Opus 規則 2：經單一入口 `pre_race_rows`／`truncate_foreign_overseas_rows` 截斷後，同日／未來／冇日期 G1 row 唔會洩入任何維度。"""
    from hkjc_racing_engine import foreign_shadow
    from hkjc_racing_engine.engine_core import RacingEngine

    race_ctx = {'distance': '2000m', 'race_date': '2026-12-13', 'venue': 'ST'}
    past_rows = [
        {'date': '2026-10-15', 'rank': '4/12', 'class_level': 'G3', 'distance': '2000', 'margin': '2.5'},
        {'date': '2026-09-10', 'rank': '5/12', 'class_level': 'G3', 'distance': '2000', 'margin': '3.0'},
    ]
    leaked_rows = [
        {'date': '2026-12-13', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
        {'date': '2026-12-20', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
        {'date': '', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
    ]

    def build_horse(cat, code, debut, extra):
        return {
            'horse_name': f'無名外隊_{cat}',
            'horse_code': code,
            'jockey': '未知海外騎師XYZ',
            'trainer': '未知海外練馬師XYZ',
            'hk_starts': 0,
            'career_race_starts': 0,
            'is_debut': debut,
            'career_tag': 'DEBUT' if debut else 'ESTABLISHED',
            'last_6_finishes': 'N/A',
            'foreign_assessment': {'import_category': cat, 'international_rating': 112},
            '_data': {'hk_starts': 0, 'pdf_overseas_races': copy.deepcopy(past_rows + extra)},
        }

    for cat, code, debut in [('VIS', 'M909', True), ('PP', 'L309', False)]:
        for flag in (True, False):
            monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', flag)
            clean_field = {'1': build_horse(cat, code, debut, [])}
            polluted_field = {'1': build_horse(cat, code, debut, leaked_rows)}
            foreign_shadow.truncate_foreign_overseas_rows(clean_field, '2026-12-13')
            foreign_shadow.truncate_foreign_overseas_rows(polluted_field, '2026-12-13')
            clean_h, polluted_h = clean_field['1'], polluted_field['1']
            clean_h['python_auto'] = RacingEngine(clean_h, race_ctx).analyze_horse()
            polluted_h['python_auto'] = RacingEngine(polluted_h, race_ctx).analyze_horse()

            assert polluted_h['python_auto']['feature_scores'] == clean_h['python_auto']['feature_scores']
            assert polluted_h['python_auto']['matrix_scores'] == clean_h['python_auto']['matrix_scores']
            assert polluted_h['python_auto']['ability_score_raw'] == clean_h['python_auto']['ability_score_raw']
            # 未知騎師喺 G3 往績下應為 70（不可被同日／未來／無日期 G1 拉上 85）；段速不可被拉上 66
            assert polluted_h['python_auto']['feature_scores']['jockey_score'] == 70.0
            assert polluted_h['python_auto']['feature_scores']['trainer_score'] == 75.0
            assert polluted_h['python_auto']['feature_scores']['speed_score'] == 60.0

            foreign_shadow.apply(clean_field, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
            foreign_shadow.apply(polluted_field, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
            foreign_scored.apply_live(clean_field)
            foreign_scored.apply_live(polluted_field)
            assert polluted_h['python_auto']['matrix_scores'] == clean_h['python_auto']['matrix_scores']
            assert polluted_h['python_auto']['ability_score_raw'] == clean_h['python_auto']['ability_score_raw']


def test_zero_hk_pp_only_same_day_future_undated_stays_neutral_60(tmp_path, monkeypatch):
    """Opus 規則 3：零港績 PP 只有同日／未來／無日期往績 → 照寫截點（空 list），所有維度中性 60，絕唔退讀原表。"""
    from hkjc_racing_engine import foreign_shadow
    from hkjc_racing_engine.engine_core import RacingEngine

    monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', True)
    race_ctx = {'distance': '2000m', 'race_date': '2026-12-13', 'venue': 'ST'}
    bad_rows = [
        {'date': '2026-12-13', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
        {'date': '2026-12-20', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
        {'date': '', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
        {'date': '-', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
    ]

    def make_pp():
        return {
            'horse_name': '無有效往績PP',
            'horse_code': 'L399',
            'jockey': '未知海外騎師XYZ',
            'trainer': '未知海外練馬師XYZ',
            'hk_starts': 0,
            'career_race_starts': 0,
            'is_debut': False,
            'career_tag': 'ESTABLISHED',
            'last_6_finishes': 'N/A',
            'foreign_assessment': {'import_category': 'PP', 'international_rating': 110},
            '_data': {'hk_starts': 0, 'pdf_overseas_races': copy.deepcopy(bad_rows)},
        }

    # Path A：完整流程（單一入口截斷 → RacingEngine → foreign_shadow.apply → foreign_scored.apply_live）
    pp_a = make_pp()
    field_a = {'1': pp_a}
    foreign_shadow.truncate_foreign_overseas_rows(field_a, '2026-12-13')
    pp_a['python_auto'] = RacingEngine(pp_a, race_ctx).analyze_horse()
    foreign_shadow.apply(field_a, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
    assert pp_a['foreign_assessment']['formsheet_rows'] == []
    assert pp_a['foreign_assessment']['race_date'] == '2026-12-13'
    assert foreign_scored.hk_standard_dimensions(pp_a) == {}
    foreign_scored.apply_live(field_a)
    for dim in ('stability', 'distance_fit', 'form_line', 'sectional'):
        assert pp_a['python_auto']['matrix_scores'][dim] == 60.0
    assert pp_a['python_auto']['feature_scores']['form_score'] == 60.0
    assert pp_a['python_auto']['feature_scores']['speed_score'] == 60.0
    assert pp_a['python_auto']['feature_scores']['jockey_score'] == 60.0
    assert pp_a['python_auto']['feature_scores']['trainer_score'] == 60.0

    # Path B：即使外部繞過前置截斷，原表仍留住 bad_rows，apply 亦照寫空截點、apply_live 唔會退讀原表（防 60→89.33）
    pp_b = make_pp()
    pp_b['python_auto'] = RacingEngine(pp_b, race_ctx).analyze_horse()
    field_b = {'1': pp_b}
    foreign_shadow.apply(field_b, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
    assert pp_b['foreign_assessment']['formsheet_rows'] == []
    assert foreign_scored.hk_standard_dimensions(pp_b) == {}
    foreign_scored.apply_live(field_b)
    for dim in ('stability', 'distance_fit', 'form_line', 'sectional'):
        assert pp_b['python_auto']['matrix_scores'][dim] == 60.0


def test_hk_standard_forces_sectional_neutral_and_provenance(tmp_path, monkeypatch):
    """Opus 規則 2：外隊馬香港標準路徑 sectional／speed 一律 60、provenance=foreign_neutral_policy。"""
    from hkjc_racing_engine import foreign_shadow
    from hkjc_racing_engine.engine_core import RacingEngine

    monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', True)
    race_ctx = {'distance': '2000m', 'race_date': '2026-12-13', 'venue': 'ST'}
    past_g1 = [
        {'date': '2026-10-15', 'rank': '1/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
        {'date': '2026-09-10', 'rank': '2/12', 'class_level': 'G1', 'distance': '2000', 'margin': '0.5'},
    ]
    for code, cat, debut in [('M910', 'VIS', True), ('L310', 'PP', False)]:
        h = {
            'horse_name': f'外隊_{cat}',
            'horse_code': code,
            'hk_starts': 0,
            'career_race_starts': 0,
            'is_debut': debut,
            'career_tag': 'DEBUT' if debut else 'ESTABLISHED',
            'last_6_finishes': 'N/A',
            'foreign_assessment': {'import_category': cat, 'international_rating': 118},
            '_data': {
                'hk_starts': 0,
                'pdf_overseas_races': copy.deepcopy(past_g1),
                'first_section_min_delta': -0.5,
                'sectional_ft': {'points': 5.0, 'first_v': 0.3, 'total_v': 0.4},
            },
        }
        h['python_auto'] = RacingEngine(h, race_ctx).analyze_horse()
        field = {'1': h}
        foreign_shadow.apply(field, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
        foreign_scored.apply_live(field)
        auto = h['python_auto']
        assert auto['feature_scores']['speed_score'] == 60.0
        assert auto['matrix_scores']['sectional'] == 60.0
        assert auto['score_provenance']['speed_score'] == 'foreign_neutral_policy'
        assert auto['score_provenance']['sectional'] == 'foreign_neutral_policy'


def test_odds_41_vs_49_never_changes_stability(tmp_path):
    """Opus 規則 4：兩段走位格式（含 `- 6 5 4 41.0`）下，賠率 41.0 vs 49.0 絕不可改變 stability 分。"""
    from hkjc_racing_engine import foreign_shadow

    pdf_tpl = (
        "1 測試馬 馬房 騎師 (1) 122 磅\n"
        "4/16 23/11/25 - - 三捷馬賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 33.60 - 6 5 42 {odds}冠軍馬\n"
        "4/16 23/10/25 - - 三捷馬賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 - 6 5 4 {odds}\n"
    )
    rows_41 = foreign_shadow.formsheet_rows(pdf_tpl.format(odds='41.0'), 1, '測試馬', '2026-12-13')
    rows_49 = foreign_shadow.formsheet_rows(pdf_tpl.format(odds='49.0'), 1, '測試馬', '2026-12-13')
    assert [r.get('beaten_lengths') for r in rows_41] == [2.0, None]
    assert [r.get('beaten_lengths') for r in rows_49] == [2.0, None]

    dims_41 = foreign_scored.hk_standard_dimensions(
        {'horse_code': 'M911', 'import_category': 'VIS'},
        rows=rows_41, race_distance='1200m', race_date='2026-12-13',
    )
    dims_49 = foreign_scored.hk_standard_dimensions(
        {'horse_code': 'M911', 'import_category': 'VIS'},
        rows=rows_49, race_distance='1200m', race_date='2026-12-13',
    )
    assert dims_41['stability']['score'] == dims_49['stability']['score']


def test_random_trailing_odds_property_never_changes_any_hk_standard_score(tmp_path, monkeypatch):
    """Opus 規則 4 property test：隨機改行尾賠率數字，外隊馬香港標準全部維度與總分完全不變。"""
    import random
    from hkjc_racing_engine import foreign_shadow
    from hkjc_racing_engine.engine_core import RacingEngine

    monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', True)
    rng = random.Random(20261214)
    odds_samples = ['41.0', '49.0', '41', '49', '4.1', '49.9', '41/2', 'EvensF']
    for _ in range(25):
        n = rng.randint(1, 300)
        d = rng.randint(0, 9)
        odds_samples.append(rng.choice([f'{n}.{d}', str(n), f'{n}/{rng.randint(1, 9)}', f'{n}.{d}冠軍馬']))

    pdf_tpl = (
        "1 測試馬 馬房 騎師 (1) 122 磅\n"
        "4/16 23/11/25 105 G2 三捷馬賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 - 6 5 4 {o1}\n"
        "4/16 23/10/25 104 G2 三捷馬賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 33.60 - 6 5 4 {o2}\n"
        "4/16 23/09/25 103 G2 三捷馬賽 日京都 1200 右 好快 121武豊 7 23.20 22.20 22.601.08.00 - 6 5 42 {o3}\n"
    )
    race_ctx = {'distance': '1200m', 'race_date': '2026-12-13', 'venue': 'ST'}

    def run_for_odds(tag, o1, o2, o3):
        mdir = tmp_path / f'odds_{tag}'
        mdir.mkdir(exist_ok=True)
        (mdir / '12-13 全日出賽馬匹資料 (PDF).md').write_text(
            pdf_tpl.format(o1=o1, o2=o2, o3=o3), encoding='utf-8',
        )
        h = {
            'horse_name': '測試馬', 'horse_code': 'M915', 'hk_starts': 0, 'career_race_starts': 0,
            'is_debut': True, 'career_tag': 'DEBUT', 'last_6_finishes': 'N/A',
            'foreign_assessment': {'import_category': 'VIS', 'international_rating': 115},
            '_data': {'hk_starts': 0, 'pdf_overseas_races': []},
        }
        h['python_auto'] = RacingEngine(h, race_ctx).analyze_horse()
        field = {'1': h}
        foreign_shadow.apply(field, '2026-12-13', history_path=tmp_path / 'none.csv', meeting_dir=mdir, race_distance='1200m')
        foreign_scored.apply_live(field)
        return h['python_auto']['ability_score_raw'], h['python_auto']['matrix_scores']

    base_raw, base_matrix = run_for_odds('base', '41.0', '41.0', '41.0')
    for idx in range(len(odds_samples)):
        o1 = odds_samples[idx]
        o2 = odds_samples[(idx * 7 + 3) % len(odds_samples)]
        o3 = odds_samples[(idx * 11 + 5) % len(odds_samples)]
        cur_raw, cur_matrix = run_for_odds(idx, o1, o2, o3)
        assert cur_raw == base_raw
        assert cur_matrix == base_matrix


def test_shadow_old_matches_baseline_end_to_end_with_sectional_clawback(tmp_path, monkeypatch):
    """Opus 規則 6：shadow_old 還原 route_fit（±0.03）同段速置中，與 parity 基準（FOREIGN_HK_STANDARD=False）差 < 1e-9。"""
    from hkjc_racing_engine import foreign_shadow, performance_figure as pf
    from hkjc_racing_engine.engine_core import RacingEngine

    (tmp_path / '12-13 全日出賽馬匹資料 (PDF).md').write_text(SAMPLE_PDF_OVERSEAS, encoding='utf-8')
    race_ctx = {'distance': '2000m', 'race_date': '2026-12-13', 'venue': 'ST'}
    vis_overseas = [
        {'date': '2026-10-17', 'rank': '1/8', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
    ]
    vis_nodist_overseas = [
        {'date': '2026-10-10', 'rank': '1/10', 'class_level': 'G1', 'distance': '1200', 'margin': '0'},
        {'date': '2026-09-05', 'rank': '2/10', 'class_level': 'G2', 'distance': '1200', 'margin': '0.5'},
    ]
    pp_overseas = [
        {'date': '2026-10-15', 'rank': '1/10', 'class_level': 'G1', 'distance': '2000', 'margin': '0'},
        {'date': '2026-09-10', 'rank': '2/12', 'class_level': 'G2', 'distance': '2000', 'margin': '1'},
    ]

    def run_pipeline(flag):
        monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', flag)
        horses = {
            '1': {
                'horse_name': '旋律套曲', 'horse_code': 'L801', 'hk_starts': 0, 'career_race_starts': 0,
                'is_debut': True, 'career_tag': 'DEBUT', 'last_6_finishes': 'N/A',
                'foreign_assessment': {'import_category': 'VIS', 'international_rating': 125},
                '_data': {
                    'hk_starts': 0, 'best_distance': '未跑過',
                    'pdf_overseas_races': copy.deepcopy(vis_overseas),
                },
            },
            '2': {
                'horse_name': '短途訪客', 'horse_code': 'L802', 'hk_starts': 0, 'career_race_starts': 0,
                'is_debut': True, 'career_tag': 'DEBUT', 'last_6_finishes': 'N/A',
                'foreign_assessment': {'import_category': 'VIS', 'international_rating': 118},
                '_data': {
                    'hk_starts': 0, 'best_distance': '未跑過',
                    'pdf_overseas_races': copy.deepcopy(vis_nodist_overseas),
                },
            },
            '3': {
                'horse_name': '新入口PP', 'horse_code': 'L301', 'hk_starts': 0, 'career_race_starts': 0,
                'is_debut': False, 'career_tag': 'ESTABLISHED', 'last_6_finishes': 'N/A',
                'foreign_assessment': {'import_category': 'PP', 'international_rating': 115},
                '_data': {
                    'hk_starts': 0, 'best_distance': '未跑過',
                    'pdf_overseas_races': copy.deepcopy(pp_overseas),
                },
            },
            '5': {
                'horse_name': '本地馬', 'horse_code': 'J101', 'hk_starts': 10, 'career_race_starts': 10,
                'is_debut': False, 'career_tag': 'ESTABLISHED', 'last_6_finishes': '2-3-1-4',
                'season_stats': '季內 (1-1-1-1) | 同程 (1-1-1-1)',
                '_data': {
                    'hk_starts': 10, 'raw_l400': '22.30',
                    'finish_time_adj_level': '✅ 仍具競爭力 (近 3 仗修正平均: -0.20s)',
                    'season_stats_line': '季內 (1-1-1-1) | 同程 (1-1-1-1)',
                },
            },
        }
        foreign_shadow.truncate_foreign_overseas_rows(horses, '2026-12-13')
        for h in horses.values():
            h['python_auto'] = RacingEngine(h, race_ctx).analyze_horse()
        # 套用表現數字嘅段速全場置中（無需外部賽果庫）
        secs = [float(h['python_auto']['matrix_scores']['sectional']) for h in horses.values()]
        mean_sec = sum(secs) / len(secs)
        for h, sc in zip(horses.values(), secs):
            delta = round(-pf.SECTIONAL_WEIGHT * (sc - mean_sec), 4)
            h['python_auto']['performance_figure_delta'] = delta
            h['python_auto']['performance_figure'] = {'sectional_removed': delta}
            h['python_auto']['ability_score_raw'] = round(h['python_auto']['ability_score_raw'] + delta, 4)

        foreign_shadow.apply(horses, '2026-12-13', history_path=tmp_path / 'none.csv', meeting_dir=tmp_path, race_distance='2000m')
        foreign_scored.apply_live(horses)
        ranked = sorted(horses.items(), key=lambda kv: (-kv[1]['python_auto']['ability_score_raw'], int(kv[0])))
        for rank, (_k, h) in enumerate(ranked, 1):
            h['python_auto']['rank'] = rank
        return horses

    base = run_pipeline(False)
    live = run_pipeline(True)
    arm_scores = foreign_scored.build({'horses': live})['arm_scores']
    assert set(arm_scores['old']) == set(live)
    for number in live:
        assert arm_scores['old'][number] == pytest.approx(base[number]['python_auto']['ability_score_raw'])
        assert arm_scores['new'][number] == pytest.approx(live[number]['python_auto']['ability_score_raw'])

    # 基準中 route_fit（-1.5 = -0.03）同海外上名段速全部生效；HK 標準中強制段速 60、冇同程往績清走 route_fit
    assert base['3']['python_auto']['distance_suitability_adjustment']['route_fit_points'] == -1.5
    assert base['2']['python_auto']['matrix_scores']['distance_fit'] == 58.5
    assert live['2']['python_auto']['matrix_scores']['distance_fit'] == 60.0
    assert live['2']['python_auto']['distance_suitability_adjustment']['raw_adjustment'] == 0.0
    assert base['1']['python_auto']['matrix_scores']['sectional'] == 66.0
    assert base['3']['python_auto']['matrix_scores']['sectional'] == 70.0
    assert live['1']['python_auto']['matrix_scores']['sectional'] == 60.0
    assert live['2']['python_auto']['matrix_scores']['sectional'] == 60.0
    assert live['3']['python_auto']['matrix_scores']['sectional'] == 60.0
    # shadow_old 與基準精確相等（容差 1e-9，含 route_fit ±0.03 與段速置中）
    for key in ('1', '2', '3'):
        assert live[key]['python_auto']['foreign_live']['shadow_old']['raw'] == pytest.approx(
            base[key]['python_auto']['ability_score_raw'], abs=1e-9)
        assert live[key]['python_auto']['foreign_live']['shadow_old']['rank'] == base[key]['python_auto']['rank']


def test_shadow_neutral_recentres_sectional_clawback_like_main_neutral(tmp_path, monkeypatch):
    """Opus 規則 4：shadow_neutral 必須重算全場段速置中（同 main 中性路徑一樣）。"""
    from hkjc_racing_engine import foreign_shadow, performance_figure as pf

    monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', True)
    pp_overseas = [
        {'date': '15/10/2026', 'distance': '2000', 'class_level': 'G2', 'rank': '1/10', 'placing': '1', 'field_size': '10', 'margin': '0'},
        {'date': '10/09/2026', 'distance': '2000', 'class_level': 'G3', 'rank': '2/12', 'placing': '2', 'field_size': '12', 'margin': '1'},
    ]
    horses = {
        '3': _scored_horse('新入口PP', 'L301', 'PP', 0, _full_matrix({'stability': 74.0, 'sectional': 66.0}), debut=False, overseas=pp_overseas),
        '5': _scored_horse('本地馬', 'J101', 'PPG', 15, _full_matrix({'stability': 66.0, 'sectional': 70.0}), debut=False),
    }
    for h in horses.values():
        h['python_auto']['performance_figure_delta'] = 0.0
        h['python_auto']['performance_figure'] = {'sectional_removed': 0.0}
    pp_before_raw = horses['3']['python_auto']['ability_score_raw']

    foreign_shadow.apply(horses, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
    foreign_scored.apply_live(horses)

    # PP 中性化：stability 74→60、sectional 66→60；全場段速場均 68→65，
    # 段速置中修正 = -SECTIONAL_WEIGHT * ((60 - 65) - (66 - 68)) = +3 * SECTIONAL_WEIGHT。
    expected_pp_neutral = (
        pp_before_raw
        + scoring.MATRIX_WEIGHTS['stability'] * (60.0 - 74.0)
        + scoring.MATRIX_WEIGHTS['sectional'] * (60.0 - 66.0)
        - pf.SECTIONAL_WEIGHT * ((60.0 - 65.0) - (66.0 - 68.0))
    )
    pp_shadow_neutral = horses['3']['python_auto']['foreign_live']['shadow_neutral']
    assert pp_shadow_neutral['raw'] == pytest.approx(expected_pp_neutral, abs=1e-5)
    # live 段速亦必須強制回到 60.0
    assert horses['3']['python_auto']['matrix_scores']['sectional'] == 60.0
    assert horses['3']['python_auto']['score_provenance']['speed_score'] == 'foreign_neutral_policy'


def test_hk_standard_syncs_display_evidence_signal_symbol_tone(tmp_path, monkeypatch):
    """Opus 規則 5：distance_fit／stability 嘅 evidence、signal、symbol、tone 跟新分同步，唔准留「初出馬未有同程正式賽績」。"""
    from hkjc_racing_engine import foreign_shadow
    from hkjc_racing_engine.engine_core import RacingEngine

    monkeypatch.setattr(foreign_scored, 'FOREIGN_HK_STANDARD', True)
    (tmp_path / '12-13 全日出賽馬匹資料 (PDF).md').write_text(SAMPLE_PDF_OVERSEAS, encoding='utf-8')

    # Case 1：有海外同程（2000m）上名
    race_ctx = {'distance': '2000m', 'race_date': '2026-12-13', 'venue': 'ST'}
    vis = {
        'horse_name': '旋律套曲', 'horse_code': 'L801', 'hk_starts': 0, 'career_race_starts': 0,
        'is_debut': True, 'career_tag': 'DEBUT', 'last_6_finishes': 'N/A',
        'foreign_assessment': {'import_category': 'VIS', 'international_rating': 125},
        '_data': {'hk_starts': 0, 'pdf_overseas_races': []},
    }
    vis['python_auto'] = RacingEngine(vis, race_ctx).analyze_horse()
    assert '初出馬未有同程正式賽績' in vis['python_auto']['matrix_reasoning']['distance_fit']['evidence']
    assert vis['python_auto']['distance_suitability_adjustment']['signal'] == 'debut_neutral'

    horses = {'1': vis}
    foreign_shadow.apply(horses, '2026-12-13', history_path=tmp_path / 'none.csv', meeting_dir=tmp_path, race_distance='2000m')
    foreign_scored.apply_live(horses)
    auto = vis['python_auto']

    for dim in ('stability', 'distance_fit'):
        r = auto['matrix_reasoning'][dim]
        disp = auto['matrix_scores_display'][dim]
        assert r['score'] == disp
        assert r['score_raw'] == round(auto['matrix_scores'][dim], 2)
        assert r['symbol'] == scoring.score_band(disp) == auto['matrix'][dim]
        assert r['tone'] == scoring.matrix_score_tone(disp)
        assert '初出馬未有同程正式賽績' not in str(r['evidence'])
        assert '初出馬未有同程正式賽績' not in str(r['text'])
    assert auto['distance_suitability_adjustment']['signal'] == 'same_distance_placed'
    assert '初出馬未有同程正式賽績' not in str(auto['distance_suitability_adjustment']['note'])
    assert auto['matrix_reasoning']['distance_fit']['symbol'] != '➖'
    assert auto['matrix_reasoning']['distance_fit']['tone'] != '中性'

    # Case 2：已轉普通馬權重但海外冇跑過今場路程（1200m 跑 2000m）→ signal=neutral，唔再寫「初出馬未有同程正式賽績」
    vis_nodist = {
        'horse_name': '短途訪客', 'horse_code': 'M912', 'hk_starts': 0, 'career_race_starts': 0,
        'is_debut': True, 'career_tag': 'DEBUT', 'last_6_finishes': 'N/A',
        'foreign_assessment': {'import_category': 'VIS', 'international_rating': 115},
        '_data': {
            'hk_starts': 0,
            'pdf_overseas_races': [
                {'date': '2026-10-01', 'rank': '1/12', 'class_level': 'G1', 'distance': '1200', 'margin': '0'},
                {'date': '2026-09-01', 'rank': '2/12', 'class_level': 'G2', 'distance': '1200', 'margin': '0.5'},
            ],
        },
    }
    vis_nodist['python_auto'] = RacingEngine(vis_nodist, race_ctx).analyze_horse()
    horses2 = {'1': vis_nodist}
    foreign_shadow.apply(horses2, '2026-12-13', history_path=tmp_path / 'none.csv', race_distance='2000m')
    foreign_scored.apply_live(horses2)
    auto2 = vis_nodist['python_auto']
    assert auto2['distance_suitability_adjustment']['signal'] == 'neutral'
    assert '初出馬未有同程正式賽績' not in str(auto2['distance_suitability_adjustment']['note'])
    assert '初出馬未有同程正式賽績' not in str(auto2['matrix_reasoning']['distance_fit']['evidence'])
    assert '初出馬未有同程正式賽績' not in str(auto2['matrix_reasoning']['distance_fit']['text'])


def test_history_unverified_zero_start_pp_is_not_hk_standard_eligible():
    """Astra r3：Facts 核實唔到往績（HISTORY_UNVERIFIED）唔等於香港 0 場，維持現行。"""
    base = {'horse_name': 'X', 'hk_starts': 0, 'foreign_assessment': {'import_category': 'PP'}}
    assert foreign_scored.is_hk_standard_eligible(dict(base, career_tag='ESTABLISHED')) in (True, False)
    assert foreign_scored.is_hk_standard_eligible(dict(base, career_tag='HISTORY_UNVERIFIED')) is False
    assert foreign_scored.is_hk_standard_eligible(dict(base, _data={'career_tag': 'HISTORY_UNVERIFIED'})) is False


def test_paper_leaves_official_untouched_and_records_both_ranks(monkeypatch):
    from hkjc_racing_engine import barrier_trial
    horses = {'1': horse('J801', 60.0, 3, {'stability': 60.0}, 80),
              '2': horse('J101', 61.0, 1, {'stability': 60.0}, None)}
    before = copy.deepcopy(horses)
    # 試閘分喺名次記低之後先加：唔可以影響 neutral_rank／paper_rank
    monkeypatch.setattr(barrier_trial, 'apply', lambda hs, rc: hs['2']['python_auto'].update(
        ability_score_raw=1.0, _foreign_neutral_raw=1.0))
    out = foreign_scored.paper(horses, {})
    assert horses == before
    assert out['paper_only'] is True and set(out['horses']) == {'1'}
    row = out['horses']['1']
    assert (row['neutral_rank'], row['paper_rank']) == (2, 1)
    assert row['replaced_dimensions'] == ['stability'] and row['score'] == 80


def test_paper_hk_standard_record_and_full_field_arms(monkeypatch):
    from hkjc_racing_engine import barrier_trial
    monkeypatch.setattr(barrier_trial, 'apply', lambda *_: 0)
    pp = horse('M186', 60.0, 1, {'stability': 60.0, 'distance_fit': 60.0, 'form_line': 60.0, 'sectional': 60.0}, 80)
    pp['foreign_assessment'].update(import_category='PP', race_date='2026-12-13', race_distance='1200m', formsheet_rows=[
        {'date': '2026-10-01', 'finish_position': 1, 'runners': 10, 'distance': 1200, 'rank': '1/10'}])
    out = foreign_scored.paper({'1': pp, '2': horse('J101', 61.0, 2, {'stability': 60.0}, None)}, {})
    row = out['horses']['1']
    assert row['hk_standard'] is True and row['shadow_old'] and row['shadow_neutral']
    assert all(set(out['arm_scores'][arm]) == {'1', '2'} for arm in ('new', 'old', 'neutral'))
    assert 'foreign_live' not in pp['python_auto']
