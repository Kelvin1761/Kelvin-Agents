"""No unverified racing card, mirror or tips after a failed or skipped deploy."""
from datetime import date
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as schedule


def receipt():
    return dict(started_at='2026-12-20T10:00:09+11:00',
                cloudflare_deployment=dict(ok=True, shadow_payload_sha256='1'*64, completed_at='2026-12-20T11:30:43+11:00',
                    verified=dict(ok=True, live_payload_sha256='1'*64, generated_at='2026-12-20T11:24:48', stale=False,
                                  missing=[], still_present=[])))


@pytest.mark.parametrize('timestamp, ok', [
    ('2026-12-20T11:24:48', True), ('2026-12-20T00:24:48Z', True),
    ('2026-12-20T10:00:09+11:00', True), ('2026-12-20T11:30:43+11:00', True),
    ('2026-12-20T10:00:08', False), ('2026-12-20T11:30:44', False),
    ('2026-12-20T11:24', False), ('not a timestamp', False), (None, False), (123, False),
])
def test_messaging_requires_the_public_copy_to_fall_inside_the_run(timestamp, ok):
    data = receipt()
    data['cloudflare_deployment']['verified']['generated_at'] = timestamp
    assert schedule._can_share_refreshed_card(SimpleNamespace(data=data), dashboard_ok=True,
        evidence_ok=True, skip_deploy=False) is ok


@pytest.mark.parametrize('day', ['2026-04-05', '2026-10-04'])
def test_impossible_or_ambiguous_sydney_wall_clock_cannot_authorize_tips(day):
    data = receipt()
    data['started_at'] = day+'T00:00:00+11:00'
    dep = data['cloudflare_deployment']
    dep['completed_at'] = day+'T06:00:00+10:00'
    dep['verified']['generated_at'] = day+'T02:30:00'
    assert not schedule._can_share_refreshed_card(SimpleNamespace(data=data), dashboard_ok=True,
        evidence_ok=True, skip_deploy=False)


@pytest.mark.parametrize('variation', [
    'ok', 'no_publish', 'failed', 'unverified', 'rejected', 'missing', 'skipped',
    'no_clock', 'failed_evidence', 'no_receipt', 'no_confirmation', 'outdated',
    'concurrent_build', 'no_live_hash', 'no_build_hash', 'bad_hash', 'unknown_skip', 'skip_bad_evidence',
])
@pytest.mark.parametrize('mode', ['morning','evening'])
def test_real_batch_never_broadcasts_an_unverified_list(tmp_path, monkeypatch, variation, mode):
    monkeypatch.setenv('WC_AU_SCHED_LOG_DIR', str(tmp_path/'logs'))
    monkeypatch.setenv('WC_AU_PROGRESSIVE_PUBLISH', '0')
    day = date(2026,12,20)
    log = schedule.RunLog(mode, day, tmp_path/'run.json', notify=False)
    log.data.update(receipt())
    folder = tmp_path/'2026-12-20 Test Race 1-2'
    folder.mkdir()
    log.data['races_added'] = [{'meeting': folder.name}]
    dep = log.data['cloudflare_deployment']
    verified = dep['verified']
    if variation=='failed': dep['ok']=False
    if variation=='unverified': verified['ok']=False
    if variation=='rejected': log.data['publication_rejected']={folder.name:'failed'}
    if variation=='missing': verified['missing']=[folder.name]
    if variation=='skipped': dep['skipped']='no-change'
    if variation=='concurrent_build': verified.update(generated_at='2026-12-20T10:15:00',live_payload_sha256='2'*64)
    if variation=='no_live_hash': verified.pop("live_payload_sha256")
    if variation=='no_build_hash': dep.pop("shadow_payload_sha256")
    if variation=='bad_hash': dep['shadow_payload_sha256']=verified['live_payload_sha256']='wrong'
    if variation=='unknown_skip': dep['skipped']='error'
    if variation=='skip_bad_evidence': dep['skipped']='no-change'
    if variation=='no_clock': verified.pop('generated_at')
    if variation=='no_receipt': log.data.pop('cloudflare_deployment')
    if variation=='no_confirmation': dep.pop('verified')
    if variation=='outdated': verified['stale']=True
    args = SimpleNamespace(skip_review=True,skip_refresh=False,skip_analysis=mode=='morning',
                           skip_results_ingest=True,skip_speed_shadow=True,skip_deploy=variation=='no_publish',
                           max_meetings=0,rounds=1,round_gap=0)
    for name in ('step_exotic_settlement','step_exotic_shadow','step_trainer_residual_table',
                 'step_trainer_residual_shadow','step_race_start_times','push_run_summary',
                 'step_mirror_reports','push_betting','finish_run'):
        monkeypatch.setattr(schedule, name, Mock())
    for name in ('step_refresh_active','step_analyse_next_day'):
        monkeypatch.setattr(schedule,name,Mock(return_value=[folder]))
    monkeypatch.setattr(schedule,'step_prediction_evidence',Mock(return_value=variation not in ('failed_evidence', 'skip_bad_evidence')))
    monkeypatch.setattr(schedule,'step_dashboard',Mock(return_value=variation!='failed'))
    monkeypatch.setattr(schedule,'_check_refresh_cutoffs',Mock(return_value=True))
    getattr(schedule,'run_'+mode)(log,args,day)
    for call in (schedule.push_betting, schedule.step_mirror_reports, schedule.push_run_summary):
        assert call.call_count==int(variation=='ok')
    assert schedule.finish_run.call_count==1
    delivered = variation in ('ok', 'no_publish', 'skipped')
    assert schedule.finish_run.call_args.args[1] is delivered
    assert any(row.get('step')=='card-content' for row in log.data['errors']) is (not delivered)


@pytest.mark.parametrize('converged', [True, False])
def test_alias_retries_old_payload_even_with_good_clock_and_identical_keys(tmp_path, monkeypatch, converged):
    log = schedule.RunLog('morning', date(2026,12,20), tmp_path/'run.json', notify=False)
    log.data.update(receipt())
    dep = log.data['cloudflare_deployment']
    base = {'meta':{'generated_at':'2026-12-20T11:15:09+11:00'},
            'meetings':[{'date':'2026-12-20','venue':'Test'}]}
    deployed = dict(base, card=2)
    (tmp_path/'build.json').write_text(json.dumps(deployed, indent=2))
    dep['shadow_payload_sha256'] = schedule.dashboard_digest(tmp_path/'build.json')
    calls = []

    def fetch(log, dest):
        calls.append(dest)
        value = deployed if converged and len(calls) == 2 else dict(base, card=1)
        dest.write_text(json.dumps(value, sort_keys=True))
        return dest

    monkeypatch.setattr(schedule, 'WORK_DIR', tmp_path)
    monkeypatch.setattr(schedule, 'download_live_snapshot', fetch)
    monkeypatch.setattr(schedule.time, 'sleep', lambda delay: None)
    dep['verified'] = schedule.verify_live(log, ['2026-12-20|Test'], [], tries=2,
                                           min_generated_at=log.data['started_at'])
    assert len(calls) == 2 and dep['verified']['ok'] is converged
    assert log.data['steps'][-1]['status'] == ('ok' if converged else 'failed')
    assert dep['verified'].get('payload_mismatch', False) is (not converged)
    # The downloaded response, not a later writer to the shared path, determines eligibility.
    (tmp_path/'verify-live.json').write_text(json.dumps(dict(base, card=1 if converged else 2)))
    result = schedule._card_delivery(log, ['Test'], dashboard_ok=True, evidence_ok=True, skip_deploy=False)
    assert result == (converged, converged)


@pytest.mark.parametrize('failure', [
    'no_hash', 'invalid_hash', 'different', 'different_then_offline',
    'missing_end', 'generated_before', 'generated_after', 'no_time', 'bad_clock', 'offline',
])
def test_no_green_receipt_on_last_failed_poll(tmp_path, monkeypatch, failure):
    log = schedule.RunLog('morning', date(2026,12,20), tmp_path/'run.json', notify=False)
    log.data.update(receipt())
    dep = log.data['cloudflare_deployment']
    board = {'meetings': [{'date':'2026-12-20','venue':'Test'}],
             'meta': {'generated_at': {'no_time': None, 'generated_before':'2026-12-20T10:00:08',
                        'bad_clock':'invalid','generated_after':'2026-12-20T11:30:44'}.get(
                            failure, '2026-12-20T10:22:00')}}
    # The uploaded board carried a clock even when a public copy lacks it.
    if failure != 'no_time':
        dep['shadow_payload_sha256'] = schedule.payload_digest(board)
    if failure == 'no_hash':
        dep.pop('shadow_payload_sha256')
    if failure == 'invalid_hash':
        dep['shadow_payload_sha256'] = 1
    if failure == 'missing_end':
        dep.pop('completed_at')
    if failure.startswith('different'):
        board['revision'] = 2
    tries = 2 if failure == 'different_then_offline' else 1
    calls, sleeps = [], []

    def fetch(log, dest):
        calls.append(dest)
        if failure.endswith('offline') and len(calls) == tries:
            return None
        dest.write_text(json.dumps(board))
        return dest

    monkeypatch.setattr(schedule, 'WORK_DIR', tmp_path)
    monkeypatch.setattr(schedule, 'download_live_snapshot', fetch)
    monkeypatch.setattr(schedule.time, 'sleep', sleeps.append)
    result = schedule.verify_live(log, ['2026-12-20|Test'], [], tries=tries)
    assert not result['ok'] and result['attempt'] == tries
    assert log.data['steps'][-1]['status'] == 'failed'
    assert len(calls) == tries and len(sleeps) == tries-1
    if failure == 'different':
        assert result['payload_mismatch'] is True
    if failure == 'different_then_offline':
        assert 'live_payload_sha256' not in result
