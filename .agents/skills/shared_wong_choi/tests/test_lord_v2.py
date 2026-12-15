import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lord

PROPOSAL = {"domain": "au", "field": "raw", "condition": {"stage": "first"}, "comparator": {"op": "gt", "value": 1}, "direction": "model_under"}


def test_gamma_telescopes_and_first_rejection_rewards():
    assert sum(lord.gamma(i) for i in range(1, 10001)) == pytest.approx(1 - 1 / 10001)
    state = lord.initial_state()
    assert lord.next_alpha(state) == pytest.approx(.0125)
    state, result = lord.advance(state, p_value=0.001, power_at_dev=.8, proposal=PROPOSAL)
    assert result['status'] == 'dev_supported'
    assert state['wealth'] == pytest.approx(.025 - .0125 + .025)
    assert lord.next_alpha(state) == pytest.approx(.025 / 6 + .025 / 2)
    state, result = lord.advance(state, p_value=.5, power_at_dev=.8, proposal={**PROPOSAL, "field": "ability"})
    assert result['status'] == 'dev_rejected'
    assert state['rejection_times'] == [1]


def test_underpowered_does_not_consume_or_advance():
    state = lord.initial_state()
    saved, result = lord.advance(state, power_at_dev=.49)
    assert saved == state and result == {'status': 'underpowered', 'alpha': None}
    assert lord.next_alpha(saved) == lord.next_alpha(state)


@pytest.mark.parametrize('power', [None, 'unknown', math.nan, -1, 1.01, True])
def test_bad_power_is_not_an_automatic_skip(power):
    with pytest.raises(ValueError):
        lord.advance(lord.initial_state(), power_at_dev=power)


def test_bad_values_and_corrupt_state_fail_closed():
    state = lord.initial_state()
    for p in (None, True, math.nan, -.01, 1.01):
        with pytest.raises(ValueError):
            lord.advance(state, p_value=p, power_at_dev=.5)
    with pytest.raises(ValueError):
        lord.next_alpha({**state, 'wealth': .9})
    with pytest.raises(ValueError, match='spending'):
        lord.next_alpha({**state, 'tested': 1, 'fingerprints': ['a' * 64]})


def test_duplicate_fingerprint_atomic_file(tmp_path):
    path = tmp_path / 'ledger.json'
    state, _ = lord.advance_file(path, proposal=PROPOSAL, p_value=.001, power_at_dev=.8)
    before = path.read_bytes()
    with pytest.raises(ValueError, match='duplicate'):
        lord.advance_file(path, proposal={**PROPOSAL, 'domain': ' AU '}, p_value=.001, power_at_dev=.8)
    assert path.read_bytes() == before and state['rejected'] == 1
