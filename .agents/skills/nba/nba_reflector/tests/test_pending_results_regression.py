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


def test_closed_day_refreshes_missing_box_and_missing_player(monkeypatch):
    import json
    from copy import deepcopy
    original = json.loads((Path(__file__).parent / 'fixtures' / 'espn_summary_mia_atl.json').read_text())
    for missing in ('box', 'player'):
        cached = deepcopy(original)
        if missing == 'box':
            cached.pop('boxscore')
        else:
            cached['boxscore']['players'][0]['statistics'][0]['athletes'].pop(0)
        monkeypatch.setattr(fetch.nba_espn_lineups, 'fetch_summary', lambda *args: cached)
        calls = []
        monkeypatch.setattr(fetch.nba_espn_http, 'get_json', lambda *a, **k: calls.append(1) or original)
        for _ in range(2):
            assert fetch.fetch_espn_summary('1', '2026-10-21') == original
        assert len(calls) == 2


def test_misaligned_espn_stats_not_settled():
    import json
    summary = json.loads((Path(__file__).parent / 'fixtures' / 'espn_summary_mia_atl.json').read_text())
    block = summary['boxscore']['players'][0]['statistics'][0]
    athlete = next(a for a in block['athletes'] if not a.get('didNotPlay') and a.get('stats'))
    athlete['stats'].pop(block['keys'].index('assists'))
    player = next(p for p in fetch.extract_player_stats(fetch.espn_boxscore(summary)) if p['name'] == athlete['athlete']['displayName'])
    assert player['ast'] is None


def test_half_written_tail_line_is_tolerated_by_incremental_settle(tmp_path, monkeypatch):
    """Incremental settle runs while late games still append: a torn tail line is skipped."""
    import json
    import fcntl
    import threading
    from concurrent.futures import ThreadPoolExecutor
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_market_ledger as ledger
    day = '2026-10-21'
    root = tmp_path / 'ledger'
    ledger.append_rows(root, day, [{'row_type': 'ou_model_obs', 'target_date': day, 'game_tag': 'BOS_DET', 'player': 'Test Player', 'market': 'ast', 'line': 4.5, 'side': 'over'}])
    path = tmp_path / 'results.json'
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'games': [{'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'}, 'players': [{'name': 'Test Player', 'minutes': '30:00', 'ast': 6}]}]}))
    appending = threading.Event()
    original_append = ledger.append_rows

    def signal_append(*args, **kwargs):
        appending.set()
        return original_append(*args, **kwargs)

    monkeypatch.setattr(ledger, 'append_rows', signal_append)
    ledger_file = ledger.ledger_path(root, day)
    with ledger_file.with_suffix('.lock').open('a+') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with ledger_file.open('a', encoding='utf-8') as handle:
            handle.write('{"row_type": "price_obs", "game_tag": "LAL_')
            handle.flush()
            assert ledger.settle(day, path, root=root, dry_run=True)['pending'] == 0
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(ledger.settle, day, path, root=root)
                try:
                    assert appending.wait(5)
                    handle.write('BOS"}\n')
                    handle.flush()
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
                assert future.result(timeout=5)['appended'] == 1
    rows = ledger.read_rows(root, day)
    assert any(row.get('row_type') == 'price_obs' and row.get('game_tag') == 'LAL_BOS' for row in rows)
    assert [row['outcome'] for row in rows if row.get('row_type') == 'settlement'] == ['hit']
    assert ledger.settle(day, path, root=root)['appended'] == 0


def _zero_minute_no_stats_player():
    """ESPN real shape: listed, not didNotPlay, minutes '0', every stat 0, no comment."""
    import json
    summary = json.loads((Path(__file__).parent / 'fixtures' / 'espn_summary_mia_atl.json').read_text())
    athlete = next(a for a in summary['boxscore']['players'][0]['statistics'][0]['athletes']
                   if not a.get('didNotPlay') and a.get('stats'))
    athlete['stats'] = ['0-0' if '-' in str(v) else '0' for v in athlete['stats']]
    name = athlete['athlete']['displayName']
    player = next(p for p in fetch.extract_player_stats(fetch.espn_boxscore(summary)) if p['name'] == name)
    assert player['minutes'] == '0:00' and not player['comment']
    return player


def test_zero_minute_no_stats_waits_then_voids_with_reason():
    from datetime import datetime, timedelta, timezone
    player = _zero_minute_no_stats_player()
    now = datetime.now(timezone.utc)
    leg = {'player': player['name'], 'stat': 'ast', 'line': 4.5}
    game = {'status': 'Final', 'players': [player],
            'original_start_time': (now - timedelta(hours=3)).isoformat()}
    early = verify.verify_legs([leg], game, now=now)[0]
    assert early['status'] == '⚠️ MINUTES_UNCONFIRMED' and early.get('outcome') != 'void'
    late = verify.verify_legs([leg], game, now=now + timedelta(hours=46))[0]
    assert late['outcome'] == 'void' and late['void_reason'] == verify.NO_STATS_VOID_REASON
    # Without a sealed tip, the Sydney game day bounds the wait.
    game.pop('original_start_time')
    game['sydney_date'] = (now - timedelta(days=4)).date().isoformat()
    assert verify.verify_legs([leg], game, now=now)[0]['outcome'] == 'void'
    game['sydney_date'] = now.date().isoformat()
    assert verify.verify_legs([leg], game, now=now)[0].get('outcome') != 'void'


def test_zero_minute_no_stats_ledger_void_is_recorded_after_deadline(tmp_path):
    import json
    from datetime import datetime, timedelta, timezone
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_market_ledger as ledger
    player = _zero_minute_no_stats_player()
    now = datetime.now(timezone.utc)
    day = (now - timedelta(days=1)).date().isoformat()
    root = tmp_path / 'ledger'
    ledger.append_rows(root, day, [{'row_type': 'model_obs', 'target_date': day, 'game_tag': 'BOS_DET',
                                    'player': player['name'], 'market': 'ast', 'line': 4.5, 'side': 'over'}])
    path = tmp_path / 'results.json'
    path.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'games': [{
        'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'}, 'players': [player],
        'original_start_time': (now - timedelta(hours=2)).isoformat()}]}))
    assert ledger.settle(day, path, root=root, now=now)['appended'] == 0
    assert ledger.settle(day, path, root=root, now=now + timedelta(hours=47))['appended'] == 1
    row = next(r for r in ledger.read_rows(root, day) if r['row_type'] == 'settlement')
    assert row['outcome'] == 'void' and row['void_reason'] == 'zero_minutes_no_stats_48h'


def test_archived_day_is_retried_after_zero_minutes_deadline(tmp_path, monkeypatch):
    import json
    from datetime import datetime, timedelta, timezone
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_market_ledger as ledger
    import nba_daily_schedule as schedule

    now = datetime.now(timezone.utc)
    day = (now - timedelta(days=3)).date().isoformat()
    today = (now - timedelta(days=1)).date().isoformat()
    root, archive = tmp_path / 'ledger', tmp_path / 'archive'
    archive.mkdir()
    player = _zero_minute_no_stats_player()
    ledger.append_rows(root, day, [{'row_type': 'model_obs', 'target_date': day, 'game_tag': 'BOS_DET',
                                    'player': player['name'], 'market': 'ast', 'line': 4.5, 'side': 'over'}])
    brief = ledger.results_brief_for(archive, day)
    brief.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'games': [{
        'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'}, 'players': [player],
        'original_start_time': (now - timedelta(hours=49)).isoformat()}]}))
    assert ledger.settle(day, brief, root=root, now=now - timedelta(hours=45))['appended'] == 0
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(schedule, 'archived_dirs', lambda d: [archive] if d == day else [])
    monkeypatch.setattr(schedule, 'live_dir', lambda d: tmp_path / 'missing')
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: root)
    monkeypatch.setattr(schedule, '_settle_featured_shadow', lambda *args: None)
    monkeypatch.setattr(schedule, 'NBA_ANALYSIS', tmp_path)
    for name in ('_sgm_edge_step', '_sgm_buffer_step', '_ou_sgm_step', '_slips_shadow'):
        monkeypatch.setattr(schedule, name, lambda *args: None)
    class Log:
        def step(self, *args, **kwargs):
            pass
    schedule.catch_up_postgame(today, Log())
    rows = [r for r in ledger.read_rows(root, day) if r['row_type'] == 'settlement']
    assert len(rows) == 1 and rows[0]['outcome'] == 'void'
    assert rows[0]['void_reason'] == 'zero_minutes_no_stats_48h'
    assert (tmp_path / f'dashboard_pending_{day}.json').exists()
    monkeypatch.setattr(schedule, '_deploy', lambda *args: 'ok')
    schedule.catch_up_postgame(today, Log())
    assert len([r for r in ledger.read_rows(root, day) if r['row_type'] == 'settlement']) == 1
    assert not (tmp_path / f'dashboard_pending_{day}.json').exists()


def test_archive_not_blocked_by_unresolvable_observation_leg(tmp_path, monkeypatch, capsys):
    """覆核情境：model_obs 腳球員對唔上（Sportsbet『Bones』vs ESPN『Nah'Shon』），正式組合已結清。"""
    import json
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_daily_review_archive as archive
    from nba_daily_auto import nba_market_ledger as ledger
    day = '2026-10-21'
    source = tmp_path / f'{day} NBA Analysis'
    source.mkdir()
    (source / 'Game_BOS_DET_Full_Analysis.md').write_text('report')
    results = source / 'Results_Brief_2026-10-20.json'
    results.write_text(json.dumps({'_version': 'RESULTS_BRIEF_V1', 'date': '2026-10-20', 'games': [{
        'game_id': 'espn:1', 'status': 'Final', 'away': {'team': 'BOS'}, 'home': {'team': 'DET'},
        'players': [{'name': "Nah'Shon Hyland", 'minutes': '12:00', 'pts': 7, 'reb': 1, 'ast': 2},
                    {'name': 'Jayson Tatum', 'minutes': '36:00', 'pts': 31, 'reb': 8, 'ast': 5}]}]}))
    verification = source / 'Props_Verification_2026-10-20.json'
    verification.write_text(json.dumps({'summary': {'total_legs': 1, 'hits': 1, 'misses': 0, 'voids': 0, 'unverified': 0}}))
    snapshot = source / 'training.json'
    snapshot.write_text('{}')
    (source / f'Reflector_Run_Summary_{day}.json').write_text(json.dumps({
        'training_snapshot': str(snapshot), 'results_path': str(results),
        'verification_path': str(verification), 'rows_recorded': 1}))
    ledger_root = tmp_path / 'market'
    monkeypatch.setenv(ledger.ENV_ROOT, str(ledger_root))
    ledger.append_rows(ledger_root, day, [{'row_type': 'model_obs', 'target_date': day, 'game_tag': 'BOS_DET',
                                           'player': 'Bones Hyland', 'market': 'pts', 'line': 9.5, 'side': 'over'}])
    monkeypatch.setattr(archive, 'WORKSPACE_ROOT', tmp_path)
    monkeypatch.setattr(archive, 'NBA_ANALYSIS', tmp_path / 'archive')
    monkeypatch.setattr(archive.subprocess, 'run', lambda *a, **k: None)
    monkeypatch.setattr(sys, 'argv', ['archive', '--date', day])
    assert archive.main() == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out['status'] == 'archived'
    assert out['warnings'] == ['market_ledger_legs_pending_including_possible_featured:1']
    assert (tmp_path / 'archive' / source.name / 'Game_BOS_DET_Full_Analysis.md').is_file()


def test_archived_retry_runs_all_settlement_steps_even_without_new_rows(tmp_path, monkeypatch):
    from datetime import date, timedelta
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_daily_schedule as schedule
    day = (date.today() - timedelta(days=1)).isoformat()
    archive = tmp_path / 'archive'
    archive.mkdir()
    (archive / 'brief.json').write_text('{}')
    calls = []
    monkeypatch.setattr(schedule.market_ledger, 'results_brief_for', lambda *a: archive / 'brief.json')
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(schedule, 'archived_dirs', lambda d: [archive] if d == day else [])
    monkeypatch.setattr(schedule, 'live_dir', lambda d: tmp_path / 'missing')
    monkeypatch.setattr(schedule.no_prediction, 'covers_date', lambda p: False)
    monkeypatch.setattr(schedule, '_settle_market_ledger', lambda *a: calls.append('ledger'))
    monkeypatch.setattr(schedule, '_settle_featured_shadow', lambda *a: calls.append('featured'))
    monkeypatch.setattr(schedule, '_sgm_edge_step', lambda *a: calls.append('edge'))
    monkeypatch.setattr(schedule, '_sgm_buffer_step', lambda *a: calls.append('buffer'))
    monkeypatch.setattr(schedule, '_ou_sgm_step', lambda *a: calls.append('ou'))
    monkeypatch.setattr(schedule, '_slips_shadow', lambda *a: calls.append('slips'))
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    class Log:
        def step(self, *args, **kwargs): pass
    schedule.catch_up_postgame(date.today().isoformat(), Log())
    assert calls == ['ledger', 'featured', 'edge', 'buffer', 'ou', 'slips']


def test_bad_old_archive_does_not_stop_catch_up(tmp_path, monkeypatch):
    from datetime import date, timedelta
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_daily_schedule as schedule
    day = (date.today() - timedelta(days=1)).isoformat()
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(schedule, 'archived_dirs', lambda d: [tmp_path] if d == day else [])
    monkeypatch.setattr(schedule, 'live_dir', lambda d: tmp_path / 'missing')
    def broken(_):
        raise ValueError('bad archive')
    monkeypatch.setattr(schedule.no_prediction, 'covers_date', broken)
    calls = []
    class Log:
        def step(self, *args, **kwargs): calls.append((args, kwargs))
    assert schedule.catch_up_postgame(date.today().isoformat(), Log()) == []
    assert any(args == ('archived_ledger_retry', 'failed') for args, _ in calls)


def test_archived_retry_settles_three_leg_sgm_after_ledger_was_already_written(tmp_path, monkeypatch):
    import json
    from datetime import date, timedelta
    sys.path.insert(0, str(ROOT / 'nba_daily_auto'))
    import nba_daily_schedule as schedule
    from nba_daily_auto import nba_market_ledger, nba_ou_sgm
    from datetime import datetime, timezone
    day = (date.today() - timedelta(days=1)).isoformat()
    archive = tmp_path / 'archive'
    archive.mkdir()
    brief = archive / 'brief.json'
    brief.write_text('{}')
    forward = tmp_path / 'forward'
    forward.mkdir()
    path = forward / nba_ou_sgm.FILES[nba_ou_sgm.BUFFER]
    legs = [{'player': name, 'market': 'pts', 'side': 'over', 'ou_line': 1.5} for name in ('A', 'B', 'C')]
    decision = {'row_type': 'decision', 'status': 'selected', 'arm': nba_ou_sgm.BUFFER,
                'day': day, 'game_tag': 'BOS_DET', 'ticket_id': 'ticket', 'legs': legs, 'price': 6.0}
    path.write_text(json.dumps(decision) + '\n')
    rows = [{'row_type': 'settlement', 'target_date': day, 'game_tag': 'BOS_DET',
             'player': name, 'market': 'pts', 'actual': actual, 'outcome': outcome,
             'results_sha256': 'a' * 64, 'settled_at': datetime.now(timezone.utc).isoformat()} for name, actual, outcome in
            [('A', None, 'void'), ('B', 3, 'hit'), ('C', 3, 'hit')]]
    monkeypatch.setattr(nba_market_ledger, 'read_rows', lambda *a: rows)
    monkeypatch.setattr(schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(schedule, 'NBA_ANALYSIS', tmp_path)
    monkeypatch.setattr(schedule, 'archived_dirs', lambda d: [archive] if d == day else [])
    monkeypatch.setattr(schedule, 'live_dir', lambda d: tmp_path / 'missing')
    monkeypatch.setattr(schedule.no_prediction, 'covers_date', lambda p: False)
    monkeypatch.setattr(schedule.market_ledger, 'results_brief_for', lambda *a: brief)
    monkeypatch.setattr(schedule.market_ledger, 'ledger_root', lambda: tmp_path)
    monkeypatch.setattr(schedule, '_settle_market_ledger', lambda *a: None)
    monkeypatch.setattr(schedule, '_settle_featured_shadow', lambda *a: None)
    monkeypatch.setattr(schedule, '_sgm_edge_step', lambda *a: None)
    monkeypatch.setattr(schedule, '_sgm_buffer_step', lambda *a: None)
    monkeypatch.setattr(schedule, '_slips_shadow', lambda *a: None)
    monkeypatch.setattr(schedule, '_deploy', lambda *a: 'ok')
    class Log:
        def step(self, *args, **kwargs): pass
    schedule.catch_up_postgame(date.today().isoformat(), Log())
    assert (tmp_path / f'dashboard_pending_{day}.json').exists()
    schedule.catch_up_postgame(date.today().isoformat(), Log())
    assert not (tmp_path / f'dashboard_pending_{day}.json').exists()
    settled = [row for row in map(json.loads, path.read_text().splitlines()) if row['row_type'] == 'settlement']
    assert len(settled) == 1 and settled[0]['outcome'] == 'void'
    assert [leg['outcome'] for leg in settled[0]['leg_outcomes']] == ['void', 'won', 'won']
