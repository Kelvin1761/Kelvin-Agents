import json

import pytest

import nba_registered_arm
import nba_registered_forward as forward


def arm():
    return {'manifest': {'arm_id': 'nba-test', 'dsl': {'N': 2, 'min_days': 2,
                       'end_date': '2027-01-01'}}, 'manifest_sha256': 'a' * 64}


def leg(day, player='A'):
    return {'date': day, 'game': 'A_B', 'player': player, 'market': 'PTS',
            'line': 10.5, 'side': 'over'}


def test_counts_full_cutoff_day_and_deduplication():
    rows = [leg('2026-12-10'), leg('2026-12-10'), leg('2026-12-11'),
            leg('2026-12-11', 'B'), leg('2026-12-12')]
    counts = forward.forward_counts(arm(), rows, {'unavailable': 1})
    assert (counts['legs'], counts['games'], counts['days']) == (4, 3, 3)
    assert (counts['cutoff'], counts['legs_at_cutoff'], counts['days_at_cutoff']) == ('2026-12-11', 3, 2)
    assert counts['excluded'] == {'unavailable': 1}


def test_conflicting_duplicate_is_rejected():
    with pytest.raises(ValueError, match='conflicting duplicate'):
        forward.forward_counts(arm(), [leg('2026-12-10'), {**leg('2026-12-10'), 'a': 0.5}])


def test_offline_pauses_even_when_ready():
    state = forward.status(arm(), [leg('2026-12-10'), leg('2026-12-11')],
                           {'offline': ['witness'], 'excluded': {}})
    assert state['state'] == 'paused' and not state['ready']
    assert state['outcomes_visible'] is False


def test_pairing_and_immutable_seal(tmp_path):
    frozen = nba_registered_arm.fixed_offset('nba-test', 'hyp_gap', 0.1)
    rows = [{'group': True, 'p_final': 0.5, 'probability_model_id': 'model:1'},
            {'group': False, 'p_final': 0.5, 'probability_model_id': 'model:1'}]
    paired = forward.paired_probabilities(rows, frozen)
    assert paired[0]['b'] == pytest.approx(0.5249791875)
    assert paired[1]['b'] == 0.5
    path = tmp_path / 'sample.json'
    forward.seal_once(path, {'samples': paired})
    forward.seal_once(path, {'samples': paired})
    with pytest.raises(ValueError, match='immutable seal differs'):
        forward.seal_once(path, {'samples': []})
    assert json.loads(path.read_text())['samples'] == paired
