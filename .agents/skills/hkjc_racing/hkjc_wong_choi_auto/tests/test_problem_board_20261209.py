"""Regression examples from the 6 December HKJC problem board."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT / '.agents/scripts'))
sys.path.insert(0, str(ROOT / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'))
from hkjc_racing_engine.renderer import _jockey_combo_snapshot


def test_formline_ratio_consistent_across_displays():
    from hkjc_racing_engine.renderer import _formline_table_lines, _matrix_fact_lines
    for label in ('強組比例', '對手強度分／有效對手數'):
        for colon in (':', '：', ''):
            data = {'formline_strength': f'{label}{colon} 1.5/2', 'formline_table': [{'date': '01/01/2023', 'opponents': '甲'}]}
            horse = {'_data': data}
            assert '對手強度分 1.5／有效對手數 2' in '\n'.join(_formline_table_lines(horse))
            assert '強度分 1.5；有效對手 2 匹' in '\n'.join(_matrix_fact_lines('form_line', horse))


def test_scratched_jockey_not_counted_in_recent_distribution():
    block = '''近6場騎師歷史:
| # | 日期 | 騎師 | 名次 | 備注 |
|---|---|---|---|---|
| 1 | 28/10/26 | 何澤堯 | 2 | |
| 2 | 14/12/25 | 艾兆禮 | 0 | 非有效名次 |
'''
    snapshot = str(_jockey_combo_snapshot(block))
    assert '何澤堯1次' in snapshot
    assert '艾兆禮' not in snapshot


def test_old_and_new_formline_labels_display_weighted_scores():
    from hkjc_racing_engine.renderer import _formline_table_lines
    for label in ('強組比例', '對手強度分／有效對手數'):
        horse = {'_data': {'formline_strength': f'極強 ({label}: 15.5/13)',
                           'formline_table': [{'date': '02/12/26', 'opponents': '對手'}]}}
        output = '\n'.join(_formline_table_lines(horse))
        assert '對手強度分 15.5／有效對手數 13' in output
        assert '中 0.5 分' in output


def test_weight_sequence_includes_today_before_history():
    from scrape_hkjc_horse_profile import compute_weight_trend
    result = compute_weight_trend([{'declared_weight': 1267}, {'declared_weight': 1252}], 1253)
    assert result['values'] == [1253, 1267, 1252]
    assert result['detail'] == '今仗較上仗-14lb'
