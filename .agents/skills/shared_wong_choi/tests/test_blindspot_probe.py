import hashlib
import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location('blindspot_probe', Path(__file__).resolve().parents[1] / 'blindspot_probe.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_observation_is_sealed_and_late_capture_rejected(tmp_path):
    path = tmp_path / 'sidecar.json'
    payload = {'availability': {'meta': {'availability': {'status': 'verified', 'captured_at_max': '2026-12-01T09:59:00Z'}}, 'injuries': {'ABC': {'Player': 'Out'}}}}
    path.write_text(json.dumps(payload))
    result = probe.availability_observation(path, '2026-12-01T10:00:00Z')
    assert result['source_sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert result['injuries']['ABC']['Player'] == 'Out'
    assert probe.availability_observation(path, '2026-12-01T09:58:00Z') is None
    assert probe.availability_observation(path, '2026-12-01T10:00:00') is None


def test_unverified_or_missing_capture_rejected(tmp_path):
    path = tmp_path / 'sidecar.json'
    path.write_text(json.dumps({'availability': {'meta': {'availability': {'status': 'unverified', 'captured_at': '2026-12-01T09:00:00Z'}}, 'injuries': {}}}))
    assert probe.availability_observation(path, '2026-12-01T10:00:00Z') is None
    path.write_text('{}')
    assert probe.availability_observation(path, '2026-12-01T10:00:00Z') is None


def test_first_observations_replay_and_cutoff(tmp_path):
    def snapshot(name, time, status):
        path = tmp_path / name
        path.write_text(json.dumps({'availability': {'meta': {'availability': {
            'status': 'verified', 'captured_at_max': time}},
            'injuries': {'ABC': {'Player': status}}}}))
        return path
    early = snapshot('early', '2026-12-01T09:00:00Z', 'Questionable')
    out = snapshot('out', '2026-12-01T09:30:00Z', 'Out')
    later = snapshot('later', '2026-12-01T09:45:00Z', 'Out')
    cutoff = '2026-12-01T09:40:00Z'
    result = probe.first_observations([later, out, early], cutoff)
    assert result == probe.first_observations([early, out, later], cutoff)
    assert {x['status']: x['source_path'] for x in result} == {
        'Questionable': str(early), 'Out': str(out)}
    assert all(x['status'] != 'Out' for x in probe.first_observations(
        [out, early], '2026-12-01T09:10:00Z'))


def test_matching_requires_both_residuals_and_never_uses_unknown_event():
    def row(event, role='G', market='fg3m', **extras):
        return dict(day='2026-11-01', starter_out=event, role=role, market=market,
                    three_pa_residual=.1, leg_residual=-.2, **extras)
    rows = [row(True), row(False), row(None), row(False, role='C'), row(False, market='pts')]
    incomplete = row(False); incomplete.pop('three_pa_residual'); rows.append(incomplete)
    groups = probe.matched_groups(rows)
    assert list(groups) == [('G', 'fg3m')]
    assert len(groups[('G', 'fg3m')]['event']) == 1
    assert len(groups[('G', 'fg3m')]['control']) == 1


def test_bootstrap_is_deterministic_and_clusters_dates():
    rows = [dict(day=f'2026-11-{day:02}', starter_out=event, leg_residual=float(event))
            for day in range(1, 11) for event in (True, False)]
    a = probe.day_bootstrap(rows, 'leg_residual')
    assert a == probe.day_bootstrap(list(reversed(rows)), 'leg_residual')
    assert a['estimate'] == a['low'] == a['high'] == 1


def test_done_before_exact_match_and_related_not_conflated(tmp_path):
    ledger, index = tmp_path / 'hypotheses.jsonl', tmp_path / 'INDEX.md'
    ledger.write_text(json.dumps({'id': 'H-1', 'domain': 'nba', 'cohort': 'starter_out:G:fg3m'}) + '\n')
    index.write_text('| EXP-20261203-01 | NBA | absence scenario |\n')
    result = probe.done_before(ledger, index, 'starter_out:G:fg3m')
    assert result == {'exact': ['H-1'], 'related_for_review': ['EXP-20261203-01']}
    assert probe.done_before(ledger, index, 'starter_out:C:pts')['exact'] == []


def test_snapshot_reconstruction_validates_hash_and_creation_time(tmp_path):
    def snap(name, captured, created, status):
        folder = tmp_path / name; folder.mkdir()
        file = folder / 'Game_AAA_BBB_Full_Analysis.md.market_legs.json'
        file.write_text(json.dumps({'availability': {'meta': {'availability': {'status': 'verified', 'captured_at_max': captured}}, 'injuries': {'AAA': {'Player': status}}}}))
        raw = file.read_bytes()
        (folder / 'manifest.json').write_text(json.dumps({'created_at': created, 'files': [{'name': file.name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}]}))
        return folder, file
    old, file = snap('old', '2026-12-01T09:00:00Z', '2026-12-01T09:05:00Z', 'Out')
    future, _ = snap('future', '2026-12-01T09:00:00Z', '2026-12-01T10:05:00Z', 'Out')
    cutoff = '2026-12-01T10:00:00Z'
    obs = probe.snapshot_observations([future, old], 'AAA_BBB', cutoff)
    assert len(obs) == 1 and obs[0]['source_path'] == str(file)
    assert obs == probe.snapshot_observations([old, future], 'AAA_BBB', cutoff)
    file.write_text('{}')
    assert probe.snapshot_observations([old, future], 'AAA_BBB', cutoff) == []


def test_cli_dry_run_does_not_write(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(probe, '_root', lambda: tmp_path)
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'control'))
    before = sorted(tmp_path.rglob('*'))
    assert probe.main(['nba', '--since', '2026-11-01', '--dry-run']) == 0
    assert sorted(tmp_path.rglob('*')) == before
    assert json.loads(capsys.readouterr().out)['nominations'] == []


def test_pipeline_uses_pregame_history_and_deduplicates_lines(tmp_path, monkeypatch):
    from datetime import date, timedelta
    games = []
    for offset in range(6):
        day = (date(2026, 11, 1) + timedelta(days=offset)).isoformat()
        games.append({'date': day, 'event_id': str(offset), 'teams': {'AAA': {}, 'BBB': {}},
                      'players': [dict(espn_id='1', name='Leader', team='AAA', MIN=32, FG3A=8),
                                  dict(espn_id='2', name='Teammate', team='AAA', MIN=20, FG3A=4),
                                  dict(espn_id='3', name='Other', team='BBB', MIN=32, FG3A=5)]})
    games.append({'date': '2026-11-08', 'event_id': 'final', 'teams': {'AAA': {}, 'BBB': {}},
                  'players': [dict(espn_id='2', name='Teammate', team='AAA', MIN=20, FG3A=6, FG3M=3),
                              dict(espn_id='3', name='Other', team='BBB', MIN=30, FG3A=5, FG3M=2)]})
    meeting = tmp_path / 'Wong Choi NBA Analysis/2026-11-09 NBA Analysis'
    snap = meeting / '_prediction_snapshots/one'
    snap.mkdir(parents=True)
    (meeting / 'Results_Brief_2026-11-08.json').write_text(json.dumps({'games': [
        {'game_id': 'espn:final', 'status': 'Final', 'away': {'team': 'AAA'}, 'home': {'team': 'BBB'}}]}))
    side = {'prediction_time': '2026-11-08T16:00:00Z', 'game_date': '2026-11-09T01:00:00Z', 'odds_extraction_time': '2026-11-08T08:00:00Z',
            'availability': {'meta': {'availability': {'status': 'verified', 'captured_at_max': '2026-11-08T09:00:00Z',
                    'rosters': {'AAA': ['Leader', 'Teammate'], 'BBB': ['Other']}}},
                             'injuries': {'AAA': {'Leader': 'Out'}, 'BBB': {}}},
            'legs': [dict(team='AAA', player='Teammate', market='fg3m', side='over', line=line, p_final=prob, price=1.9)
                     for line, prob in [(1.0, .8), (2.0, .52), (3.0, .2)]]}
    path = snap / 'Game_AAA_BBB_Full_Analysis.md.market_legs.json'
    path.write_text(json.dumps(side))
    raw = path.read_bytes()
    (snap / 'manifest.json').write_text(json.dumps({'created_at': '2026-11-08T09:50:00Z', 'snapshot_role': 'production',
        'game_tags': ['AAA_BBB'], 'files': [{'name': path.name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}]}))
    # Both team observations predate the cutoff, but the snapshot was sealed
    # after tip-off and must not replace the verified pregame injury table.
    late = snap.parent / 'late'
    late.mkdir()
    late_side = json.loads(json.dumps(side))
    late_side['availability']['meta']['availability']['team_captured_at'] = {
        'AAA': '2026-11-08T09:30:00Z', 'BBB': '2026-11-08T09:30:00Z'}
    late_side['availability']['injuries']['AAA'] = {}
    late_path = late / path.name
    late_path.write_text(json.dumps(late_side))
    late_raw = late_path.read_bytes()
    (late / 'manifest.json').write_text(json.dumps({'created_at': '2026-11-09T01:01:00Z',
        'snapshot_role': 'production', 'game_tags': ['AAA_BBB'], 'files': [
            {'name': late_path.name, 'bytes': len(late_raw), 'sha256': hashlib.sha256(late_raw).hexdigest()}]}))
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'Horse_Racing_Dashboard'))
    from backend.services import nba_published_analysis
    monkeypatch.setattr(nba_published_analysis, 'verified_published_reports',
                        lambda *a, **kw: [('AAA_BBB', snap / 'report', None, '')])
    rows, counts = probe.cohort(tmp_path, '2026-11-01', games)
    assert counts['events'] == counts['event_player_games'] == 1
    assert len(rows) == 1 and rows[0]['line'] == 2
    assert abs(rows[0]['three_pa_residual'] - .1) < 1e-9
    assert rows[0]['leg_residual'] == .48
    games[-1]['players'] = [p for p in games[-1]['players'] if p['name'] != 'Teammate']
    rows, counts = probe.cohort(tmp_path, '2026-11-01', games)
    assert len(rows) == 1 and rows[0]['leg_residual'] is None
    assert counts['event_player_games'] == 1


def test_candidate_write_is_idempotent(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(probe, '_root', lambda: tmp_path)
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'control'))
    monkeypatch.setattr(probe, 'cached_games', lambda _: [])
    monkeypatch.setattr(probe, 'cohort', lambda *args: ([], {}))
    monkeypatch.setattr(probe, 'analyze', lambda *args: ([], [{'domain': 'nba', 'candidate_key': 'test'}]))
    for _ in range(2):
        assert probe.main(['nba', '--since', '2026-11-01']) == 0
    records = (tmp_path / 'control/learning/blindspot_candidates.jsonl').read_text().splitlines()
    assert len(records) == 1 and json.loads(records[0])['candidate_key'] == 'test'


def test_cohort_list_is_deduplicated(tmp_path):
    ledger = tmp_path / 'ledger'
    ledger.write_text(json.dumps({'id': 'H', 'domain': 'nba', 'cohort': ['other', 'key']}) + '\n')
    assert probe.done_before(ledger, tmp_path / 'index', 'key')['exact'] == ['H']


def test_latest_complete_table_removes_old_out_and_excludes_missing_team(tmp_path):
    def snap(name, time, injuries):
        folder = tmp_path / name
        folder.mkdir()
        path = folder / 'Game_AAA_BBB_Full_Analysis.md.market_legs.json'
        path.write_text(json.dumps({'availability': {'meta': {'availability': {'status': 'verified', 'captured_at_max': time}}, 'injuries': injuries}}))
        raw = path.read_bytes()
        (folder / 'manifest.json').write_text(json.dumps({'created_at': time, 'files': [{'name': path.name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}]}))
        return folder
    old = snap('old', '2026-12-01T09:00:00Z', {'AAA': {'Leader': 'Out'}, 'BBB': {}})
    new = snap('new', '2026-12-01T09:30:00Z', {'AAA': {}, 'BBB': {}})
    incomplete = snap('incomplete', '2026-12-01T09:40:00Z', {'AAA': {}})
    latest = probe.latest_availability([old, new, incomplete], 'AAA_BBB', '2026-12-01T10:00:00Z')
    assert latest['injuries']['AAA'] == {}
    assert latest['first_observations'][0]['status'] == 'Out'
    assert probe.latest_availability([incomplete], 'AAA_BBB', '2026-12-01T10:00:00Z') is None


def test_cutoff_minimum_and_linked_run_priority(tmp_path):
    manifest = {'created_at': '2026-11-08T10:30:00Z'}
    assert probe.prediction_cutoff(manifest, '2026-11-09').isoformat() == '2026-11-08T10:00:00+00:00'
    assert probe.prediction_cutoff(manifest, '2026-11-09', '2026-11-08T09:30:00Z').isoformat() == '2026-11-08T09:30:00+00:00'
    manifest['created_at'] = '2026-11-08T09:45:00Z'
    assert probe.prediction_cutoff(manifest, '2026-11-09').isoformat() == '2026-11-08T09:45:00+00:00'
    log = {'mode': 'pregame', 'target_date': '2026-11-09', 'started_at': '2026-11-08T09:30:00Z',
           'steps': [{'step': 'prediction_snapshot', 'status': 'ok', 'snapshot': '/archive/one'}]}
    (tmp_path / 'run-test-pregame.json').write_text(json.dumps(log))
    assert probe.run_starts([tmp_path])[('2026-11-09', 'one')] == '2026-11-08T09:30:00+00:00'


def test_injury_after_sydney_21_excluded(tmp_path):
    path = tmp_path / 'injury.json'
    path.write_text(json.dumps({'availability': {'meta': {'availability': {
        'status': 'verified', 'captured_at': '2026-11-08T10:01:00Z'}},
        'injuries': {'AAA': {'Player': 'Out'}, 'BBB': {}}}}))
    cutoff = probe.prediction_cutoff({'created_at': '2026-11-08T10:30:00Z'}, '2026-11-09')
    assert probe.availability_observation(path, cutoff.isoformat()) is None


def test_cross_cutoff_team_times_and_legacy_rejected(tmp_path):
    path = tmp_path / 'side.json'
    meta = {'status': 'verified', 'captured_at': '2026-12-01T09:00:00Z',
            'team_captured_at': {'AAA': '2026-12-01T09:00:00Z', 'BBB': '2026-12-01T10:01:00Z'}}
    path.write_text(json.dumps({'availability': {'meta': {'availability': meta},
                   'injuries': {'AAA': {}, 'BBB': {'Leader': 'Out'}}}}))
    cutoff = '2026-12-01T10:00:00Z'
    assert probe.availability_observation(path, cutoff)['injuries'] == {'AAA': {}}
    side = tmp_path / 'Game_AAA_BBB_Full_Analysis.md.market_legs.json'
    side.write_bytes(path.read_bytes())
    raw = side.read_bytes()
    (tmp_path / 'manifest.json').write_text(json.dumps({'created_at': '2026-12-01T09:59:00Z',
        'files': [{'name': side.name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()}]}))
    assert probe.latest_availability([tmp_path], 'AAA_BBB', cutoff) is None
    assert probe.first_observations([path], cutoff) == []
    del meta['team_captured_at']
    path.write_text(json.dumps({'availability': {'meta': {'availability': meta}, 'injuries': {'AAA': {}, 'BBB': {}}}}))
    assert probe.availability_observation(path, cutoff) is None
    meta['captured_at_max'] = '2026-12-01T09:59:00Z'
    path.write_text(json.dumps({'availability': {'meta': {'availability': meta}, 'injuries': {'AAA': {}, 'BBB': {}}}}))
    assert set(probe.availability_observation(path, cutoff)['injuries']) == {'AAA', 'BBB'}


def test_tracking_excludes_post_tip_snapshot(tmp_path):
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / 'Horse_Racing_Dashboard'))
    from backend.services.nba_published_analysis import verified_published_reports
    folder = tmp_path / '_prediction_snapshots/one'
    folder.mkdir(parents=True)
    tag = 'AAA_BBB'
    names = [f'Game_{tag}_Full_Analysis.md', f'Sportsbet_Odds_{tag}.json',
             f'Game_{tag}_Full_Analysis.md.market_legs.json', f'nba_game_data_{tag}.json']
    files = []
    for name in names:
        raw = json.dumps({'event_start_time': '2026-11-08T10:00:00Z'}).encode()
        (folder / name).write_bytes(raw)
        files.append({'name': name, 'bytes': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
    manifest = {'sport': 'nba', 'target_date': '2026-11-09', 'append_only': True,
                'snapshot_role': 'production', 'created_at': '2026-11-08T10:01:00Z',
                'game_tags': [tag], 'files': files}
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    assert verified_published_reports(tmp_path, '2026-11-09', lambda *a, **k: (True, None)) == []
    manifest['created_at'] = '2026-11-08T09:59:00Z'
    (folder / 'manifest.json').write_text(json.dumps(manifest))
    assert len(verified_published_reports(tmp_path, '2026-11-09', lambda *a, **k: (True, None))) == 1


def test_odds_time_naive_is_sydney_and_late_odds_detected():
    from datetime import datetime, timezone
    bp = probe
    t = bp._odds_time('2026-12-06T21:30:00')          # 21:30 Sydney (AEDT +11) = 10:30Z
    assert t == datetime(2026, 12, 6, 10, 30, tzinfo=timezone.utc)
    assert bp._odds_time('2026-12-06T10:30:00Z') == t
    cutoff = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)   # 21:00 Sydney
    assert t > cutoff                                   # late odds would be excluded
    assert bp._odds_time(None) is None and bp._odds_time('junk') is None
