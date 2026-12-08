"""Sydney-day results query both ESPN indexes without changing artifact names."""
import copy
import json
import sys
from pathlib import Path
from unittest import mock

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'scripts'))
import fetch_nba_results as fetch


@pytest.mark.parametrize('index', [0, 1, None])
def test_sydney_indexes(tmp_path, monkeypatch, index):
    event = json.loads((HERE / 'fixtures' / 'espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-20T19:00Z'  # 21 October in Sydney
    other = copy.deepcopy(event)
    other['date'] = '2026-10-19T19:00Z'
    calls = []
    def get_json(url, **kwargs):
        calls.append(url)
        board = len(calls) - 1
        return {'events': ([event] if board == index else []) + [other]}
    monkeypatch.setattr(fetch.nba_espn_http, 'get_json', get_json)
    monkeypatch.setattr(fetch, 'process_game', lambda game, **kw: {
        'game_id': game['gameId'], 'status': 'Final' if kw['espn'][('BOS', 'DET')]['completed'] else 'Live',
        'final_score': 'BOS 113 - DET 121', 'blowout': False})
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path)])
    with mock.patch('urllib.request.urlopen', side_effect=AssertionError('network forbidden')):
        if index is None:
            with pytest.raises(SystemExit) as exc:
                fetch.main()
            assert exc.value.code == 1
            assert not list(tmp_path.glob('Results_Brief*'))
        else:
            fetch.main()
            result = json.loads((tmp_path / 'Results_Brief_2026-10-20.json').read_text())
            assert len(result['games']) == 1 and result['games'][0]['status'] == 'Final'
    assert len(calls) == 2
    assert 'dates=20261020' in calls[0] and 'dates=20261021' in calls[1]


def test_both_callers_pass_sydney_date():
    root = HERE.parents[1]
    reflector = (HERE.parent / 'scripts' / 'nba_reflector_orchestrator.py').read_text()
    schedule = (root / 'nba_daily_auto' / 'nba_daily_schedule.py').read_text()
    assert '"--date", us_game_date, "--sydney-date", analysis_date' in reflector
    assert '"--date", us_date, "--sydney-date", target_date' in schedule
