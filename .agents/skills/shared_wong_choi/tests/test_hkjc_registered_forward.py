import math

import pytest

from shared_wong_choi import hkjc_registered_forward as forward


def test_paired_probabilities_uses_one_frozen_logit_offset():
    rows = [{'horse_no': 1, 'raw': 70, 'group': True},
            {'horse_no': 2, 'raw': 65, 'group': False},
            {'horse_no': 3, 'raw': 60, 'group': False}]
    result = forward.paired_probabilities(rows, 0.15, -0.1)
    assert sum(row['a'] for row in result) == pytest.approx(1)
    assert sum(row['b'] for row in result) == pytest.approx(1)
    assert result[0]['b'] / result[1]['b'] == pytest.approx(
        result[0]['a'] / result[1]['a'] * math.exp(-0.1))
    assert result[1]['b'] / result[2]['b'] == pytest.approx(result[1]['a'] / result[2]['a'])


@pytest.mark.parametrize('rows', [
    [{'horse_no': 1, 'raw': 1, 'group': True}, {'horse_no': 1, 'raw': 2, 'group': False}],
    [{'horse_no': 1, 'raw': 1, 'group': None}, {'horse_no': 2, 'raw': 2, 'group': False}],
    [{'horse_no': 1, 'raw': float('nan'), 'group': True}, {'horse_no': 2, 'raw': 2, 'group': False}],
])
def test_invalid_field_is_rejected(rows):
    with pytest.raises(ValueError):
        forward.paired_probabilities(rows, 0.15, -0.1)
