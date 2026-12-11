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
