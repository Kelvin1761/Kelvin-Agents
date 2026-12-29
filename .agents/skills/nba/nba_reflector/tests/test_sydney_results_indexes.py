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
def test_failed_index_blocks_archive_and_preserves_settlement(tmp_path, monkeypatch, incremental):
    from nba_daily_review_archive import results_are_final
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    existing = {'_version': 'RESULTS_BRIEF_V1', 'date': '2026-10-20', 'games': [
        {'game_id': 'espn:1', 'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'}}]}
    path.write_text(json.dumps(existing))
    monkeypatch.setattr(fetch, '_frozen_starts', lambda *a: {'BOS_DET': {'start_utc': '2026-10-20T19:00:00Z', 'espn_event_id': '1'}})
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([], day == '2026-10-21'))
    argv = ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path)]
    monkeypatch.setattr(sys, 'argv', argv + (['--games', 'BOS_DET'] if incremental else []))
    with pytest.raises(SystemExit):
        fetch.main()
    brief = json.loads(path.read_text())
    assert brief['games'] == existing['games'] and brief['index_partial']
    assert not results_are_final(path)[0]
    from nba_results_brief import archived_results
    assert json.dumps(existing).encode() in archived_results(tmp_path).values()


def test_void_remains_frozen_after_final(tmp_path, monkeypatch):
    event = json.loads((HERE / 'fixtures' / 'espn_scoreboard_20261020.json').read_text())['events'][0]
    event['date'] = '2026-10-20T19:00Z'
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    old = {'game_id': 'espn:' + event['id'], 'espn_event_id': event['id'], 'status': 'Postponed',
           'void_reason': 'game_postponed', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'},
           'players': [], 'final_score': '?', 'blowout': False}
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-10-20', 'games': [old]}))
    monkeypatch.setattr(fetch, '_frozen_starts', lambda *a: {'BOS_DET': {'start_utc': event['date'], 'espn_event_id': event['id']}})
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([event] if day == '2026-10-20' else [], True))
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--sydney-date', '2026-10-21', '--dir', str(tmp_path)])
    fetch.main()
    result = json.loads(path.read_text())['games'][0]
    assert result['void_reason'] == 'game_postponed' and result['status'] == 'Postponed'
    assert fetch.game_void_reason(result) == 'game_postponed'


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


def test_archive_error_after_all_games_are_fetched_is_retryable(tmp_path, monkeypatch):
    import nba_results_brief as helper
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    original = b'{ "old": true }'
    path.write_bytes(original)
    games = [{'gameId': tag, 'awayTeam': {'teamTricode': tag.split('_')[0]},
              'homeTeam': {'teamTricode': tag.split('_')[1]}} for tag in ('BOS_DET', 'NYK_MIA')]
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([], True))
    monkeypatch.setattr(fetch, 'fetch_scoreboard', lambda *args: games)
    seen = []
    def process(game, **kw):
        seen.append(game['gameId'])
        return {'game_id': game['gameId'], 'final_score': 'ok', 'blowout': False}
    monkeypatch.setattr(fetch, 'process_game', process)
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--dir', str(tmp_path)])
    with monkeypatch.context() as patch:
        patch.setattr(helper, '_archive', mock.Mock(side_effect=ValueError('corrupt archive')))
        with pytest.raises(RuntimeError, match='previous'):
            fetch.main()
    assert seen == ['BOS_DET', 'NYK_MIA'] and path.read_bytes() == original
    fetch.main()
    assert [g['game_id'] for g in json.loads(path.read_bytes())['games']] == seen[:2]


def test_failed_index_and_failed_archive_keep_final_gate_closed(tmp_path, monkeypatch):
    import nba_results_brief as helper
    from nba_daily_review_archive import results_are_final
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    brief = {'_version': 'RESULTS_BRIEF_V1', 'date': '2026-10-20',
             'games': [{'game_id': 'espn:1', 'status': 'Final'}]}
    original = json.dumps(brief).encode()
    path.write_bytes(original)
    monkeypatch.setattr(fetch, 'fetch_espn_events', lambda day: ([], False))
    monkeypatch.setattr(sys, 'argv', ['fetch', '--date', '2026-10-20', '--dir', str(tmp_path)])
    with monkeypatch.context() as patch:
        patch.setattr(helper, '_archive', mock.Mock(side_effect=PermissionError('denied')))
        with pytest.raises(RuntimeError, match='previous'):
            fetch.main()
    assert path.read_bytes() == original
    assert results_are_final(path) == (False, 'results_index_partial')
    helper.write_results_brief(path, brief)
    assert results_are_final(path) == (True, 'final')


def test_partial_marker_precedes_malformed_brief_on_retry(tmp_path):
    from nba_daily_review_archive import results_are_final
    from nba_results_brief import partial_index_marker, write_results_brief
    path = tmp_path / 'Results_Brief_2026-10-20.json'
    partial_index_marker(path).touch()
    path.write_bytes(b'{')
    assert results_are_final(path) == (False, 'results_index_partial')
    write_results_brief(path, {'_version': 'RESULTS_BRIEF_V1', 'games': [{'status': 'Final'}]})
    assert results_are_final(path) == (True, 'final')
