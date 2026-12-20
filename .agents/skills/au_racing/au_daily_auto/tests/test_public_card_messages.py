"""No unverified racing card, mirror or tips after a failed or skipped deploy."""
from datetime import date
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as schedule


def receipt():
    return dict(started_at='2026-12-20T10:00:09+11:00',
                cloudflare_deployment=dict(ok=True, completed_at='2026-12-20T11:30:43+11:00',
                    verified=dict(ok=True, generated_at='2026-12-20T11:24:48', stale=False,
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
    monkeypatch.setattr(schedule,'step_prediction_evidence',Mock(return_value=variation!='failed_evidence'))
    monkeypatch.setattr(schedule,'step_dashboard',Mock(return_value=variation!='failed'))
    monkeypatch.setattr(schedule,'_check_refresh_cutoffs',Mock(return_value=True))
    getattr(schedule,'run_'+mode)(log,args,day)
    for call in (schedule.push_betting, schedule.step_mirror_reports, schedule.push_run_summary):
        assert call.call_count==int(variation=='ok')
    assert schedule.finish_run.call_count==1
