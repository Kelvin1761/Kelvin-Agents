import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nba_minutes import minutes_ratio_m3  # noqa: E402


def test_empty_coefficients_leave_m2_unchanged_and_missing_fails_closed(tmp_path):
    path = tmp_path / "coef.json"
    with pytest.raises(FileNotFoundError):
        minutes_ratio_m3(1.23456789, 30, {}, coef_path=path)
    path.write_text(json.dumps({"features": ["first_game_out_pool"], "coef": [0]}))
    assert minutes_ratio_m3(1.23456789, 30, {}, coef_path=path) == 1.23456789
    assert minutes_ratio_m3(None, 30, {}, coef_path=path) is None


def test_coefficients_add_minutes_and_missing_features_are_zero(tmp_path):
    path = tmp_path / "coef.json"
    path.write_text(json.dumps({"features": ["first_game_out_pool", "returning_pool"], "coef": [3, 2]}))
    assert minutes_ratio_m3(1, 30, {"first_game_out_pool": 1}, coef_path=path) == pytest.approx(1.1)


def test_malformed_coefficients_fail_closed(tmp_path):
    path = tmp_path / "coef.json"
    path.write_text(json.dumps({"features": ["first_game_out_pool"], "coef": []}))
    with pytest.raises(ValueError):
        minutes_ratio_m3(1, 30, {}, coef_path=path)


def test_history_uses_only_prior_games_and_counts_consecutive_absences():
    from datetime import date, timedelta
    from nba_minutes import team_features
    start = date(2026, 1, 1)
    games = []
    for i in range(10):
        players = [{'espn_id': 'first', 'team': 'A', 'MIN': 32}]
        if i < 7:
            players.append({'espn_id': 'return', 'team': 'A', 'MIN': 30})
        games.append({'date': (start + timedelta(days=i)).isoformat(), 'event_id': str(i),
                      'teams': ['A', 'B'], 'players': players})
    games.append({'date': '2026-01-11', 'event_id': 'future', 'teams': ['A', 'B'],
                  'players': [{'espn_id': 'return', 'team': 'A', 'MIN': 1}]})
    history = {}
    features = team_features(games, 'A', date(2026, 1, 11), lambda g: {'first'}, m3_history=history)
    assert history == {'first': {'average': 32, 'missed': 0}, 'return': {'average': 30, 'missed': 3}}
    assert features['return']['start_share'] == 0
