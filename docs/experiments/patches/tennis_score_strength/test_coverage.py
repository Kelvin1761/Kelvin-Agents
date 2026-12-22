import json
from coverage import complete, stamp


def score(sets, **extra):
    return json.dumps({'sets': [{'player_a_games': a, 'player_b_games': b} for a, b in sets], **extra})


def test_score_requires_completed_consistent_ordinary_sets():
    assert complete(score([(6, 4), (7, 6)]), 1, 1, 2) is not None
    assert complete(score([(6, 4), (7, 6)], retired=True), 1, 1, 2) is None
    assert complete(score([(6, 4), (7, 6)], incomplete_scoreline=True), 1, 1, 2) is None
    assert complete(score([(6, 4), (7, 6)]), 2, 1, 2) is None
    assert complete(score([(6, 4), (7, 6), (6, 2)]), 1, 1, 2) is None
    assert complete(score([(6, 4), (4, 6), (10, 7)]), 1, 1, 2) is None
    assert complete(score([(6, 4), (5, 5)]), 1, 1, 2) is None


def test_clock_requires_timezone():
    assert stamp('2026-11-01T00:00:00Z') is not None
    assert stamp('2026-11-01T00:00:00') is None
    assert stamp(None) is None
