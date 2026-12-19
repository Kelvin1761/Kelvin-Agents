"""Synthetic regressions for deciding whether automatic republishing is safe."""
from copy import deepcopy

import test_au_board_coverage as coverage
import au_healthcheck as health

DAY = coverage.DAY
board = coverage.board


def test_unknown_timetable_does_not_republish_stale_local(board):
    card, _, live, _, _, _ = board
    card.clear()
    live['meetings'].clear()
    live['races'].clear()
    result = health.check(DAY)
    assert result['state'] != 'unpublished'
    assert result['state'] in ('degraded', 'unanalysed')


def test_mixed_missing_venues_and_incomplete_local_do_not_republish(board):
    card, first, live, _, folder, _ = board
    second = deepcopy(first)
    second['name'] = 'Other Venue'
    for event in second['events']:
        event['id'] += 1000
    card['dates'][0]['sections'][0]['meetings'].append(second)
    (folder / 'Race_2_Auto_Scoring.csv').unlink()
    live['meetings'].clear()
    live['races'].clear()
    result = health.check(DAY)
    assert result['state'] != 'unpublished'
    assert result['state'] in ('degraded', 'unanalysed')


def test_complete_local_missing_live_remains_publishable(board):
    _, _, live, _, _, _ = board
    live['meetings'].clear()
    live['races'].clear()
    result = health.check(DAY)
    assert result['state'] == 'unpublished'
    assert result['publishable'] == ['Mount Gambier']
