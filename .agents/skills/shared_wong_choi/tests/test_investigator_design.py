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
