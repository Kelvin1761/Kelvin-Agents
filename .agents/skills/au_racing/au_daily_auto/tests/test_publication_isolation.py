"""Exercise the real snapshot admission path, without Cloudflare or extraction."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S
import au_race_versions

SHADOW_LIVE_MATCHES = S._shadow_live_matches_deployment
VERIFY_LIVE = S.verify_live


@pytest.fixture(autouse=True)
def isolate_index(tmp_path, monkeypatch):
    monkeypatch.setattr(au_race_versions, "INDEX_PATH", tmp_path / "versions.sqlite")


@pytest.fixture
def snapshot_fixture(tmp_path, monkeypatch):
    work = tmp_path / 'work'
    work.mkdir()
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    monkeypatch.setattr(S, 'WORK_DIR', work)
    log = S.RunLog('evening', S.date(2026, 10, 23), tmp_path / 'run.json', notify=False)
    base = {'meetings':[{'date':'2026-10-25','venue':'ShaTin','region':'HKJC'}],
            'races':{'2026-10-25|ShaTin':{'races_by_analyst':{'Kelvin':[{'race_number':1}]}}}}

    def download(_log, target):
        target.write_text(json.dumps(base))
        return target

    def merge(command, **kwargs):
        meeting_dirs = [Path(command[i + 1]) for i, arg in enumerate(command)
                        if arg == '--au-meeting-dir']
        if any('Broken' in folder.name for folder in meeting_dirs):
            return 2, 'parser rejected bad meeting'
        payload = json.loads(Path(command[command.index('--base-snapshot')+1]).read_text())
        for folder in meeting_dirs:
            venue = S.venue_from_folder(folder.name)
            key = f'2026-10-24|{venue}'
            payload['meetings'] = [m for m in payload['meetings'] if m['venue'] != venue]
            payload['meetings'].append({'date':'2026-10-24','venue':venue,'region':'AU'})
            payload['races'][key] = {'races_by_analyst':{'Kelvin':[{'race_number':1}]}}
        Path(command[command.index('--output-json')+1]).write_text(json.dumps(payload))
        assert '--json-only' in command and '--output-html' not in command
        return 0, 'ok'

    monkeypatch.setattr(S, 'download_live_snapshot', download)
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *a: None)
    monkeypatch.setattr(S, 'run_cmd', merge)
    monkeypatch.setattr(S, 'check_data_contract', lambda _l, fs: ['dead'] if any('Dead' in f.name for f in fs) else [])
    monkeypatch.setattr(S, 'deploy_dashboard', lambda *a: {'ok':True})
    monkeypatch.setattr(S, 'verify_live', lambda *a, **k: {'ok':True})
    monkeypatch.setattr(S, '_shadow_live_matches_deployment', lambda receipt: True)
    return log, work


def folders(tmp_path, *names):
    out = []
    for name in names:
        f = tmp_path / f'2026-10-24 {name} Race 1-1'
        f.mkdir()
        out.append(f)
    return out


def test_dead_and_broken_meetings_do_not_block_healthy_or_hkjc(snapshot_fixture, tmp_path):
    log, work = snapshot_fixture
    candidates = folders(tmp_path, 'Alpha', 'Dead', 'Broken', 'Gamma')
    assert S.step_dashboard(log, candidates, [], isolate_failures=True,
                            recover_unpublished=False, retain_intermediates=False)
    validation = log.data['dashboard_validation']
    assert set(validation['meetings']) == {'2026-10-25|ShaTin', '2026-10-24|Alpha', '2026-10-24|Gamma'}
    assert set(log.data['publication_rejected']) == {candidates[1].name, candidates[2].name}
    assert len(list(work.glob('merge-*.json'))) == 1
    assert not list(work.glob('merge-*.html'))


def test_closed_queue_never_auto_sweeps_unsubmitted_local_meetings(snapshot_fixture, tmp_path, monkeypatch):
    log, _ = snapshot_fixture
    recovered = Mock(side_effect=AssertionError('must not inspect mutable local inputs'))
    monkeypatch.setattr(S, 'unpublished_local_meetings', recovered)
    assert S.step_dashboard(log, folders(tmp_path, 'Alpha'), [],
                            recover_unpublished=False, isolate_failures=True)
    recovered.assert_not_called()


def test_pending_analysis_is_excluded_only_in_isolation_mode(snapshot_fixture, tmp_path):
    log, _ = snapshot_fixture
    candidates = folders(tmp_path, 'Pending', 'Alpha')
    (candidates[0] / S.ANALYSIS_PENDING).touch()
    assert S.step_dashboard(log, candidates, [], recover_unpublished=False, isolate_failures=True)
    assert candidates[0].name in log.data['publication_rejected']
    assert '2026-10-24|Alpha' in log.data['dashboard_validation']['meetings']


def test_morning_keeps_one_batch_and_never_starts_background_publisher(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    log = S.RunLog('morning', S.date(2026,10,24), tmp_path / 'run.json', notify=False)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [])
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda *a: True)
    publish = Mock(return_value=True)
    monkeypatch.setattr(S, 'step_dashboard', publish)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [])
    monkeypatch.setattr(S, 'step_mirror_reports', lambda *a: None)
    monkeypatch.setattr(S, 'push_run_summary', lambda *a: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=True, skip_analysis=True,
                           skip_deploy=True, max_meetings=0, rounds=1, round_gap=0)
    assert S.run_morning(log, args, S.date(2026,10,24)) == 0
    publish.assert_called_once()
    assert publish.call_args.kwargs['isolate_failures'] is True


def test_only_complete_meetings_trigger_evening_publication_callback(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    log = S.RunLog('evening', S.date(2026,10,23), tmp_path / 'run.json', notify=False)
    candidates = folders(tmp_path, 'Alpha', 'Beta')
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {'2026-10-24':{'Alpha':{},'Beta':{}}})
    monkeypatch.setattr(S, 'api_day_meetings', lambda *a, **k: [])
    monkeypatch.setattr(S, 'fetch_date_index', lambda *a, **k: {
        'alpha':{'meetingId':'1','races':['1']}, 'beta':{'meetingId':'2','races':['2']}})
    monkeypatch.setattr(S, 'analyse_one_meeting', Mock(side_effect=[(candidates[0],True,True),
                                                                  (candidates[1],False,True)]))
    callback = Mock()
    S.step_analyse_next_day(log, S.date(2026,10,23), rounds=1, on_complete=callback)
    callback.assert_called_once_with(candidates[0])


def test_callback_failure_does_not_stop_next_meeting(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path / 'logs'))
    log = S.RunLog('evening', S.date(2026,10,23), tmp_path / 'run.json', notify=False)
    candidates = folders(tmp_path, 'Alpha', 'Beta')
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {'2026-10-24':{'Alpha':{},'Beta':{}}})
    monkeypatch.setattr(S, 'api_day_meetings', lambda *a, **k: [])
    monkeypatch.setattr(S, 'fetch_date_index', lambda *a, **k: {
        'alpha':{'meetingId':'1','races':['1']}, 'beta':{'meetingId':'2','races':['2']}})
    monkeypatch.setattr(S, 'analyse_one_meeting', Mock(side_effect=[(f,True,True) for f in candidates]))
    callback = Mock(side_effect=[RuntimeError('worker crashed'),None])
    assert S.step_analyse_next_day(log, S.date(2026,10,23), rounds=1,
                                   on_complete=callback) == candidates
    assert callback.call_count == 2
    assert candidates[0].name in log.data['publication_rejected']


@pytest.mark.parametrize('enabled', [True, False])
def test_evening_uses_background_callbacks_or_explicit_batch_rollback(tmp_path, monkeypatch, enabled):
    import au_progressive_publish as P
    monkeypatch.setenv('WC_AU_PROGRESSIVE_PUBLISH', '1' if enabled else '0')
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path/'logs'))
    log = S.RunLog('evening', S.date(2026,10,23), tmp_path/'run.json', notify=False)
    candidates = folders(tmp_path, 'Alpha', 'Beta')
    now = S.stamp()
    log.data.update(started_at=now, cloudflare_deployment={
        'ok': True, 'completed_at': now, 'shadow_payload_sha256': '1'*64,
        'verified': {'ok': True, 'generated_at': now, 'live_payload_sha256': '1'*64}})
    publisher = Mock()
    publisher.finish.return_value = {'published':{'Alpha':'1'},'complete':True}
    factory = Mock(return_value=publisher)
    monkeypatch.setattr(P, 'ProgressivePublisher', factory)
    analyse = Mock(return_value=candidates)
    dashboard = Mock(return_value=True)
    monkeypatch.setattr(S, 'step_analyse_next_day', analyse)
    monkeypatch.setattr(S, 'step_dashboard', dashboard)
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda *a: True)
    monkeypatch.setattr(S, 'step_mirror_reports', lambda *a: None)
    monkeypatch.setattr(S, 'push_run_summary', lambda *a: None)
    monkeypatch.setattr(S, 'step_trainer_residual_table', lambda *a: None)
    monkeypatch.setattr(S, 'step_trainer_residual_shadow', lambda *a: None)
    # These real nightly jobs read corpora and may publish or write state.
    nightly = []
    for name in ("step_speed_shadow", "step_speed_recency_shadow",
                 "step_l600_recency_forward", "step_draw_forward",
                 "step_overseas_proxy_forward", "step_heavy_h2_forward",
                 "step_debut_neutral_forward", "step_lpos_forward",
                 "step_age_upnil_forward", "step_pr1_shadow_forward",
                 "step_fq_floor_forward", "step_speed_forward",
                 "step_s2_forward", "step_h1_forward", "step_hyp_forward",
                 "step_sb_betfair_forward", "step_forward_tracker",
                 "step_calibration_shadow", "step_post_review"):
        job = Mock(name=name)
        monkeypatch.setattr(S, name, job)
        nightly.append(job)
    monkeypatch.setattr(S, 'close_browser', lambda *a: None)
    args = SimpleNamespace(skip_review=True, skip_results_ingest=True, skip_speed_shadow=True,
                           skip_deploy=False, skip_analysis=False, max_meetings=0,
                           rounds=1, round_gap=0)
    assert S.run_evening(log,args,S.date(2026,10,23)) == 0
    assert all(not job.called for job in nightly)
    if enabled:
        factory.assert_called_once()
        assert analyse.call_args.kwargs['on_complete'] == publisher.submit
        publisher.finish.assert_called_once()
        publisher.abort.assert_called_once()
        dashboard.assert_not_called()
    else:
        factory.assert_not_called()
        dashboard.assert_called_once()
        assert dashboard.call_args.kwargs['isolate_failures']


def test_shadow_index_failure_does_not_change_deploy(snapshot_fixture, tmp_path, monkeypatch):
    import au_race_versions
    log, _ = snapshot_fixture
    candidates = folders(tmp_path, 'Alpha')
    log.data['au_shadow_receipts'] = [{'meeting': candidates[0].name, 'races': []}]
    deploy = Mock(return_value={'ok': True})
    monkeypatch.setattr(S, 'deploy_dashboard', deploy)
    monkeypatch.setattr(au_race_versions, 'RaceVersions', Mock(side_effect=RuntimeError('locked or corrupt')))
    assert S.SHADOW_ONLY is True
    assert S.step_dashboard(log, candidates, [], recover_unpublished=False, isolate_failures=True)
    deploy.assert_called_once()
    assert log.data['au_race_versions_shadow']['errors'] == 1
    assert log.data['cloudflare_deployment']['verified']['ok'] is True


def test_shadow_expired_race_does_not_stop_other_race(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import hashlib
    import au_race_versions as versions
    folder = folders(tmp_path, 'Alpha')[0]
    now = datetime.now(timezone.utc)
    index_path = tmp_path / 'versions.sqlite'
    monkeypatch.setattr(versions, 'INDEX_PATH', index_path)
    log = S.RunLog('test', now.date(), tmp_path / 'run.json', notify=False)
    def candidate(name, captured):
        snap = folder / '_prediction_snapshots' / name
        snap.mkdir(parents=True)
        raw = json.dumps({'domain': 'au', 'event_id': folder.name,
                          'created_at': captured.isoformat(), 'files': [
                              {'name': 'Race_1_Logic.json'}, {'name': 'Race_2_Logic.json'}]}).encode()
        (snap / 'manifest.json').write_bytes(raw)
        return {'meeting': folder.name, 'snapshot': str(snap), 'races': [
            {'race': race, 'prediction_id': name, 'manifest_sha256': hashlib.sha256(raw).hexdigest()}
            for race in (1, 2)]}
    starts = {'1': (now - timedelta(minutes=1)).timestamp(),
              '2': (now + timedelta(hours=1)).timestamp()}
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': starts}))
    old = candidate('old', now - timedelta(minutes=10))
    new = candidate('new', now - timedelta(minutes=5))
    S._shadow_candidates(log, folder, old)
    monkeypatch.setattr(S, "_shadow_input_matches", lambda *a: True)
    idx = versions.RaceVersions(index_path)
    for race in (1, 2):
        start = datetime.fromtimestamp(starts[str(race)], timezone.utc)
        monkeypatch.setattr(versions, '_now_utc', lambda: start - timedelta(minutes=3))
        idx.publish(folder.name, race, 'old', expected_id=None, start_at=start)
    monkeypatch.setattr(versions, '_now_utc', lambda: now)
    S._shadow_candidates(log, folder, new)
    log.data['au_shadow_receipts'] = [new]
    payload = {'races': {S.archive_dashboard_key(folder.name): {'races_by_analyst': {'a': [{'race_number': 1}, {'race_number': 2}]}}}}
    S._shadow_publish(log, [folder], payload)
    assert idx.get_published(folder.name, 1)['prediction_id'] == 'old'
    assert idx.get_published(folder.name, 2)['prediction_id'] == 'new'
    assert log.data['au_race_versions_shadow']['errors'] == 1
    assert versions.report(index_path, '2026-10-24')[0]['rejected_after_start'] == 1


@pytest.mark.parametrize('mode', ['normal', 'progressive'])
@pytest.mark.parametrize('failure', ['manifest', 'sqlite', 'receipt'])
def test_shadow_faults_match_baseline_publication(snapshot_fixture, tmp_path, monkeypatch, mode, failure):
    import au_progressive_publish as P
    folder = folders(tmp_path, 'Alpha')[0]
    for suffix, data in [('Logic.json', '{}'), ('Auto_Analysis.md', 'analysis'),
                         ('Auto_Scoring.csv', 'horse,score\na,1\n')]:
        (folder / f'Race_1_{suffix}').write_text(data)
    (folder / 'manifest.json').write_text('{}')
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': 2000000000}}))
    monkeypatch.setattr(S, 'scoring_recommendations', lambda *a, **k: [])
    monkeypatch.setattr(S, 'build_feature_projection', lambda *a, **k: {})
    monkeypatch.setattr(S, 'create_immutable_snapshot', lambda *a, **k: folder)
    monkeypatch.setattr(S, 'validate_snapshot_projection', lambda *a: [1])
    monkeypatch.setattr(S, 'record_prediction_decision_if_configured', lambda **k: {'status': 'appended', 'prediction_id': 'p'})
    monkeypatch.setattr(S, 'close_browser', lambda *a: None)
    outputs = []
    for baseline in (True, False):
        with monkeypatch.context() as patch:
            log = S.RunLog('test', S.date(2026, 10, 23), tmp_path / f'{baseline}.json', notify=False)
            patch.setattr(S, 'SHADOW_ONLY', not baseline)
            if not baseline and failure == 'receipt':
                patch.setattr(S, '_shadow_receipt', Mock(side_effect=OSError('receipt')))
            if not baseline and failure == 'sqlite':
                patch.setattr(au_race_versions, 'RaceVersions', Mock(side_effect=OSError('sqlite')))
            if not baseline and failure == 'manifest':
                original = Path.read_bytes
                failed = [False]
                def read(path):
                    if path.name == 'manifest.json' and not failed[0]:
                        failed[0] = True
                        raise OSError('manifest')
                    return original(path)
                patch.setattr(Path, 'read_bytes', read)
            if mode == 'normal':
                assert S.step_prediction_evidence(log, [folder])
                published_folder = folder
            else:
                publisher = P.ProgressivePublisher(S, log, [])
                patch.setattr(publisher, '_start', lambda: None)
                publisher.submit(folder)
                assert len(publisher.queue['jobs']) == 1
                published_folder = Path(publisher.queue['jobs'][0]['folder'])
            deployed = []
            patch.setattr(S, 'deploy_dashboard', lambda log, path, expect_absent: deployed.append(json.loads(path.read_text())) or {'ok': True})
            ok = S.step_dashboard(log, [published_folder], [], recover_unpublished=False, isolate_failures=True)
            # The synthetic fixture has no runners or odds; remove that unrelated quality issue.
            log.data['dashboard_validation']['quality_issues'] = []
            exit_code = S.finish_run(log, ok, False)
            outputs.append((ok, exit_code, log.data['status'], deployed))
    assert outputs[0] == outputs[1]
    assert outputs[1][:3] == (True, S.EXIT_OK, 'ok')


def test_failed_verification_never_advances_shadow(snapshot_fixture, tmp_path, monkeypatch):
    log, _ = snapshot_fixture
    advance = Mock()
    monkeypatch.setattr(S, '_shadow_publish', advance)
    monkeypatch.setattr(S, 'verify_live', lambda *a, **k: {'ok': False})
    assert not S.step_dashboard(log, folders(tmp_path, 'Alpha'), [], recover_unpublished=False)
    advance.assert_not_called()


def test_recovered_meeting_without_evidence_is_reported(snapshot_fixture, tmp_path, monkeypatch):
    log, _ = snapshot_fixture
    recovered = folders(tmp_path, 'Alpha')
    monkeypatch.setattr(S, 'unpublished_local_meetings', lambda *a: recovered)
    assert S.step_dashboard(log, [], [], recover_unpublished=True)
    assert log.data['au_race_versions_shadow']['errors'] == 1
    assert any('matching evidence missing' in str(w) for w in log.data['warnings'])


def test_shadow_rejects_changed_publication_inputs(tmp_path):
    import hashlib
    folder = folders(tmp_path, 'Alpha')[0]
    hashes = {}
    for suffix in ('Logic.json', 'Auto_Analysis.md', 'Auto_Scoring.csv'):
        name = f'Race_1_{suffix}'
        content = suffix.encode()
        (folder / name).write_bytes(content)
        hashes[name] = hashlib.sha256(content).hexdigest()
    assert S._shadow_input_matches(folder, {'input_hashes': hashes})
    (folder / 'Race_1_Logic.json').write_text('changed')
    assert not S._shadow_input_matches(folder, {'input_hashes': hashes})


def test_shadow_surrogate_exception_does_not_break_runlog_flush(tmp_path, monkeypatch):
    log = S.RunLog('test', S.date(2026, 10, 23), tmp_path / 'run.json', notify=False)
    monkeypatch.setattr(S, 'validate_snapshot_projection', Mock(side_effect=ValueError('bad \udcff')))
    S._shadow_receipt(log, tmp_path, tmp_path, [], {})
    log.flush()
    assert log.data['au_race_versions_shadow']['errors'] == 1
    assert r'\udcff' in log.data['warnings'][0]['message']


def test_missing_generation_is_not_verified_or_advanced(snapshot_fixture, tmp_path, monkeypatch):
    monkeypatch.setattr(S.time, 'sleep', lambda _: None)
    log, work = snapshot_fixture
    folder = folders(tmp_path, 'Alpha')[0]
    deployed = {'meta': {'generated_at': '2026-10-24T12:00:00+00:00'},
                'meetings': [{'date': '2026-10-24', 'venue': 'Alpha'},
                             {'date': '2026-10-25', 'venue': 'ShaTin'}]}
    log.data['started_at'] = '2026-10-24T11:59:00+00:00'
    old = {'meetings': deployed['meetings']}
    dist = tmp_path / 'dashboard' / '.cloudflare_dist'
    dist.mkdir(parents=True)
    (dist / 'dashboard-data.json').write_text(json.dumps(deployed))
    def download(log, target):
        target.write_text(json.dumps(old))
        return target

    receipt = S.dashboard_digest(dist / 'dashboard-data.json')
    import shutil
    shutil.rmtree(dist)
    monkeypatch.setattr(S, 'deploy_dashboard', lambda *a: {
        'ok': True, 'shadow_payload_sha256': receipt, 'completed_at':'2026-10-24T12:00:30+00:00'})
    monkeypatch.setattr(S, '_shadow_live_matches_deployment', SHADOW_LIVE_MATCHES)
    monkeypatch.setattr(S, 'verify_live', VERIFY_LIVE)
    original_download = S.download_live_snapshot
    monkeypatch.setattr(S, 'download_live_snapshot',
                        lambda log, target: download(log, target) if target.name == 'verify-live.json'
                        else original_download(log, target))
    advance = Mock()
    monkeypatch.setattr(S, '_shadow_publish', advance)
    assert not S.step_dashboard(log, [folder], [], recover_unpublished=False)
    advance.assert_not_called()
    verified = log.data['cloudflare_deployment']['verified']
    assert verified['ok'] is False and verified['stale'] is True
    assert verified['attempt'] == 6 and verified['generated_at'] is None


def test_timetable_only_update_does_not_seal_meeting(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    log.data['timetables_changed'] = [str(folder)]
    evidence = Mock(return_value=True)
    board = Mock(return_value=True)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [])
    monkeypatch.setattr(S, 'step_prediction_evidence', evidence)
    monkeypatch.setattr(S, 'step_dashboard', board)
    for name in ('step_exotic_shadow', 'step_mirror_reports', 'push_run_summary', 'push_betting'):
        monkeypatch.setattr(S, name, lambda *a, **k: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=True, skip_analysis=True,
                           skip_deploy=True, max_meetings=0, rounds=1, round_gap=0)
    S.run_morning(log, args, S.date(2026, 10, 24))
    assert evidence.call_args.args[1] == []
    assert board.call_args.args[1] == [folder]


def test_morning_seals_only_rebuilt_races_still_unstarted(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [1, 2]}
    monkeypatch.setattr(S, 'step_refresh_active', lambda *a, **k: [folder])
    monkeypatch.setattr(S, '_race_is_future', lambda _folder, race: race == 2)
    monkeypatch.setattr(S, 'step_race_start_times', lambda *a: None)
    evidence = Mock(return_value=True)
    monkeypatch.setattr(S, 'step_prediction_evidence', evidence)
    monkeypatch.setattr(S, 'step_dashboard', lambda *a, **k: True)
    for name in ('step_exotic_shadow', 'step_mirror_reports', 'push_run_summary', 'push_betting'):
        monkeypatch.setattr(S, name, lambda *a, **k: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=True,
                           skip_deploy=True, max_meetings=0, rounds=1, round_gap=0)
    S.run_morning(log, args, S.date(2026, 10, 24))
    assert evidence.call_args.args[1] == [folder]
    assert log.data['per_race_refreshed'][folder.name] == [2]


def test_each_race_rechecked_immediately_before_sealing(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [1, 2]}
    checks = iter([True, False])
    monkeypatch.setattr(S, '_race_is_future', lambda *args: next(checks))
    seal = Mock(return_value={'race': 1})
    monkeypatch.setattr(S, '_seal_one_race_evidence', seal)
    assert S.step_prediction_evidence(log, [folder])
    assert seal.call_count == 1
    assert seal.call_args.args[2] == 1


def test_race_start_during_projection_does_not_create_snapshot(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    monkeypatch.setattr(S, 'scoring_recommendations', lambda *args, **kwargs: [])
    monkeypatch.setattr(S, 'build_feature_projection', lambda *args, **kwargs: b'{}')
    monkeypatch.setattr(S, '_race_is_future', lambda *args: False)
    create = Mock()
    monkeypatch.setattr(S, 'create_immutable_snapshot', create)
    assert S._seal_one_race_evidence(log, folder, 1, tmp_path) is None
    create.assert_not_called()


def test_race_start_during_snapshot_copy_rejects_evidence(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    import shared_wong_choi.immutable_snapshot as snapshots

    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    start = datetime.now(timezone.utc) + timedelta(hours=1)
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': start.isoformat()}}))
    (folder / 'Race_1_Auto_Scoring.csv').write_text('horse,score\nA,1\n')
    monkeypatch.setattr(S, 'scoring_recommendations', lambda *args, **kwargs: [])
    monkeypatch.setattr(S, 'build_feature_projection', lambda *args, **kwargs: b'{}')
    original_copy = snapshots._copy_bound_source
    class Clock(datetime):
        current = datetime.now(timezone.utc)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)

    def copy_then_start(*args):
        original_copy(*args)
        Clock.current = start

    monkeypatch.setattr(snapshots, 'datetime', Clock)
    monkeypatch.setattr(snapshots, '_copy_bound_source', copy_then_start)
    record = Mock()
    monkeypatch.setattr(S, 'record_prediction_decision_if_configured', record)
    assert S._seal_one_race_evidence(log, folder, 1, tmp_path) is None
    record.assert_not_called()
    assert not list((folder / '_prediction_snapshots').glob('*/manifest.json'))
    assert any('封印完成時' in str(item) for item in log.data.get('warnings', []))


@pytest.mark.parametrize("live, matches", [
    ({"meta": {"generated_at": "now"}, "data": [1, 2]}, True),
    ({"meta": {"generated_at": "now"}, "data": [1, 3]}, False),
])
def test_shadow_compares_full_live_payload_after_dist_removed(tmp_path, monkeypatch, live, matches):
    import shutil
    dist = tmp_path / "dist"
    dist.mkdir()
    deployed = dist / "dashboard-data.json"
    deployed.write_text('{"data":[1,2],"meta":{"generated_at":"now"}}')
    receipt = S.dashboard_digest(deployed)
    shutil.rmtree(dist)
    (tmp_path / "verify-live.json").write_text(json.dumps(live, indent=2))
    monkeypatch.setattr(S, "WORK_DIR", tmp_path)
    assert S._shadow_live_matches_deployment(receipt) is matches
    assert not S._shadow_live_matches_deployment(None)


def test_shadow_rejects_missing_generated_at(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "WORK_DIR", tmp_path)
    (tmp_path / "verify-live.json").write_text('{"meta": {}}')
    with pytest.raises(ValueError):
        S._shadow_live_matches_deployment("a" * 64)


@pytest.mark.parametrize("output, expected", [
    ("WC_DASHBOARD_JSON_SHA256_V1: " + "a" * 64, "a" * 64),
    ("", None),
    ("WC_DASHBOARD_JSON_SHA256_V1: broken", None),
    ("WC_DASHBOARD_JSON_SHA256_V1: " + "a" * 64 + "\nWC_DASHBOARD_JSON_SHA256_V1: " + "a" * 64, None),
])
def test_deploy_receipt_must_be_unique_and_valid(tmp_path, monkeypatch, output, expected):
    monkeypatch.setattr(S, "run_cmd", lambda *a, **k: (0, output))
    result = S.deploy_dashboard(None, tmp_path / "snapshot.json")
    assert result["ok"] and result["shadow_payload_sha256"] == expected


def test_failed_attempt_receipt_is_not_reused(tmp_path, monkeypatch):
    outputs = iter([(1, "WC_DASHBOARD_JSON_SHA256_V1: " + "a" * 64), (0, "success")])
    monkeypatch.setattr(S, "run_cmd", lambda *a, **k: next(outputs))
    monkeypatch.setattr(S.time, "sleep", lambda *_: None)
    result = S.deploy_dashboard(Mock(), tmp_path / "snapshot.json")
    assert result["ok"] and result["shadow_payload_sha256"] is None


def test_verified_matching_receipt_advances_shadow(snapshot_fixture, tmp_path, monkeypatch):
    log, work = snapshot_fixture
    folder = folders(tmp_path, 'Alpha')[0]
    payload = {'meta': {'generated_at': '2026-10-24T12:00:00+00:00'}, 'value': 42}
    live = work / 'verify-live.json'
    live.write_text(json.dumps(payload))
    receipt = S.dashboard_digest(live)
    monkeypatch.setattr(S, 'deploy_dashboard', lambda *a: {'ok': True, 'shadow_payload_sha256': receipt})
    monkeypatch.setattr(S, '_shadow_live_matches_deployment', SHADOW_LIVE_MATCHES)
    advance = Mock()
    monkeypatch.setattr(S, '_shadow_publish', advance)
    assert S.step_dashboard(log, [folder], [], recover_unpublished=False)
    advance.assert_called_once()


@pytest.mark.parametrize('case', ['ok', 'packed', 'started', 'unknown', 'abandoned', 'mismatch',
                                  'wrong_field', 'priced', 'merged', 'pending', 'local_started'])
def test_price_gap_only_on_unchanged_future_card(snapshot_fixture, tmp_path, case):
    log, work = snapshot_fixture
    folder = folders(tmp_path, 'Alpha')[0]
    log.data['display_odds'] = {str(folder): [1]}
    key = '2026-10-24|Alpha'
    runner = {'horse_name': 'Alpha', 'horse_number': 1}
    horses = [dict(runner, rank=1)]
    if case == 'priced':
        horses[0].update(market_win_odds=9, market_place_odds=3)
    row = dict(race_number=1, horses=horses, start_time=4102444800,
               top_picks=[runner], abandoned=case == 'abandoned')
    if case in ('started', 'unknown'):
        row['start_time'] = 1 if case == 'started' else None
    if case == 'packed':
        horses[0]['raw_text'] = 'unchanged raw text'
        horses[0]['data_readout'] = ['original']
    payload = {'races': {key: {'meeting': dict(region='au', date='2026-10-24', venue='Alpha'),
                               'races_by_analyst': {'Kelvin': [row]}}},
               'consensus': {key+'|1': {'consensus': {'consensus_horses': [runner]},
                                        'betting_suggestions': [runner]}}}
    if case == 'packed':
        from Horse_Racing_Dashboard import generate_static as builder
        payload = builder.pack_for_transport(payload)
        assert 'horse_fields_gzip' in payload['races'][key]
    base = work / 'base.json'
    base.write_text(json.dumps(payload))
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({
        'races': {'1': 1 if case == 'local_started' else 4102444800}}))
    (folder / 'Race_1_Logic.json').write_text(json.dumps({'horses': {
        '1': {'horse_name': 'Beta' if case == 'mismatch' else 'Alpha'}}}))
    prices = {'1': [4, 2]}
    if case == 'wrong_field':
        prices.update({'8': [9, 3], '9': [11, 4]})
    if case == 'pending':
        (folder / S.ANALYSIS_PENDING).touch()
    (folder / S.ODDS_HISTORY).write_text(json.dumps({
        '1': {'2025-01-01T08:00:00|morning-refresh': prices}}))
    initial = [folder] if case == 'merged' else []
    dest, gated = S._fill_published_odds(log, base, initial)
    assert json.loads(base.read_text()) == payload
    if case == 'packed':
        assert json.loads(dest.read_text())['races'][key]['horse_fields_gzip'] == payload['races'][key]['horse_fields_gzip']
        restored = builder.load_snapshot(dest)['races'][key]['races_by_analyst']['Kelvin'][0]['horses'][0]
        assert restored['raw_text'] == 'unchanged raw text' and restored['data_readout'] == ['original']
    if case not in ('ok', 'packed'):
        assert (dest, gated) == (base, initial)
        return
    assert gated == [folder]
    output = json.loads(dest.read_text())
    race = output['races'][key]['races_by_analyst']['Kelvin'][0]
    assert race['top_picks'] == [runner] and race['horses'][0]['rank'] == 1
    assert race['horses'][0]['market_odds_captured_at'].startswith('2025-01-01')
    group = output['consensus'][key+'|1']
    for item in (race['horses'][0], group['consensus']['consensus_horses'][0],
                 group['betting_suggestions'][0]):
        assert (item['market_win_odds'], item['market_place_odds']) == (4, 2)
    assert S.snapshot_signature(output) != S.snapshot_signature(payload)


def test_dashboard_holds_publication_lock_from_live_read_through_verify(snapshot_fixture, tmp_path, monkeypatch):
    import os
    log, _ = snapshot_fixture
    seen = []
    for name in ('download_live_snapshot', 'run_cmd', 'deploy_dashboard', 'verify_live'):
        original = getattr(S, name)
        def wrapped(*args, _name=name, _original=original, **kwargs):
            seen.append((_name, os.environ.get('_WC_DASHBOARD_PUBLICATION_LOCK_HELD')))
            return _original(*args, **kwargs)
        monkeypatch.setattr(S, name, wrapped)
    assert S.step_dashboard(log, folders(tmp_path, 'Alpha'), [],
                            isolate_failures=True, recover_unpublished=False)
    assert {name for name, _ in seen} == {'download_live_snapshot', 'run_cmd', 'deploy_dashboard', 'verify_live'}
    assert all(held and held.isdigit() for _, held in seen)  # 值係繼承落去嘅鎖 fd 號碼
    assert '_WC_DASHBOARD_PUBLICATION_LOCK_HELD' not in os.environ


def test_price_fill_keeps_undated_win_and_handles_missing_place(snapshot_fixture, tmp_path, monkeypatch):
    from Horse_Racing_Dashboard.backend.services import au_market_odds
    log, work = snapshot_fixture
    folder = folders(tmp_path, 'Alpha')[0]
    log.data['display_odds'] = {str(folder): [1]}
    key = '2026-10-24|Alpha'
    horses = [dict(horse_number=n, horse_name=f'Alpha{n}', market_win_odds=9) for n in range(1, 6)]
    row = dict(race_number=1, horses=horses, start_time=4102444800)
    base = work / 'incomplete.json'
    base.write_text(json.dumps({'races': {key: {'meeting': dict(region='au', date='2026-10-24', venue='Alpha'),
                                   'races_by_analyst': {'Kelvin': [row]}}}}))
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': 4102444800}}))
    (folder / 'Race_1_Logic.json').write_text(json.dumps({'horses': {str(h['horse_number']): h for h in horses}}))
    def partial(meeting, races):
        for i, horse in enumerate(races['Kelvin'][0].horses):
            horse.market_win_odds = 4 if i != 2 else 9
            horse.market_odds_captured_at = '2025-01-01T12:00:00+11:00'
            if i:
                horse.market_place_odds = 2
    monkeypatch.setattr(au_market_odds, 'enrich_au_market_odds', partial)
    dest, gated = S._fill_published_odds(log, base, [])
    assert gated == [folder]
    final = json.loads(dest.read_text())['races'][key]['races_by_analyst']['Kelvin'][0]['horses']
    assert [h['market_win_odds'] for h in final] == [9] * 5
    assert [h.get('market_place_odds') for h in final] == [None, None, 2, None, None]


@pytest.mark.parametrize('change', [
    'later', 'earlier', 'cancelled', 'first_only', 'card_only', 'clock_added', 'unchanged',
])
def test_time_only_change_is_visible_before_no_change_shortcut(snapshot_fixture, tmp_path, monkeypatch, change):
    # Model identities, picks, grades, going and prices stay identical.
    log, _ = snapshot_fixture
    folder = folders(tmp_path, 'Alpha')[0]
    off = 1797735000
    key = '2026-10-24|Alpha'
    log.data['timetables_changed'] = [str(folder)]

    def board(live):
        meta = {'date': '2026-10-24', 'venue': 'Alpha', 'region': 'AU', 'first_start': off}
        nested = dict(meta)
        race = {'race_number': 1, 'start_time': off, 'horses': [{'rank':1, 'horse_number':1}]}
        if live and change == 'clock_added':
            race.pop('start_time')
        if not live:
            if change in ('later', 'earlier'):
                race['start_time'] += 2100 if change == 'later' else -2100
            elif change == 'cancelled':
                race['abandoned'] = True
            elif change == 'first_only':
                meta['first_start'] += 2100
            elif change == 'card_only':
                nested['first_start'] += 2100
        return {'meta': {'generated_at': 'old' if live else 'new'},
                'meetings': [meta], 'races': {key: {'meeting': nested, 'races_by_analyst': {'Kelvin': [race]}}}}

    def download(log, dest):
        dest.write_text(json.dumps(board(True)))
        return dest

    def merge(command, **kwargs):
        Path(command[command.index('--output-json')+1]).write_text(json.dumps(board(False)))
        assert '--json-only' in command and '--output-html' not in command
        return 0, 'ok'

    monkeypatch.setattr(S, 'download_live_snapshot', download)
    monkeypatch.setattr(S, 'run_cmd', merge)
    publish = Mock(return_value={'ok':True})
    monkeypatch.setattr(S, 'deploy_dashboard', publish)
    assert S.step_dashboard(log, [folder], [], recover_unpublished=False)
    assert publish.call_count == (0 if change == 'unchanged' else 1)
    assert not log.data['races_updated'] and not log.data['races_added']


def test_shadow_input_matches_checks_candidate_race_and_names(tmp_path, monkeypatch):
    import hashlib
    folder = folders(tmp_path, 'Alpha')[0]
    hashes = {}
    for suffix in ('Logic.json', 'Auto_Analysis.md', 'Auto_Scoring.csv'):
        name = f'Race_1_{suffix}'
        content = suffix.encode()
        (folder / name).write_bytes(content)
        hashes[name] = hashlib.sha256(content).hexdigest()
    seen = []
    monkeypatch.setattr(au_race_versions, 'check_candidate_race',
                        lambda idx, f, item, entry: seen.append((idx, f, item, entry)))
    item = {'race': 1, 'input_hashes': hashes}
    assert S._shadow_input_matches(folder, item, object(), {'meeting': {}})
    assert len(seen) == 1
    bad_names = {'race': 1, 'input_hashes': {**{'Race_2_Logic.json': hashes['Race_1_Logic.json']},
                                             **{k: v for k, v in hashes.items() if k != 'Race_1_Logic.json'}}}
    assert not S._shadow_input_matches(folder, bad_names, object(), {'meeting': {}})


def test_shadow_publish_verifies_carried_race_and_isolates_failure(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    folder = folders(tmp_path, 'Alpha')[0]
    key = S.archive_dashboard_key(folder.name)
    now = datetime(2026, 10, 24, 1, 0, tzinfo=timezone.utc)
    start = now + timedelta(hours=1)
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': start.timestamp(), '2': start.timestamp()}}))
    log = S.RunLog('test', now.date(), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [2]}
    log.data['au_shadow_receipts'] = [{'meeting': folder.name, 'races': [
        {'race': 2, 'prediction_id': 'p2', 'start_at': start.isoformat(), 'expected_id': None, 'input_hashes': {}}]}]
    payload = {'races': {key: {'races_by_analyst': {'auto': [{'race_number': 1}, {'race_number': 2}]}}}}
    monkeypatch.setattr(S, 'SHADOW_ONLY', True)
    monkeypatch.setattr(au_race_versions, 'INDEX_PATH', tmp_path / 'versions.sqlite')
    monkeypatch.setattr(S, '_shadow_input_matches', lambda *a: True)
    monkeypatch.setattr(au_race_versions.RaceVersions, 'publish', lambda *a, **k: {})

    carried = []
    monkeypatch.setattr(au_race_versions, 'check_carried_race',
                        lambda idx, f, race, entry: carried.append((Path(f), race, entry)))
    S._shadow_publish(log, [folder], payload)
    assert len(carried) == 1 and carried[0][1] == 1
    assert log.data['au_race_versions_shadow']['prior_verified'] == 1

    monkeypatch.setattr(au_race_versions, 'check_carried_race', Mock(side_effect=ValueError('mismatch')))
    log2 = S.RunLog('test', now.date(), tmp_path / 'run2.json', notify=False)
    log2.data['per_race_refreshed'] = {folder.name: [2]}
    log2.data['au_shadow_receipts'] = log.data['au_shadow_receipts']
    S._shadow_publish(log2, [folder], payload)
    assert log2.data['au_race_versions_shadow']['errors'] == 1
    assert any('matching evidence missing (ValueError)' in str(w) for w in log2.data['warnings'])


def test_progressive_shadow_publish_uses_separate_evidence_dir_and_isolates_missing_snapshot(
    snapshot_fixture, tmp_path, monkeypatch
):
    from datetime import datetime, timezone
    import hashlib
    from au_research_evidence import PROJECTION_NAME

    log, _ = snapshot_fixture
    meeting = tmp_path / '2026-12-08 Test Venue Race 1-2'
    meeting.mkdir()
    captured = datetime(2026, 12, 8, 1, 0, tzinfo=timezone.utc)
    start = datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc)
    start_ts = int(start.timestamp())
    snap = meeting / '_prediction_snapshots' / 'v1'
    snap.mkdir(parents=True)

    logic = {'horses': {'1': {'horse_name': 'Alpha Runner', 'python_auto': {'rank': 1, 'ability_score': 82.34}}}}
    csv_text = 'race_number,horse_number,horse_name,rank,grade\n1,1,Alpha Runner,1,A\n'
    md_text = '# Analysis\n'
    logic_bytes = json.dumps(logic).encode('utf-8')
    csv_bytes = csv_text.encode('utf-8')
    md_bytes = md_text.encode('utf-8')
    times_bytes = json.dumps({'decision_at': captured.isoformat(), 'missing': [],
                              'races': {'1': start.isoformat()}}).encode('utf-8')
    source_bytes = b'source'
    source_name = '2026-12-08 Test Venue Race 1 Racecard.md'
    proj_bytes = json.dumps({
        'logic_files': [{
            'name': 'Race_1_Logic.json',
            'sha256': hashlib.sha256(logic_bytes).hexdigest(),
            'horses': {'1': {'form_score': {'derivation': 'auto', 'sources': [
                {'artifact': source_name, 'sha256': hashlib.sha256(source_bytes).hexdigest()}]}}},
        }],
        'market': {'status': 'missing_history', 'artifact': None, 'sha256': None, 'earliest_analysis': {}},
    }).encode('utf-8')
    artifacts = {
        'Race_1_Logic.json': logic_bytes,
        'Race_1_Auto_Scoring.csv': csv_bytes,
        'Race_1_Auto_Analysis.md': md_bytes,
        'Race_Start_Times.sealed.json': times_bytes,
        source_name: source_bytes,
        PROJECTION_NAME: proj_bytes,
    }
    for name, data in artifacts.items():
        (snap / name).write_bytes(data)
    for name in ('Race_1_Logic.json', 'Race_1_Auto_Scoring.csv', 'Race_1_Auto_Analysis.md'):
        (meeting / name).write_bytes(artifacts[name])
    (meeting / S.RACE_START_TIMES_FILE).write_text(
        json.dumps({'races': {'1': start_ts}}), encoding='utf-8')

    recs = [{'race': '1', 'rank': 1, 'selection_id': '1', 'selection': 'Alpha Runner',
             'grade': 'A', 'source': 'Race_1_Auto_Scoring.csv'}]
    manifest_bytes = json.dumps({
        'domain': 'au',
        'event_id': meeting.name,
        'append_only': True,
        'created_at': captured.isoformat(),
        'files': [{'name': name, 'sha256': hashlib.sha256(data).hexdigest()}
                  for name, data in artifacts.items()],
        'recommendations': recs,
    }).encode('utf-8')
    (snap / 'manifest.json').write_bytes(manifest_bytes)
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()

    frozen = tmp_path / 'spool' / 'inputs' / '0001' / meeting.name
    frozen.mkdir(parents=True)
    for name in ('Race_1_Logic.json', 'Race_1_Auto_Scoring.csv',
                 'Race_1_Auto_Analysis.md', S.RACE_START_TIMES_FILE):
        (frozen / name).write_bytes((meeting / name).read_bytes())
    assert not (frozen / '_prediction_snapshots').exists()

    key = S.archive_dashboard_key(meeting.name)
    entry = {
        'meeting': {'region': 'au', 'venue': 'Test Venue', 'date': '2026-12-08', 'analysts': ['auto']},
        'races_by_analyst': {'auto': [{
            'race_number': 1,
            'start_time': start_ts,
            'horses_count': 1,
            'horses': [{'horse_number': 1, 'horse_name': 'Alpha Runner', 'rank': 1, 'ability_score': 82.3}],
        }]},
    }
    payload = {'races': {key: entry}}
    monkeypatch.setattr(S, 'SHADOW_ONLY', True)
    monkeypatch.setattr(au_race_versions, '_now_utc', lambda: captured)

    # 1. Explicit evidence_dir (current receipt shape) advances pointer.
    receipt = {'meeting': meeting.name, 'snapshot': str(snap), 'evidence_dir': str(meeting),
               'races': [{'race': 1, 'prediction_id': 'v1', 'manifest_sha256': manifest_sha}]}
    S._shadow_candidates(log, meeting, receipt, start_folder=frozen)
    log.data['au_shadow_receipts'] = [receipt]
    S._shadow_publish(log, [frozen], payload)
    assert log.data.get('au_race_versions_shadow', {}).get('errors', 0) == 0
    assert au_race_versions.RaceVersions(au_race_versions.INDEX_PATH).get_published(
        meeting.name, 1)['prediction_id'] == 'v1'

    # 2. Legacy receipt without evidence_dir derives it from snapshot path.
    legacy_db = tmp_path / 'versions_legacy.sqlite'
    monkeypatch.setattr(au_race_versions, 'INDEX_PATH', legacy_db)
    legacy_log = S.RunLog('test', captured.date(), tmp_path / 'legacy.json', notify=False)
    legacy_receipt = {'meeting': meeting.name, 'snapshot': str(snap),
                      'races': [{'race': 1, 'prediction_id': 'v1', 'manifest_sha256': manifest_sha}]}
    S._shadow_candidates(legacy_log, meeting, legacy_receipt, start_folder=frozen)
    legacy_log.data['au_shadow_receipts'] = [legacy_receipt]
    S._shadow_publish(legacy_log, [frozen], payload)
    assert legacy_log.data.get('au_race_versions_shadow', {}).get('errors', 0) == 0
    assert au_race_versions.RaceVersions(legacy_db).get_published(
        meeting.name, 1)['prediction_id'] == 'v1'

    # 3. Missing snapshot records shadow error, leaves pointer unset, and does not block deploy.
    missing_db = tmp_path / 'versions_missing.sqlite'
    monkeypatch.setattr(au_race_versions, 'INDEX_PATH', missing_db)
    missing_log = S.RunLog('test', captured.date(), tmp_path / 'missing.json', notify=False)
    missing_receipt = {'meeting': meeting.name, 'snapshot': str(snap), 'evidence_dir': str(meeting),
                       'races': [{'race': 1, 'prediction_id': 'v1', 'manifest_sha256': manifest_sha}]}
    S._shadow_candidates(missing_log, meeting, missing_receipt, start_folder=frozen)
    (snap / 'manifest.json').unlink()
    missing_log.data['au_shadow_receipts'] = [missing_receipt]

    def merge_entry(command, **kwargs):
        merged = json.loads(Path(command[command.index('--base-snapshot') + 1]).read_text())
        merged['meetings'] = [m for m in merged['meetings'] if m['venue'] != 'Test Venue']
        merged['meetings'].append(entry['meeting'])
        merged['races'][key] = entry
        Path(command[command.index('--output-json') + 1]).write_text(json.dumps(merged))
        assert '--json-only' in command and '--output-html' not in command
        return 0, 'ok'

    deploy = Mock(return_value={'ok': True})
    monkeypatch.setattr(S, 'run_cmd', merge_entry)
    monkeypatch.setattr(S, 'deploy_dashboard', deploy)
    assert S.step_dashboard(missing_log, [frozen], [], recover_unpublished=False, isolate_failures=True)
    deploy.assert_called_once()
    assert missing_log.data['cloudflare_deployment']['verified']['ok'] is True
    assert missing_log.data['au_race_versions_shadow']['errors'] == 1
    assert au_race_versions.RaceVersions(missing_db).get_published(meeting.name, 1) is None


def test_morning_new_meeting_keeps_all_races_after_odds_rescore(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    monkeypatch.setattr(S, 'step_refresh_active', lambda *a, **k: [])
    monkeypatch.setattr(S, 'step_race_start_times', lambda *a: None)
    def analyse(log, *args, **kwargs):
        log.data['races_added'].append({'meeting': folder.name, 'races': [1, 2, 3]})
        return [folder]
    monkeypatch.setattr(S, 'step_analyse_next_day', analyse)
    def fill(log, folders, today):
        log.data['per_race_refreshed'] = {folder.name: [3]}
        return True
    monkeypatch.setattr(S, 'refresh_fill_today_odds', fill)
    monkeypatch.setattr(S, 'race_numbers', lambda f: [1, 2, 3])
    monkeypatch.setattr(S, '_race_is_future', lambda *a: True)
    evidence = Mock(return_value=True)
    monkeypatch.setattr(S, 'step_prediction_evidence', evidence)
    monkeypatch.setattr(S, 'step_dashboard', lambda *a, **k: True)
    for name in ('step_exotic_shadow', 'step_mirror_reports', 'push_run_summary', 'push_betting'):
        monkeypatch.setattr(S, name, lambda *a, **k: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=False,
                           skip_deploy=True, max_meetings=0, rounds=1, round_gap=0)
    S.run_morning(log, args, S.date(2026, 10, 24))
    assert log.data['per_race_refreshed'][folder.name] == [1, 2, 3]
    assert evidence.call_args.args[1] == [folder]


def test_morning_existing_meeting_keeps_only_rescored_races(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    def refresh(log, *args, **kwargs):
        log.data['per_race_refreshed'] = {folder.name: [2]}
        return [folder]
    def analyse(log, *args, **kwargs):
        log.meeting(folder.name, 'skipped_already_analysed')
        return [folder]
    def fill(log, *args):
        log.data['per_race_refreshed'][folder.name].append(3)
        return True
    monkeypatch.setattr(S, 'step_refresh_active', refresh)
    monkeypatch.setattr(S, 'step_analyse_next_day', analyse)
    monkeypatch.setattr(S, '_has_meeting_seal', lambda *a, **k: True)   # 已封過全場；未封過嗰種見 test_morning_fill_seal_merge（I272）
    monkeypatch.setattr(S, 'refresh_fill_today_odds', fill)
    monkeypatch.setattr(S, 'race_numbers', lambda f: [1, 2, 3])
    monkeypatch.setattr(S, '_race_is_future', lambda *a: True)
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda *a, **k: True)
    monkeypatch.setattr(S, 'step_dashboard', lambda *a, **k: True)
    for name in ('step_race_start_times', 'step_exotic_shadow', 'step_mirror_reports', 'push_run_summary', 'push_betting'):
        monkeypatch.setattr(S, name, lambda *a, **k: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=False,
                           skip_deploy=True, max_meetings=0, rounds=1, round_gap=0)
    S.run_morning(log, args, S.date(2026, 10, 24))
    assert log.data['per_race_refreshed'][folder.name] == [2, 3]


def test_morning_existing_unpublished_without_refresh_seals_all_races(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    monkeypatch.setattr(S, 'step_refresh_active', lambda *a, **k: [])
    def analyse(log, *args, **kwargs):
        log.meeting(folder.name, 'skipped_already_analysed')
        return [folder]
    monkeypatch.setattr(S, 'step_analyse_next_day', analyse)
    monkeypatch.setattr(S, 'refresh_fill_today_odds', lambda *a: True)
    monkeypatch.setattr(S, 'race_numbers', lambda f: [1, 2, 3])
    monkeypatch.setattr(S, '_race_is_future', lambda *a: True)
    evidence = Mock(return_value=True)
    monkeypatch.setattr(S, 'step_prediction_evidence', evidence)
    monkeypatch.setattr(S, 'step_dashboard', lambda *a, **k: True)
    for name in ('step_race_start_times', 'step_exotic_shadow', 'step_mirror_reports', 'push_run_summary', 'push_betting'):
        monkeypatch.setattr(S, name, lambda *a, **k: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=False,
                           skip_deploy=True, max_meetings=0, rounds=1, round_gap=0)
    S.run_morning(log, args, S.date(2026, 10, 24))
    assert log.data['per_race_refreshed'][folder.name] == [1, 2, 3]
    assert evidence.call_args.args[1] == [folder]


def test_refresh_calls_early_publish_after_earliest_venue(tmp_path, monkeypatch):
    first, earliest, later = folders(tmp_path, 'Alpha', 'Beta', 'Gamma')
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    for folder, hour in [(first, 14), (earliest, 12), (later, 15)]:
        (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': f'2099-10-24T{hour}:00:00+11:00'}}))
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [dict(date='2026-10-24', venue=f.name, key=f.name) for f in (first, earliest, later)])
    monkeypatch.setattr(S, 'find_meeting_dir', lambda day, venue: tmp_path / venue)
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {})
    def refresh(log, folder, api):
        log.data.setdefault('per_race_refreshed', {})[folder.name] = [1]
        log.meeting(folder.name, 'rescored')
        return True
    monkeypatch.setattr(S, 'refresh_one_meeting', refresh)
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda *a, **k: True)
    seen = []
    S.step_refresh_active(log, S.date(2026, 10, 24), early_publish=lambda fs: seen.append(list(fs)))
    assert seen == [[first, earliest]]


def test_early_publication_isolates_validation_and_deployment(tmp_path, monkeypatch):
    import contextlib
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [1]}
    log.data['races_updated'] = [{'meeting': folder.name}]
    log._refresh_seals[(folder, 1)] = {'snapshot': 'sealed'}
    monkeypatch.setattr(S, '_check_refresh_cutoffs', lambda log: True)
    monkeypatch.setattr(S, 'publication_lock', contextlib.nullcontext)
    def publish(early, meetings, archived, **kwargs):
        assert early is not log and early._early_publication is True
        assert kwargs == {'recover_unpublished': False, 'isolate_failures': True}
        early.data['dashboard_validation'] = {'odds_not_open': [folder.name]}
        early.data['cloudflare_deployment'] = {'ok': True}
        return True
    monkeypatch.setattr(S, 'step_dashboard', publish)
    S._early_morning_publish(log, [folder], S.date(2026, 10, 24))
    assert log.data['dashboard_validation'] is None
    assert log.data['cloudflare_deployment'] is None
    assert json.loads((tmp_path / 'early-publication-run.json').read_text())['cloudflare_deployment']['ok']


def test_early_publication_skips_if_lock_busy(tmp_path, monkeypatch):
    import contextlib
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [1]}
    log._refresh_seals[(folder, 1)] = {'snapshot': 'sealed'}
    monkeypatch.setattr(S, '_check_refresh_cutoffs', lambda log: True)
    @contextlib.contextmanager
    def busy():
        raise TimeoutError('busy')
        yield
    monkeypatch.setattr(S, 'publication_lock', busy)
    publish = Mock()
    monkeypatch.setattr(S, 'step_dashboard', publish)
    S._early_morning_publish(log, [folder], S.date(2026, 10, 24))
    publish.assert_not_called()
    assert json.loads((tmp_path / 'early-publication-run.json').read_text())['errors']
    assert not log.data['errors']


def test_early_dashboard_does_not_freeze_refund_pick(snapshot_fixture, tmp_path, monkeypatch):
    log, _ = snapshot_fixture
    log._early_publication = True
    refund = Mock()
    monkeypatch.setattr(S, 'step_refund_pick', refund)
    assert S.step_dashboard(log, folders(tmp_path, 'Alpha'), [], recover_unpublished=False, isolate_failures=True)
    refund.assert_not_called()

@pytest.mark.parametrize('status', ['refresh_deferred', 'refresh_skipped'])
def test_early_does_not_treat_incomplete_refresh_as_done(tmp_path, monkeypatch, status):
    folder = folders(tmp_path, 'Alpha')[0]
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': '2099-10-24T12:00:00+11:00'}}))
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [dict(date='2026-10-24', venue=folder.name, key=folder.name)])
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *a: folder)
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {})
    def refresh(log, f, api):
        log.data.setdefault('per_race_refreshed', {})[f.name] = [2]
        log.meeting(f.name, status)
        return True
    monkeypatch.setattr(S, 'refresh_one_meeting', refresh)
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda *a, **k: True)
    publish = Mock()
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    S.step_refresh_active(log, S.date(2026, 10, 24), early_publish=publish)
    publish.assert_not_called()


def test_early_waits_for_earliest_unpublished_meeting(tmp_path, monkeypatch):
    early, later = folders(tmp_path, 'Early', 'Later')
    for folder, hour in [(early, 12), (later, 13)]:
        (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': f'2099-10-24T{hour}:00:00+11:00'}}))
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [dict(date='2026-10-24', venue=later.name, key=later.name)])
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *a: later)
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {})
    def refresh(log, folder, api):
        log.data.setdefault('per_race_refreshed', {})[folder.name] = [1]
        log.meeting(folder.name, 'rescored')
        return True
    monkeypatch.setattr(S, 'refresh_one_meeting', refresh)
    publish = Mock()
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    S.step_refresh_active(log, S.date(2026, 10, 24), early_publish=publish)
    publish.assert_not_called()


@pytest.mark.parametrize('table', [[], {'races': None}])
def test_early_malformed_timetable_does_not_abort_refresh(tmp_path, monkeypatch, table):
    folder = folders(tmp_path, 'Alpha')[0]
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps(table))
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [dict(date='2026-10-24', venue=folder.name, key=folder.name)])
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *a: folder)
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {})
    monkeypatch.setattr(S, 'refresh_one_meeting', lambda *a: False)
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    assert S.step_refresh_active(log, S.date(2026, 10, 24), early_publish=Mock()) == []


def test_early_log_finishes_outside_run_namespace(tmp_path, monkeypatch):
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run-morning-test.json', notify=False)
    S._early_morning_publish(log, [tmp_path / 'missing'], S.date(2026, 10, 24))
    record = Path(log.data['steps'][-1]['record'])
    data = json.loads(record.read_text())
    assert not record.name.startswith('run-')
    assert data['status'] == 'failed' and data['completed_at'] and data['duration_seconds'] is not None

@pytest.mark.parametrize('early_ok,final_ok', [(False, True), (True, False)])
def test_morning_two_publications_keep_delivery_independent(tmp_path, monkeypatch, early_ok, final_ok):
    import contextlib
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run-morning-test.json', notify=False)
    def refresh(runlog, today, **kwargs):
        runlog.data['per_race_refreshed'] = {folder.name: [1]}
        runlog._refresh_seals[(folder, 1)] = {'snapshot': 'sealed'}
        kwargs['early_publish']([folder])
        return [folder]
    monkeypatch.setattr(S, 'step_refresh_active', refresh)
    monkeypatch.setattr(S, 'step_analyse_next_day', lambda *a, **k: [])
    monkeypatch.setattr(S, 'refresh_fill_today_odds', lambda *a: True)
    monkeypatch.setattr(S, '_race_is_future', lambda *a: True)
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda *a, **k: True)
    monkeypatch.setattr(S, '_check_refresh_cutoffs', lambda *a: True)
    monkeypatch.setattr(S, 'publication_lock', contextlib.nullcontext)
    calls = []
    def dashboard(runlog, *a, **k):
        is_early = getattr(runlog, '_early_publication', False)
        calls.append(is_early)
        if is_early:
            runlog.data['cloudflare_deployment'] = {'ok': early_ok}
            runlog.data['dashboard_validation'] = {'odds_not_open': [folder.name]}
            return early_ok
        assert runlog.data['dashboard_validation'] is None
        return final_ok
    monkeypatch.setattr(S, 'step_dashboard', dashboard)
    delivery = Mock(side_effect=lambda runlog, fs, **kw: (kw['dashboard_ok'], kw['dashboard_ok']))
    monkeypatch.setattr(S, '_card_delivery', delivery)
    betting = Mock()
    monkeypatch.setattr(S, 'push_betting', betting)
    for name in ('step_au_tabicl_paper_health', 'step_race_start_times', 'step_exotic_shadow', 'step_mirror_reports', 'push_run_summary'):
        monkeypatch.setattr(S, name, lambda *a, **k: None)
    args = SimpleNamespace(skip_review=True, skip_refresh=False, skip_analysis=False,
                           skip_deploy=False, max_meetings=0, rounds=1, round_gap=0)
    S.run_morning(log, args, S.date(2026, 10, 24))
    assert calls == [True, False]
    assert betting.call_count == int(final_ok)


def test_early_all_rejected_never_deploys(snapshot_fixture, tmp_path, monkeypatch):
    log, _ = snapshot_fixture
    log._early_publication = True
    candidate = folders(tmp_path, 'Dead')[0]
    log.data['races_updated'].append({'meeting': candidate.name, 'races': [1]})
    deploy = Mock(return_value={'ok': True})
    monkeypatch.setattr(S, 'deploy_dashboard', deploy)
    assert not S.step_dashboard(log, [candidate], [], recover_unpublished=False, isolate_failures=True)
    deploy.assert_not_called()


def test_early_partial_publication_records_partial(tmp_path, monkeypatch):
    import contextlib
    folder = folders(tmp_path, 'Alpha')[0]
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [1]}
    log._refresh_seals[(folder, 1)] = {'snapshot': 'sealed'}
    monkeypatch.setattr(S, '_check_refresh_cutoffs', lambda log: True)
    monkeypatch.setattr(S, 'publication_lock', contextlib.nullcontext)
    def publish(early, *args, **kwargs):
        early.data['publication_rejected'] = {'other meeting': 'contract'}
        return True
    monkeypatch.setattr(S, 'step_dashboard', publish)
    S._early_morning_publish(log, [folder], S.date(2026, 10, 24))
    assert json.loads((tmp_path / 'early-publication-run.json').read_text())['status'] == 'partial'


def test_early_record_keeps_formal_seals_without_shadow(tmp_path, monkeypatch):
    folder = tmp_path / 'meeting'
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    log.data['per_race_refreshed'] = {folder.name: [1]}
    receipt = {'meeting': folder.name, 'race': 1, 'snapshot': '/sealed', 'manifest_sha256': 'abc', 'prediction_id': 'p1'}
    log._refresh_seals[(folder, 1)] = receipt
    monkeypatch.setattr(S, '_check_refresh_cutoffs', lambda *_: True)
    monkeypatch.setattr(S, 'publication_lock', lambda: S.contextlib.nullcontext())
    monkeypatch.setattr(S, 'step_dashboard', lambda *a, **kw: True)
    S._early_morning_publish(log, [folder], S.date(2026, 10, 24))
    data = json.loads((tmp_path / 'early-publication-run.json').read_text())
    assert data['status'] == 'success'
    assert data['refresh_seals'] == [receipt]


def test_early_rejects_incomplete_rescored_meeting(tmp_path, monkeypatch):
    folder = folders(tmp_path, 'Alpha')[0]
    (folder / S.RACE_START_TIMES_FILE).write_text(json.dumps({'races': {'1': '2099-10-24T12:00:00+11:00'}}))
    monkeypatch.setattr(S, 'AU_RACING', tmp_path)
    monkeypatch.setattr(S, 'dashboard_au_meetings', lambda *a: [dict(date='2026-10-24', venue=folder.name, key=folder.name)])
    monkeypatch.setattr(S, 'find_meeting_dir', lambda *a: folder)
    monkeypatch.setattr(S, 'api_next_events', lambda *a: [])
    monkeypatch.setattr(S, 'events_by_day', lambda *a: {})
    def refresh(log, f, api):
        log._refresh_status = {f: "incomplete"}
        log.meeting(f.name, 'rescored')
        return True
    monkeypatch.setattr(S, 'refresh_one_meeting', refresh)
    monkeypatch.setattr(S, 'step_prediction_evidence', lambda *a, **k: True)
    publish = Mock()
    log = S.RunLog('morning', S.date(2026, 10, 24), tmp_path / 'run.json', notify=False)
    S.step_refresh_active(log, S.date(2026, 10, 24), early_publish=publish)
    publish.assert_not_called()
