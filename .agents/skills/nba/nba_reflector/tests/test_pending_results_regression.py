import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'nba_reflector' / 'scripts'))
import fetch_nba_results as fetch
import verify_props_hits as verify


def test_unconfirmed_game_never_verifies():
    leg = {'player': 'Test Player', 'stat': 'ast', 'line': 4.5}
    game = {'status': 'Unconfirmed', 'players': [{'name': 'Test Player', 'minutes': '30:00', 'ast': 2}]}
    assert verify.verify_legs([leg], game)[0]['cleared'] is None


def test_missing_stats_and_zero_minutes_with_activity():
    assert fetch._int_stat('--') is None
    assert verify.compute_actual_value({'pts': 10, 'reb': 4, 'ast': None}, 'pra') is None
    leg = {'player': 'Test Player', 'stat': 'stl', 'line': 1}
    game = {'status': 'Final', 'players': [{'name': 'Test Player', 'minutes': '0:00', 'stl': 1}]}
    assert verify.verify_legs([leg], game)[0]['cleared'] is True
    game['players'][0]['stl'] = 0
    assert verify.verify_legs([leg], game)[0]['cleared'] is None


def test_missing_assists_are_retryable_in_ledger(tmp_path):
    import json
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_market_ledger as ledger
    date = '2026-10-21'
    root = tmp_path / 'ledger'
    rows = [{'row_type': 'model_obs', 'target_date': date, 'game_tag': 'BOS_DET',
             'player': 'Test Player', 'market': 'ast', 'line': 4.5, 'side': side}
            for side in ('over', 'under')]
    ledger.append_rows(root, date, rows)
    game = {'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'},
            'players': [{'name': 'Test Player', 'minutes': '30:00', 'ast': None}]}
    path = tmp_path / 'results.json'
    def save():
        path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'games': [game]}))
    save()
    assert ledger.settle(date, path, root=root)['appended'] == 0
    game['players'][0]['ast'] = 6
    save()
    assert ledger.settle(date, path, root=root)['appended'] == 2
    settled = {r['side']: r['outcome'] for r in ledger.read_rows(root, date) if r['row_type'] == 'settlement'}
    assert settled == {'over': 'hit', 'under': 'miss'}
    game['players'][0]['ast'] = 0
    save()
    assert ledger.settle(date, path, root=root)['appended'] == 0


def test_archive_gate_rejects_unconfirmed(tmp_path):
    import json
    from nba_daily_review_archive import results_are_final
    path = tmp_path / 'results.json'
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'games': [{'game_id': 'x', 'status': 'Unconfirmed'}]}))
    assert results_are_final(path)[0] is False


def test_espn_missing_assists_stays_missing():
    import json
    fixture = Path(__file__).parent / 'fixtures' / 'espn_summary_mia_atl.json'
    summary = json.loads(fixture.read_text())
    block = summary['boxscore']['players'][0]['statistics'][0]
    idx = block['keys'].index('assists')
    athlete = next(a for a in block['athletes'] if not a.get('didNotPlay') and a.get('stats'))
    athlete['stats'][idx] = '--'
    name = athlete['athlete']['displayName']
    player = next(p for p in fetch.extract_player_stats(fetch.espn_boxscore(summary)) if p['name'] == name)
    assert player['ast'] is None
    assert verify.compute_actual_value(player, 'ast') is None


def test_orchestrator_stops_before_verify_and_db_on_unfinished(tmp_path, monkeypatch):
    import json
    import pytest
    import nba_reflector_orchestrator as orchestrator
    date = '2026-10-21'
    us_date = orchestrator.analysis_to_us_date(date)
    (tmp_path / f'Results_Brief_{us_date}.json').write_text(json.dumps({
        '_version': 'RESULTS_BRIEF_V1', 'games': [{'game_id': 'x', 'status': 'Unconfirmed'}]}))
    monkeypatch.setattr(sys, 'argv', ['orchestrator', '--date', date, '--dir', str(tmp_path), '--skip-fetch'])
    monkeypatch.setattr(orchestrator, 'run_script', lambda *a: pytest.fail('ran verification'))
    monkeypatch.setattr(orchestrator, 'open_reflector_db', lambda: pytest.fail('opened DB'))
    with pytest.raises(SystemExit, match='Results not final'):
        orchestrator.main()


def test_empty_espn_row_is_not_dnp():
    import json
    summary = json.loads((Path(__file__).parent / 'fixtures' / 'espn_summary_mia_atl.json').read_text())
    athlete = next(a for a in summary['boxscore']['players'][0]['statistics'][0]['athletes'] if not a.get('didNotPlay'))
    name = athlete['athlete']['displayName']
    athlete['stats'] = []
    player = next(p for p in fetch.extract_player_stats(fetch.espn_boxscore(summary)) if p['name'] == name)
    assert not player['comment']
    result = verify.verify_legs([{'player': name, 'stat': 'ast', 'line': 4.5}], {'status': 'Final', 'players': [player]})[0]
    assert result['cleared'] is None and result.get('outcome') != 'void'


def test_plus_minus_proves_participation():
    game = {'status': 'Final', 'players': [{'name': 'Test Player', 'minutes': '0:00', 'ast': 0, 'plus_minus': 2}]}
    assert verify.verify_legs([{'player': 'Test Player', 'stat': 'ast', 'line': 4.5}], game)[0]['cleared'] is False


def test_market_preview_blocks_missing_unpicked_stats(tmp_path):
    import json
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_market_ledger as ledger
    day = '2026-10-21'
    root = tmp_path / 'ledger'
    ledger.append_rows(root, day, [{'row_type': 'ou_model_obs', 'target_date': day, 'game_tag': 'BOS_DET', 'player': 'Test Player', 'market': 'ast', 'line': 4.5, 'side': 'over'}])
    path = tmp_path / 'results.json'
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'games': [{'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'}, 'players': [{'name': 'Test Player', 'minutes': '30:00', 'pts': 10, 'ast': None}]}]}))
    assert ledger.settle(day, path, root=root, dry_run=True)['pending'] == 1
    assert not any(r['row_type'] == 'settlement' for r in ledger.read_rows(root, day))


def test_synthetic_inactive_has_zero_stats():
    import json
    summary = json.loads((Path(__file__).parent / 'fixtures' / 'espn_summary_mia_atl.json').read_text())
    team = summary['boxscore']['players'][0]['team']
    summary['injuries'] = [{'team': {'id': team['id']}, 'injuries': [{'athlete': {'displayName': 'Inactive Test'}, 'status': 'Out'}]}]
    player = next(p for p in fetch.extract_player_stats(fetch.espn_boxscore(summary)) if p['name'] == 'Inactive Test')
    assert all(player[k] == 0 for k in ('pts', 'reb', 'ast', 'fg3m', 'stl', 'blk', 'tov'))


def test_skip_fetch_revalidates_before_database(tmp_path, monkeypatch):
    import json
    import pytest
    import nba_reflector_orchestrator as orchestrator
    date = '2026-10-21'
    us_date = orchestrator.analysis_to_us_date(date)
    (tmp_path / f'Results_Brief_{us_date}.json').write_text(json.dumps({
        '_version': 'RESULTS_BRIEF_V1', 'games': [{'status': 'Final'}]}))
    (tmp_path / f'Props_Verification_{us_date}.json').write_text('{"old": true}')
    monkeypatch.setattr(sys, 'argv', ['reflector', '--date', date, '--dir', str(tmp_path), '--skip-fetch', '--skip-pbp'])
    def run(script, *args):
        assert script == orchestrator.VERIFY_PROPS
        raise RuntimeError('verification rerun')
    monkeypatch.setattr(orchestrator, 'run_script', run)
    monkeypatch.setattr(orchestrator, 'open_reflector_db', lambda: pytest.fail('opened DB before verification'))
    with pytest.raises(RuntimeError, match='verification rerun'):
        orchestrator.main()


def test_cached_zero_minute_ambiguous_player_is_refetched(monkeypatch):
    import json
    from copy import deepcopy
    original = json.loads((Path(__file__).parent / 'fixtures' / 'espn_summary_mia_atl.json').read_text())
    block = original['boxscore']['players'][0]['statistics'][0]
    athlete = next(a for a in block['athletes'] if not a.get('didNotPlay') and a.get('stats'))
    athlete['stats'] = ['0-0' if '-' in str(v) else '0' for v in athlete['stats']]
    refreshed = deepcopy(original)
    called = []
    monkeypatch.setattr(fetch.nba_espn_lineups, 'fetch_summary', lambda *args: original)
    monkeypatch.setattr(fetch.nba_espn_http, 'get_json', lambda *args, **kwargs: called.append(True) or refreshed)
    assert fetch.fetch_espn_summary('1', '2026-10-21') is refreshed
    assert called
