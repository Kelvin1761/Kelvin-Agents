"""Synthetic archived AU field: stale identities must not expose old probabilities."""
import copy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.au_exotic_display import attach_au_exotic


@pytest.fixture
def sample():
    shadow = {'status': 'ok', 'race_start': '2026-12-20T04:30:00+00:00',
              'runners': [{'no': 1, 'name': 'Alpha', 'p_win': .4}, {'no': 2, 'name': 'Beta', 'p_win': .3},
                          {'no': 3, 'name': 'Charlie', 'p_win': .2}, {'no': 4, 'name': 'Delta', 'p_win': .1}],
              'Q': [{'combo': [1, 2], 'p': .3, 'fair_odds': 3.33}]}
    race = {'race_number': 1, 'horses': [{'horse_number': 1, 'horse_name': 'Alpha'},
                                         {'horse_number': 2, 'horse_name': 'Beta'},
                                         {'horse_number': 3, 'horse_name': 'Charlie'},
                                         {'horse_number': 4, 'horse_name': 'Delta'}]}
    return race, {'races': {'1': shadow}}


def attach(race, board):
    return attach_au_exotic(race, '/synthetic/2026-12-20 Test', 1, board=board)


def test_matching_legacy_field_retains_historical_probabilities(sample):
    race, board = sample
    output = attach(race, board)
    assert output['au_exotic_shadow']['runners'][0]['name'] == 'Alpha'
    assert output['au_exotic_shadow']['Q'][0]['p'] == .3


@pytest.mark.parametrize('change', ['renamed', 'withdrawn', 'missing'])
def test_changed_field_never_displays_stale_archive_probabilities(sample, change):
    race, board = copy.deepcopy(sample)
    if change == 'renamed':
        race['horses'][1]['horse_name'] = 'Gamma'
    elif change == 'withdrawn':
        race['horses'][1]['scratched'] = True
    else:
        race['horses'].pop()
    shadow = attach(race, board).get('au_exotic_shadow') or {}
    assert not shadow.get('runners') and not shadow.get('Q')


@pytest.mark.parametrize("bad", [True, 1.5, "01", None, ""])
@pytest.mark.parametrize("source", ["field", "archive"])
def test_noncanonical_numbers_cannot_bind_archived_prices(sample, bad, source):
    race, board = copy.deepcopy(sample)
    if source == "field":
        race['horses'][0]['horse_number'] = bad
    else:
        board['races']['1']['runners'][0]['no'] = bad
    shadow = attach(race, board).get('au_exotic_shadow') or {}
    assert shadow.get('status') == 'field_changed'
    assert not shadow.get('Q')
