import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import confidence_check as audit


def test_different_denominators_remain_separate():
    raw = np.tile([1., 0.5, 1.], (64,12,1))
    raw[::3,:6,:] = 0
    raw[::3,6:,1] = 1.
    result, mean = audit.compare(raw)
    assert mean == [-.5]*6 + [-(64-22)*.5/64]*6
    for values in audit.intervals(result, 512).values():
        assert np.array_equal(np.array(values)[:6], np.full((6,5),-.5))
        assert all(-.5 < row[0] <= row[4] < 0 for row in values[6:])


def test_empty_blocks_are_not_losses():
    raw = np.tile([1., 0.5, 1.], (64,12,1))
    raw[1:,0,:] = 0
    result, _ = audit.compare(raw)
    with pytest.raises(ValueError, match='no opportunities'):
        audit.intervals(result,512)
    with pytest.raises(ValueError, match='multiple'):
        audit.intervals(result,511)


def test_pin_is_for_restricted_sample_not_legacy_data():
    with pytest.raises(ValueError, match='digest'):
        audit.paired_days({'played':[[1,1,1]*6]*352, 'matrix':[[1,1,1]*6]*352})
