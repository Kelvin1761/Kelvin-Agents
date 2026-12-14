import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from investigator_design import LABEL, relabel


def test_design_rules_and_conservative_exclusions():
    f = {'type': 'data_gap', 'field': 'trial_score', 'claim': 'disabled_neutral 60', 'evidence': [{'quote': 'original'}]}
    out = relabel('au', f)
    assert out['label'] == LABEL and out['reason'] == '六場停用' and out['evidence'] == f['evidence']
    for extra in (' observed', ' 5場正式', ' 漏', ' 60.1'):
        assert 'label' not in relabel('au', dict(f, claim=f['claim'] + extra)) if extra != ' 60.1' else 'label' not in relabel('au', dict(f, claim='disabled_neutral 60.1'))
    assert 'label' not in relabel('au', dict(f, count=2))
    assert 'label' not in relabel('au', dict(f, type='extraction_error'))
    assert relabel('hkjc', {'type': 'pre_race_hint', 'field': 'track_going_score', 'claim': 'policy_neutral'})['label'] == LABEL
    assert 'label' not in relabel('hkjc', {'type': 'model_misuse', 'field': 'track_going', 'claim': 'policy_neutral going錯'})


def test_hkjc_formline_78_design_rule():
    for f in (
        {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '賽績線標示中弱卻攞 78 分'},
        {'type': 'pre_race_hint', 'field': 'formline_strength', 'claim': '賽績線弱組攞 78.0'},
        {'type': 'model_misuse', 'field': 'form_line', 'claim': '賽績線強組分數低過弱組'},
        {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱分數高過強'},
    ):
        out = relabel('hkjc', f)
        assert out['label'] == LABEL and out['rule_id'] == 'hk_formline_78'
    for dom, f in (
        ('hkjc', {'type': 'extraction_error', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78'}),
        ('au', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78.5'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78 但重複計對手'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78 且漏計頭馬'}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱卻攞 78', 'count': 2}),
        ('hkjc', {'type': 'model_misuse', 'field': 'formline_strength_score', 'claim': '中弱攞 54 分'}),
    ):
        assert 'label' not in relabel(dom, f)
