import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from au_registered_arm import compile_au_arm, mappable_templates
from au_hypothesis_forward import ARMS


def manifest():
    return {'arm_id': 'au-new', 'dsl': {'domain': 'au', 'template_id': 'days_ind',
            'cohort': ['days:隔 36–89 日'], 'direction': 'model_over', 'params': {}}}


def test_existing_mechanism_is_a_new_arm():
    result = compile_au_arm(manifest())
    assert result.term == ARMS['EXP-20261201-07'].terms[0]
    assert result.same_mechanism_as == 'EXP-20261201-07'
    assert result.arm_id != result.same_mechanism_as
    assert mappable_templates() == ('days_ind',)


@pytest.mark.parametrize(('changes', 'reason'), [
    ({'domain': 'hkjc'}, 'cross-domain'),
    ({'template_id': 'unknown'}, 'unsupported AU template'),
    ({'cohort': ['days:隔 36–89 日', 'other']}, 'exactly one cohort'),
    ({'direction': 'model_under'}, 'model_over'),
])
def test_reject_unsupported(changes, reason):
    obj = copy.deepcopy(manifest())
    obj['dsl'].update(changes)
    with pytest.raises(ValueError, match=reason):
        compile_au_arm(obj)


def test_reject_reuse_old_id():
    obj = manifest()
    obj['arm_id'] = 'EXP-20261201-07'
    with pytest.raises(ValueError, match='new arm ID'):
        compile_au_arm(obj)
