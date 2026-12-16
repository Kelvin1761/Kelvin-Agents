import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine.visitor import unobserved_trackwork
from hkjc_racing_engine.renderer import _matrix_fact_lines, _matrix_lines
from hkjc_racing_engine.tags import horse_tags


def test_only_explicit_missing_visitor_is_unobserved():
    horse = {'import_category': 'VIS', 'trackwork': {'status': 'missing'}}
    assert unobserved_trackwork(horse)
    assert not unobserved_trackwork({'import_category': 'VIS'})
    assert not unobserved_trackwork({'import_category': 'PP', 'trackwork': {'status': 'missing'}})
    tags = horse_tags('1', horse, {}, runs=[], meta={})
    assert any(t['key'] == 'foreign_trackwork_unobserved' and not t['scored'] for t in tags['note'])
    text = '\n'.join(_matrix_lines(horse, {'matrix_reasoning': {'trackwork': {'text': '操練中斷'}}}))
    assert '未觀測（外隊馬）' in text
    assert '**判讀:** 操練中斷' not in text


def test_formline_reference_discloses_sample_and_missing_proof():
    rows = _matrix_fact_lines('form_line', {'_data': {'formline_strength': '中弱（強組比例 2/9）'}})
    text = '\n'.join(rows)
    assert '有效對手 9 匹' in text
    assert '截點證明' in text and '未提供可核實證明' in text
