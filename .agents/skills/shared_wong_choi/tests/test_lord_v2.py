import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lord

PROPOSAL = {"domain": "au", "field": "raw", "condition": {"stage": "first"}, "comparator": {"op": "gt", "value": 1}, "direction": "model_under"}


def test_gamma_telescopes_and_first_rejection_rewards():
    values = [lord.gamma(i) for i in range(1, 10001)]
    assert all(a >= b > 0 for a, b in zip(values, values[1:]))
    assert sum(values) + .01 / (10000 - 18) == pytest.approx(1)
    state = lord.initial_state()
    assert lord.next_alpha(state) == pytest.approx(.00425)
    state, result = lord.advance(state, p_value=0.001, power_at_dev=.8, proposal=PROPOSAL)
    assert result['status'] == 'dev_supported'
    assert state['wealth'] == pytest.approx(.025 - .00425 + .025)
    assert lord.next_alpha(state) == pytest.approx(.0085)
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


def test_versions_and_rejection_paths():
    import itertools
    legacy = lord.initial_state()
    del legacy['gamma_version'], legacy['config_hash']
    assert lord.next_alpha(legacy) == pytest.approx(.0125)
    legacy, _ = lord.advance(legacy, proposal=PROPOSAL, power_at_dev=1, p_value=0)
    assert lord.next_alpha(legacy) == pytest.approx(.025 / 6 + .025 / 2)
    with pytest.raises(ValueError, match='unknown gamma'):
        lord.next_alpha({**legacy, 'gamma_version': 'future'})
    with pytest.raises(ValueError, match='hash'):
        lord.next_alpha({**lord.initial_state(), 'config_hash': 'bad'})
    for path in itertools.product((False, True), repeat=8):
        state = lord.initial_state()
        for i, reject in enumerate(path):
            before = state
            skipped, _ = lord.advance(state, power_at_dev=.1)
            assert skipped == before and lord.next_alpha(skipped) == lord.next_alpha(before)
            state, _ = lord.advance(state, proposal={**PROPOSAL, 'comparator': {'op': 'gt', 'value': i}}, power_at_dev=1, p_value=0 if reject else 1)
            assert state['wealth'] >= -1e-12
            assert state['spent'] <= .05 * max(1, state['rejected']) + 1e-12


def test_new_ledger_without_last_domain_rejected_by_advance():
    import pytest
    import lord
    state = lord.initial_state()
    state.update(tested=1, rejection_times=[], rejected=0, fingerprints=['a' * 64])
    state['spent'] = lord.INITIAL_WEALTH * lord.gamma(1, lord.GAMMA_VERSION)
    state['wealth'] = lord.INITIAL_WEALTH - state['spent']
    with pytest.raises(ValueError):
        lord.advance(state, p_value=.5, power_at_dev=.9,
                     proposal={'domain': 'au', 'field': 'x', 'condition': {}, 'comparator': {'op': 'gt', 'value': 1}, 'direction': 'model_over'})
    state['last_domain'] = 'hkjc'
    lord._validate(state)


def test_advance_rejects_unknown_domain_before_writing():
    import pytest
    import lord
    state = lord.initial_state()
    with pytest.raises(ValueError):
        lord.advance(state, p_value=.5, power_at_dev=.9,
                     proposal={'domain': 'AUS', 'field': 'x', 'condition': {}, 'comparator': {'op': 'gt', 'value': 1}, 'direction': 'model_over'})
    assert state == lord.initial_state()


def test_last_domain_recorded_normalised(tmp_path):
    import lord
    state, _ = lord.advance(lord.initial_state(), p_value=.5, power_at_dev=.9,
                            proposal={'domain': ' HKJC ', 'field': 'x', 'condition': {}, 'comparator': {'op': 'gt', 'value': 1}, 'direction': 'model_over'})
    assert state['last_domain'] == 'hkjc'
    lord._validate(state)
