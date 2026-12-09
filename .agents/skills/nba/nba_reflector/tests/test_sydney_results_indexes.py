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


@pytest.mark.parametrize('payload', [{'error': 'unavailable'}, {}, {'events': None}, {'events': [], 'error': None}])
def test_invalid_scoreboard_response(monkeypatch, payload):
    monkeypatch.setattr(fetch.nba_espn_http, 'get_json', lambda *a, **kw: payload)
    assert fetch.fetch_espn_events('2026-10-20') == ([], False)


def test_incremental_prunes_cross_day_and_uses_second_index_day(tmp_path, monkeypatch):
    event = json.loads((HERE / 'fixtures' / 'espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-20T19:00Z'
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-10-20', 'games': [
        {'game_id': 'espn:wrong', 'away': {'team': 'LAL'}, 'home': {'team': 'GSW'}}]}))
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([event] if day == '2026-10-21' else [], True))
    class FixedDateTime(fetch.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 22, tzinfo=tz)
    monkeypatch.setattr(fetch, "datetime", FixedDateTime)
    observed = []
    def process(game, **kw):
        observed.append((kw['day'], kw['boxscore_may_settle']))
        return {'game_id': game['gameId'], 'status': 'Final', 'final_score': 'ok', 'blowout': False}
    monkeypatch.setattr(fetch, 'process_game', process)
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path), '--games', 'BOS_DET'])
    fetch.main()
    assert [(str(day), settled) for day, settled in observed] == [('2026-10-21', False)]
    assert [g['game_id'] for g in json.loads(path.read_text())['games']] == ['espn:' + event['id']]


@pytest.mark.parametrize('incremental', [False, True])
def test_failed_second_index_full_day_preserves_brief_incremental_settles(tmp_path, monkeypatch, incremental):
    event = json.loads((HERE / 'fixtures' / 'espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-20T19:00Z'
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    path.write_text('original')
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([event], True) if day == '2026-10-20' else ([], False))
    monkeypatch.setattr(fetch, 'process_game', lambda game, **kw: {'game_id': game['gameId'], 'status': 'Final', 'final_score': 'ok', 'blowout': False})
    argv = ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path)]
    monkeypatch.setattr(sys, 'argv', argv + (['--games', 'BOS_DET'] if incremental else []))
    if incremental:
        fetch.main()
        assert json.loads(path.read_text())['games'][0]['status'] == 'Final'
    else:
        with pytest.raises(SystemExit) as exc:
            fetch.main()
        assert exc.value.code == 1 and path.read_text() == 'original'

@pytest.mark.parametrize('missing', [False, True])
def test_partial_index_requires_all_frozen_games_final(tmp_path, monkeypatch, missing):
    event = json.loads((HERE / 'fixtures' / 'espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-20T19:00Z'
    snapshot = tmp_path / '_prediction_snapshots' / 'frozen'
    snapshot.mkdir(parents=True)
    manifest = {'target_date': '2026-10-21', 'game_tags': ['BOS_DET'],
                'blocked_game_tags': ['LAL_GS'] if missing else [],
                'completeness': 'partial' if missing else 'complete',
                'files': [{'name': 'Game_BOS_DET_Full_Analysis.md'}]}
    (snapshot / 'manifest.json').write_text(json.dumps(manifest))
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    path.write_text('original')
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([event], True) if day == '2026-10-20' else ([], False))
    monkeypatch.setattr(fetch, 'process_game', lambda game, **kw: {'game_id': game['gameId'], 'status': 'Final', 'final_score': 'ok', 'blowout': False})
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path)])
    if missing:
        with pytest.raises(SystemExit) as exc:
            fetch.main()
        assert exc.value.code == 1 and path.read_text() == 'original'
    else:
        fetch.main()
        brief = json.loads(path.read_text())
        assert brief['index_partial'] is True and brief['failed_index_dates'] == ['2026-10-21']
        assert brief['games'][0]['sydney_date'] == '2026-10-21'
        assert brief['games'][0]['espn_event_id'] == event['id']


def test_partial_incremental_prunes_unverified_and_cross_day_before_settlement(tmp_path, monkeypatch):
    event = json.loads((HERE / 'fixtures' / 'espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-20T19:00Z'
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-10-20', 'games': [
        {'game_id': 'old', 'sydney_date': '2026-10-20', 'away': {'team': 'LAL'}, 'home': {'team': 'GSW'}},
        {'game_id': 'unknown', 'away': {'team': 'NYK'}, 'home': {'team': 'MIA'}},
        {'game_id': 'verified', 'sydney_date': '2026-10-21', 'away': {'team': 'CHI'}, 'home': {'team': 'WAS'}}]}))
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([event], True) if day == '2026-10-20' else ([], False))
    monkeypatch.setattr(fetch, 'process_game', lambda game, **kw: {'game_id': game['gameId'], 'status': 'Final', 'final_score': 'ok', 'blowout': False})
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path), '--games', 'BOS_DET'])
    fetch.main()
    brief = json.loads(path.read_text())
    assert {row['game_id'] for row in brief['games']} == {'verified', 'espn:' + event['id']}
    sys.path.insert(0, str(HERE.parents[4] / 'Horse_Racing_Dashboard' / 'backend'))
    from services.settlement_exporter import _find_nba_game
    assert _find_nba_game(brief, 'LAL @ GSW') is None


@pytest.mark.parametrize('manifest', [None, {}, {'target_date': '2026-10-21', 'game_tags': ['BOS_DET'], 'blocked_game_tags': [], 'files': [], 'completeness': 'complete'}])
def test_partial_missing_or_incomplete_manifest_preserves_brief(tmp_path, monkeypatch, manifest):
    snapshot = tmp_path / '_prediction_snapshots' / 'frozen'
    snapshot.mkdir(parents=True)
    if manifest is not None:
        (snapshot / 'manifest.json').write_text(json.dumps(manifest))
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    path.write_text('original')
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([], day == '2026-10-20'))
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path)])
    with pytest.raises(SystemExit) as exc:
        fetch.main()
    assert exc.value.code == 1 and path.read_text() == 'original'


@pytest.mark.parametrize("case", ["final_missing_box", "old_final_missing_board", "unknown"])
def test_48h_final_evidence_and_unknown_status(tmp_path, monkeypatch, case):
    event = json.loads((HERE / 'fixtures' / 'espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-20T19:00Z'
    event['status'] = {'type': {'name': 'STATUS_FINAL', 'state': 'post', 'completed': True, 'detail': 'Final'}} if case == 'final_missing_box' else {}
    event['competitions'][0]['status'] = {}
    sealed = {'BOS_DET': {'start_utc': '2026-10-20T19:00:00Z', 'espn_event_id': event['id']}}
    monkeypatch.setattr(fetch, '_frozen_starts', lambda *args: sealed)
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([event] if day == '2026-10-20' and case != 'old_final_missing_board' else [], True))
    monkeypatch.setattr(fetch, 'fetch_boxscore', lambda *a, **kw: None)
    monkeypatch.setattr(fetch, 'fetch_espn_summary', lambda *a, **kw: None)
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    if case == 'old_final_missing_board':
        path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-10-20', 'games': [{'game_id': 'espn:' + event['id'], 'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'}}]}))
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path)])
    fetch.main()
    game = json.loads(path.read_text())['games'][0]
    if case == 'unknown':
        assert game['void_reason'] == 'no_result_48h'
    else:
        assert not game.get('void_reason')
        assert game['status'] == ('Unconfirmed' if case == 'final_missing_box' else 'Final')
