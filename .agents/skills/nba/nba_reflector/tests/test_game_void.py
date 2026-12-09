from datetime import datetime, timezone
import json

from nba_game_void import game_void_reason
from nba_reflector.scripts.verify_props_hits import verify_legs
from nba_reflector.scripts.nba_daily_review_archive import results_are_final


def test_status_and_48_hours():
    now = datetime(2026, 12, 3, 12, tzinfo=timezone.utc)
    assert game_void_reason({'status': 'STATUS_POSTPONED'}) == 'game_postponed'
    assert game_void_reason({'status': 'Suspended'}) == 'game_postponed'
    assert game_void_reason({'status': 'Cancelled'}) == 'game_canceled'
    game = {'status': 'Scheduled', 'original_start_time': '2026-12-01T12:00:00Z'}
    assert game_void_reason(game, now=now) == 'no_result_48h'
    game['original_start_time'] = '2026-12-01T12:00:01Z'
    assert game_void_reason(game, now=now) is None
    game['status'] = 'Final'
    assert game_void_reason(game, now=now) is None
    game['void_reason'] = 'game_postponed'
    assert game_void_reason(game, now=now) == 'game_postponed'


def test_void_legs_and_archive(tmp_path):
    game = {'game_id': '1', 'status': 'Postponed', 'players': [],
            'away': {'team': 'BOS'}, 'home': {'team': 'NYK'}}
    result = verify_legs([{'player': 'A', 'stat': 'pts', 'line': 10}], game)[0]
    assert result['outcome'] == 'void' and result['void_reason'] == 'game_postponed'
    path = tmp_path / 'results.json'
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'games': [game, {'game_id': '2', 'status': 'Final'}]}))
    assert results_are_final(path)[0]
