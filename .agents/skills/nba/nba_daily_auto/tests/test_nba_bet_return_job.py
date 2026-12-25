import json
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_bet_return_job as job


@pytest.fixture
def setup_job(tmp_path, monkeypatch):
    snapshot = tmp_path / 'snapshot'
    snapshot.mkdir()
    (snapshot / 'Sportsbet_Odds_A_B.json').write_text('{}')
    calls, frozen = [], []
    monkeypatch.setattr(job.bonus, 'records', lambda: frozen)
    monkeypatch.setattr(job.schedule, 'live_dir', lambda day: tmp_path)
    monkeypatch.setattr(job.schedule, 'latest_snapshot', lambda *a, **kw: snapshot)
    monkeypatch.setattr(job.schedule, 'load_espn_events', lambda day: ({'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)}, True))
    monkeypatch.setattr(job.ladbrokes, 'capture', lambda *a, **kw: {'errors': {}, 'unmatched': []})
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [], 'game_reasons': {}})
    def freeze(day, result):
        frozen.append({'target_date': day, 'rule': job.bonus.RULE, **result})
        return frozen[-1]
    monkeypatch.setattr(job.bonus, 'freeze', freeze)
    monkeypatch.setattr(job.bonus, 'card', lambda day, picks: 'card' if picks else '今日冇合資格組合')
    monkeypatch.setattr(job.schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(job.schedule, 'send_message', lambda *a, **kw: calls.append(('notify', a, kw)) or {'ok': True, 'status': 'sent'})
    monkeypatch.setattr(job.schedule, '_deploy', lambda *a: calls.append(('deploy', a)) or 'ok')
    return calls, frozen


def test_empty_freezes_and_retry_is_noop(setup_job):
    calls, frozen = setup_job
    assert job.run_day('2026-12-08') == 'complete'
    assert frozen[0]['picks'] == []
    assert calls[0][1][0] == '今日冇合資格組合'
    assert calls[0][2]['audience'] == 'content'
    assert job.run_day('2026-12-08') == 'complete'
    assert len(calls) == 1
    job.deploy_frozen('2026-12-08')
    job.deploy_frozen('2026-12-08')
    assert [c[0] for c in calls] == ['notify', 'deploy']


def test_pick_publishes_then_deploys(setup_job, monkeypatch):
    calls, _ = setup_job
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [{'leg_count': 3}], 'game_reasons': {}})
    job.run_day('2026-12-08')
    job.deploy_frozen('2026-12-08')
    assert [c[0] for c in calls] == ['notify', 'deploy']
    assert calls[0][1][0] == 'card'


@pytest.mark.parametrize('failure', ['capture', 'quote', 'timeout'])
def test_failure_does_not_freeze_or_publish_and_can_retry(setup_job, monkeypatch, failure):
    calls, frozen = setup_job
    if failure == 'capture':
        monkeypatch.setattr(job.ladbrokes, 'capture', lambda *a, **kw: {'errors': {'A_B': 'bad parse'}})
    elif failure == 'quote':
        monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [], 'game_reasons': {'4': {'A_B': 'quote_unavailable'}}})
    else:
        monkeypatch.setattr(job.ladbrokes, 'capture', lambda *a, **kw: signal.raise_signal(signal.SIGALRM))
    with pytest.raises((RuntimeError, job.CaptureTimeout)):
        job.run_day('2026-12-08')
    assert not frozen and not calls
    monkeypatch.setattr(job.ladbrokes, 'capture', lambda *a, **kw: {'errors': {}, 'unmatched': []})
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [{'leg_count': 3}], 'game_reasons': {}})
    job.run_day('2026-12-08')
    assert calls[0][1][0] == 'card'


def test_settlement_catches_up_archived_and_skips_pending(monkeypatch):
    monkeypatch.setattr(job.bonus, 'records', lambda: [{'rule': job.bonus.RULE, 'target_date': f'2026-12-0{d}', 'picks': [1]} for d in (4, 5, 6, 7, 8)])
    seen, sent = [], []
    def message(day):
        seen.append(day)
        return None if day.endswith('7') else 'settled'
    monkeypatch.setattr(job.bonus, 'postgame_text', message)
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: sent.append((a, kw)) or {'ok': True})
    job.settle_recent('2026-12-08')
    assert seen == ['2026-12-08', '2026-12-07', '2026-12-06', '2026-12-05', '2026-12-04']
    assert [s[0][0] for s in sent] == ['bet-return:2026-12-08:settled', 'bet-return:2026-12-06:settled', 'bet-return:2026-12-05:settled', 'bet-return:2026-12-04:settled']


def test_main_timeout_reports_primary_and_uses_own_lock(tmp_path, monkeypatch):
    from datetime import datetime
    import fcntl
    calls = []
    monkeypatch.setattr(job.schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(job.schedule, 'now_sydney', lambda: datetime(2026, 12, 7, 21))
    monkeypatch.setattr(job.schedule, 'RunLog', lambda *a: type('Log', (), {'finish': lambda self, *a, **kw: None})())
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    monkeypatch.setattr(job, 'run_day', lambda day: (_ for _ in ()).throw(job.CaptureTimeout()))
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: calls.append((a, kw)))
    monkeypatch.setattr(sys, 'argv', ['job'])
    with (tmp_path / 'nba_daily_schedule.lock').open('a') as main_lock:
        fcntl.flock(main_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert job.main() == 1
    assert (tmp_path / 'nba_bet_return.lock').exists()
    assert len(calls) == 1 and calls[0][1]['audience'] == 'primary'


def test_notification_failure_still_deploys_and_surfaces_error(setup_job, monkeypatch):
    calls, frozen = setup_job
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [{'leg_count': 3}], 'game_reasons': {}})
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: {'ok': False})
    with pytest.raises(RuntimeError, match='notification failed'):
        job.run_day('2026-12-08')
    assert frozen
    job.deploy_frozen('2026-12-08')
    assert calls[0][0] == 'deploy'


def test_notification_retries_once_without_redeploy(setup_job, monkeypatch):
    calls, frozen = setup_job
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [{'leg_count': 3}], 'game_reasons': {}})
    attempts = []
    def send(*args, **kwargs):
        attempts.append(args)
        return {'ok': len(attempts) > 1, 'status': 'sent' if len(attempts) > 1 else 'failed'}
    monkeypatch.setattr(job.schedule, 'send_message', send)
    with pytest.raises(RuntimeError, match='notification failed'):
        job.run_day('2026-12-08')
    job.deploy_frozen('2026-12-08')
    job.run_day('2026-12-08')
    job.run_day('2026-12-08')
    assert len(attempts) == 2 and len(frozen) == 1
    assert [c[0] for c in calls] == ['deploy']


def test_deployment_retries_once_without_resending(setup_job, monkeypatch):
    calls, frozen = setup_job
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [{'leg_count': 3}], 'game_reasons': {}})
    attempts = []
    def deploy(*args):
        attempts.append(args)
        if len(attempts) == 1:
            raise RuntimeError('failed')
        return 'ok'
    monkeypatch.setattr(job.schedule, '_deploy', deploy)
    job.run_day('2026-12-08')
    with pytest.raises(RuntimeError, match='deployment failed'):
        job.deploy_frozen('2026-12-08')
    job.deploy_frozen('2026-12-08')
    job.deploy_frozen('2026-12-08')
    assert len(attempts) == 2 and len(frozen) == 1
    assert [c[0] for c in calls] == ['notify']


def test_settlement_notification_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(job.schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(job.bonus, 'records', lambda: [{'rule': job.bonus.RULE, 'target_date': '2026-12-08', 'picks': [1]}])
    monkeypatch.setattr(job.bonus, 'postgame_text', lambda day: 'settled')
    attempts = []
    def send(*args, **kwargs):
        attempts.append(args)
        return {'ok': len(attempts) > 1, 'status': 'sent' if len(attempts) > 1 else 'failed'}
    monkeypatch.setattr(job.schedule, 'send_message', send)
    with pytest.raises(RuntimeError, match='settlement notification failed'):
        job.settle_recent('2026-12-08')
    job.settle_recent('2026-12-08')
    job.settle_recent('2026-12-08')
    assert len(attempts) == 2


def test_partial_snapshot_never_freezes(setup_job, monkeypatch):
    calls, frozen = setup_job
    monkeypatch.setattr(job.schedule, 'snapshot_is_partial', lambda snapshot: True)
    with pytest.raises(RuntimeError, match='complete production snapshot'):
        job.run_day('2026-12-08')
    assert not calls and not frozen


def test_other_game_failure_does_not_block_valid_pick(setup_job, monkeypatch, tmp_path):
    calls, frozen = setup_job
    (tmp_path / 'snapshot' / 'Sportsbet_Odds_C_D.json').write_text('{}')
    monkeypatch.setattr(job.ladbrokes, 'capture', lambda *a, **k: {'errors': {'C_D': 'bad'}, 'unmatched': []})
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **k: {'picks': [{'leg_count': 3}], 'game_reasons': {'3': {'C_D': 'quote_unavailable'}}})
    job.run_day('2026-12-08')
    assert frozen[0]['picks'] and calls[0][0] == 'notify'


def test_deploy_failure_records_failure_and_retries(setup_job, monkeypatch, tmp_path):
    job.run_day('2026-12-08')
    monkeypatch.setattr(job.schedule, '_deploy', lambda *a: 'failed')
    with pytest.raises(RuntimeError, match='deployment failed'):
        job.deploy_frozen('2026-12-08')
    assert job.schedule._read_json(tmp_path / 'bet_return_deployments.json', {})['2026-12-08']['status'] == 'failed'
    monkeypatch.setattr(job.schedule, '_deploy', lambda *a: 'ok')
    job.deploy_frozen('2026-12-08')
    assert job.schedule._read_json(tmp_path / 'bet_return_deployments.json', {})['2026-12-08'] == 'deployed'


def test_deployment_runs_after_h2_lock_released(setup_job, monkeypatch):
    import fcntl
    calls, _ = setup_job
    monkeypatch.setattr(job.schedule, 'now_sydney', lambda: datetime(2026, 12, 8, 21))
    monkeypatch.setattr(job.schedule, 'RunLog', lambda *a: type('Log', (), {'finish': lambda self, *a, **kw: None})())
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    def deploy(*args):
        with (job.schedule.STATE_DIR / 'nba_bet_return.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        calls.append(('deploy', args))
        return 'ok'
    monkeypatch.setattr(job.schedule, '_deploy', deploy)
    monkeypatch.setattr(sys, 'argv', ['job', '--date', '2026-12-08'])
    assert job.main() == 0
    assert [c[0] for c in calls] == ['notify', 'deploy']


def test_settlement_seven_calendar_days_ignores_empty_cards(monkeypatch):
    rows = [{'rule': job.bonus.RULE, 'target_date': f'2026-12-0{d}', 'picks': [] if d >= 6 else [1]} for d in range(1, 9)]
    monkeypatch.setattr(job.bonus, 'records', lambda: rows)
    seen = []
    monkeypatch.setattr(job.bonus, 'postgame_text', lambda day: seen.append(day) or 'settled')
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: {'ok': True})
    job.settle_recent('2026-12-08')
    assert seen == ['2026-12-05', '2026-12-04', '2026-12-03', '2026-12-02']


def test_standard_launchd_template_runs_after_production_retry():
    import plistlib
    root = Path(__file__).resolve().parents[1]
    templates = root / 'launchd'
    h2 = plistlib.loads((templates / 'com.antigravity.nba-wong-choi.bet-return.plist.template').read_bytes())
    prod = plistlib.loads((templates / 'com.antigravity.nba-wong-choi.production.plist.template').read_bytes())
    times = lambda item: [60 * t['Hour'] + t['Minute'] for t in item['StartCalendarInterval']]
    assert times(h2) == [21 * 60 + 50, 22 * 60 + 20, 22 * 60 + 50, 23 * 60 + 20, 23 * 60 + 50]
    assert min(times(h2)) >= max(times(prod)) + 5
    assert h2['ProgramArguments'] == ['__BET_RETURN_RUNNER__']
    assert '__BET_RETURN_RUNNER__' in (root / 'install_macos_launchd.sh').read_text()
    assert not (root / 'install_bet_return.sh').exists()


def test_deploy_has_no_alarm_timeout():
    """Sol r5：父層 SIGALRM 逾時會放鎖而 deploy.sh 子程序繼續上傳。"""
    import inspect
    assert 'alarm' not in inspect.getsource(job.deploy_frozen)


def test_plist_has_late_retry_slots():
    import plistlib
    from pathlib import Path
    p = Path(job.__file__).parent / 'launchd' / 'com.antigravity.nba-wong-choi.bet-return.plist.template'
    slots = [(d['Hour'], d['Minute']) for d in plistlib.loads(p.read_bytes())['StartCalendarInterval']]
    assert slots[0] == (21, 50) and (23, 50) in slots


@pytest.mark.parametrize('marker_exists, expected', [(False, ['notify']), (True, ['notify', 'deploy'])])
def test_chain_defers_deploy_to_pregame_unless_marker(setup_job, monkeypatch, tmp_path, marker_exists, expected):
    """21:00 鏈：主 pregame deploy 未開始（冇 marker）就唔自己 deploy，等主 deploy 一次過包晒。"""
    calls, _ = setup_job
    marker = tmp_path / '.pregame_deploy_started-x'
    if marker_exists:
        marker.write_text('t')
    monkeypatch.setattr(job.schedule, 'now_sydney', lambda: datetime(2026, 12, 8, 21))
    monkeypatch.setattr(job.schedule, 'RunLog', lambda *a: type('Log', (), {'finish': lambda self, *a, **kw: None,
                                                                            'step': lambda self, *a, **kw: None})())
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    monkeypatch.setattr(sys, 'argv', ['job', '--date', '2026-12-08', '--deploy-if-marker', str(marker)])
    assert job.main() == 0
    assert [c[0] for c in calls] == expected


def test_chain_marker_deploys_ladbrokes_even_if_bet_return_failed(setup_job, monkeypatch, tmp_path):
    calls, _ = setup_job
    marker = tmp_path / '.pregame_deploy_started-x'
    marker.write_text('t')
    monkeypatch.setattr(job.schedule, 'now_sydney', lambda: datetime(2026, 12, 8, 21))
    monkeypatch.setattr(job.schedule, 'RunLog', lambda *a: type('Log', (), {'finish': lambda self, *a, **kw: None,
                                                                            'step': lambda self, *a, **kw: None})())
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    monkeypatch.setattr(job, 'run_day', lambda day: (_ for _ in ()).throw(RuntimeError('boom')))
    monkeypatch.setattr(sys, 'argv', ['job', '--date', '2026-12-08', '--deploy-if-marker', str(marker)])
    assert job.main() == 1
    assert 'deploy' in [c[0] for c in calls]


def test_marker_deploy_without_frozen_card_does_not_block_later_deploy(setup_job, monkeypatch, tmp_path):
    """Astra：凍結失敗、鏈尾淨係補 Ladbrokes deploy，唔可以令 21:50 成功凍結之後跳過部署。"""
    calls, frozen = setup_job
    marker = tmp_path / '.pregame_deploy_started-x'
    marker.write_text('t')
    monkeypatch.setattr(job.schedule, 'now_sydney', lambda: datetime(2026, 12, 8, 21))
    monkeypatch.setattr(job.schedule, 'RunLog', lambda *a: type('Log', (), {'finish': lambda self, *a, **kw: None,
                                                                            'step': lambda self, *a, **kw: None})())
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    real_run_day = job.run_day
    monkeypatch.setattr(job, 'run_day', lambda day: (_ for _ in ()).throw(RuntimeError('boom')))
    monkeypatch.setattr(sys, 'argv', ['job', '--date', '2026-12-08', '--deploy-if-marker', str(marker)])
    assert job.main() == 1
    monkeypatch.setattr(job, 'run_day', real_run_day)
    monkeypatch.setattr(sys, 'argv', ['job', '--date', '2026-12-08'])
    assert job.main() == 0
    assert [c[0] for c in calls if c[0] == 'deploy'] == ['deploy', 'deploy']


def test_busy_lock_still_deploys_ladbrokes_when_marker_exists(setup_job, monkeypatch, tmp_path):
    import fcntl
    calls, _ = setup_job
    marker = tmp_path / '.pregame_deploy_started-x'
    marker.write_text('t')
    monkeypatch.setattr(job.schedule, 'now_sydney', lambda: datetime(2026, 12, 8, 21))
    monkeypatch.setattr(job.schedule, 'RunLog', lambda *a: type('Log', (), {'finish': lambda self, *a, **kw: None,
                                                                            'step': lambda self, *a, **kw: None})())
    monkeypatch.setattr(sys, 'argv', ['job', '--date', '2026-12-08', '--deploy-if-marker', str(marker)])
    import os
    fd = os.open(tmp_path / 'nba_bet_return.lock', os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        import subprocess
        # flock 係 per open-file；同一進程另開 fd 都會撞，所以 job 會見到鎖忙
        assert job.main() == 0
    finally:
        os.close(fd)
    assert [c[0] for c in calls] == ['deploy']


@pytest.mark.parametrize('broken,event_date,abbr,error', [
    (False, None, None, None),                                          # 兩日都冇賽事
    (False, '2026-12-26T01:00Z', 'BOS', None),                          # 有賽事但係第二日（悉尼）
    (True, None, None, 'official schedule unavailable'),                # 讀唔到賽程
    (False, 'TBD', 'BOS', 'official schedule unavailable'),             # 日期壞咗
    (False, '2026-12-25T01:00Z', None, 'official schedule unavailable'),  # 目標日但讀唔到隊名
    (False, '2026-12-25T01:00Z', 'BOS', 'complete production snapshot unavailable'),
])
def test_missing_snapshot_is_normal_only_when_no_games(setup_job, monkeypatch, tmp_path, broken, event_date, abbr, error):
    import io
    import nba_schedule
    calls, frozen = setup_job
    events = [] if event_date is None else [{'date': event_date, 'competitions': [{'competitors': [
        {'homeAway': 'home', 'team': {'abbreviation': abbr}}, {'homeAway': 'away', 'team': {'abbreviation': 'LAL'}}]}]}]

    def urlopen(req, timeout):
        if broken:
            raise OSError('down')
        return io.BytesIO(json.dumps({'events': events}).encode())
    monkeypatch.setattr(nba_schedule.request, 'urlopen', urlopen)
    monkeypatch.setattr(job.schedule, 'load_espn_events', nba_schedule.load_espn_events)
    monkeypatch.setattr(job.schedule, 'latest_snapshot', lambda *a, **kw: None)
    root = tmp_path / 'snapshots'
    monkeypatch.setattr(job.schedule, 'prediction_snapshot_dir', lambda folder: root)
    if error:
        with pytest.raises(RuntimeError, match=error):
            job.run_day('2026-12-25')
    else:
        assert job.run_day('2026-12-25') == 'no_games'
        marker = job.schedule.snapshot_offload_marker(job.schedule.live_dir('2026-12-25'), root.name)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text('{}')                                          # 有搬走記錄＝開過，唔可以當冇賽事
        for _ in range(2):                                               # 本機資料夾唔喺度、喺度但空
            with pytest.raises(RuntimeError, match='complete production snapshot unavailable'):
                job.run_day('2026-12-25')
            root.mkdir(exist_ok=True)
        marker.unlink()
        root.rmdir()
        (root / 'broken-manifest').mkdir(parents=True)                   # 有快照但壞咗，唔可以當冇賽事
        with pytest.raises(RuntimeError, match='complete production snapshot unavailable'):
            job.run_day('2026-12-25')
        (root / 'broken-manifest').rmdir()
        root.rmdir()
        root.write_text('唔係資料夾')
        with pytest.raises(NotADirectoryError):
            job.run_day('2026-12-25')
        monkeypatch.setattr(job.os, 'lstat', lambda path: (_ for _ in ()).throw(PermissionError('denied')))
        with pytest.raises(PermissionError):
            job.run_day('2026-12-25')
    assert not frozen and not calls


def test_confirm_empty_rejects_error_payload():
    import nba_schedule
    assert nba_schedule._every_event_is_another_day({'events': []}, '2026-12-25')
    assert not nba_schedule._every_event_is_another_day({'events': [], 'errors': ['x']}, '2026-12-25')


# ---- 未有完整正式快照：分清等緊同真故障 ----

DAY = '2026-12-25'


def _sydney(text):
    return datetime.fromisoformat(text).replace(tzinfo=job.schedule.SYDNEY)


def _orchestrator_waiting(*games, status='waiting_player_markets', reason='player_markets_not_open'):
    return {'step': 'orchestrator', 'status': 'waiting', 'exit_code': 75, 'stdout_tail':
            'x\nNBA_PIPELINE_RESULT: ' + json.dumps({'status': status, 'reason': reason, 'waiting_games': list(games)}) + '\n'}


@pytest.fixture
def production(setup_job, monkeypatch, tmp_path):
    """真 job 流程；只換走時間、賽程、快照同正式班 run log。"""
    calls, frozen = setup_job
    logs = tmp_path / 'logs'
    logs.mkdir()
    monkeypatch.setattr(job.schedule, 'LOG_DIR', logs)
    monkeypatch.setattr(job.schedule, 'latest_snapshot', lambda *a, **kw: None)
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    monkeypatch.setattr(sys, 'argv', ['job', '--date', DAY])

    def at(clock):
        monkeypatch.setattr(job.schedule, 'now_sydney', lambda: _sydney(clock))

    def log(clock, status, *steps, role='production', **extra):
        start = _sydney(f'2026-12-24T{clock}')
        steps = ([{'step': 'schedule', 'freshness_role': role}] if role else []) + list(steps)
        (logs / f'run-{start:%Y%m%d-%H%M%S}-pregame.json').write_text(json.dumps(
            {'mode': 'pregame', 'target_date': DAY, 'started_at': start.isoformat(), 'status': status, 'steps': steps, **extra}))

    def run():
        calls.clear()
        code = job.main()
        assert not frozen and not [c for c in calls if c[0] == 'deploy']      # 未齊就一定唔出注
        path = max(logs.glob('run-*-bet-return.json'), key=lambda p: p.stat().st_mtime_ns)
        payload = json.loads(path.read_text())
        path.unlink()
        assert all(c[2]['audience'] == 'primary' for c in calls)
        return code, payload, [c[1][0] for c in calls]
    at('2026-12-24T22:20')
    run.at, run.log, run.dir = at, log, logs
    return run


def test_waiting_for_markets_is_not_a_failure_and_notifies_once(production):
    production.log('21:00:05', 'complete', role='warmup')
    production.log('21:45:05', 'partial', _orchestrator_waiting('A_B'), waiting_games=['A_B'], reason='player_markets_not_open')
    code, payload, sent = production()
    assert code == 0 and (payload['status'], payload['waiting_for']) == ('waiting', 'markets')
    assert 'A_B' in payload['reason'] and '唔會再自動重抓' in payload['reason']
    assert len(sent) == 1 and '唔係系統壞' in sent[0]
    assert production()[2] == []


def test_partial_snapshot_waits_only_when_every_missing_game_is_unopened(production, monkeypatch, tmp_path):
    monkeypatch.setattr(job.schedule, 'latest_snapshot', lambda *a, **kw: tmp_path / 'snapshot')
    monkeypatch.setattr(job.schedule, 'snapshot_is_partial', lambda snapshot: True)
    production.log('21:45:05', 'temporary_failure', _orchestrator_waiting('A_B'),
                   errors=['games_blocked:A_B:partial_snapshot_frozen'])
    assert production()[1]['waiting_for'] == 'markets'
    production.log('21:46:05', 'temporary_failure', _orchestrator_waiting('A_B'),
                   errors=['games_blocked:A_B,C_D:partial_snapshot_frozen'])
    code, payload, sent = production()
    assert code == 1 and payload['status'] == 'failed' and 'C_D 過唔到正式版檢查' in payload['error']
    assert len(sent) == 1 and '失敗' in sent[0]


def test_running_and_not_yet_due_production_are_waiting_without_a_message(production):
    production.at('2026-12-24T20:00')
    assert (production()[0], production()[1]['waiting_for']) == (0, 'slot')
    production.at('2026-12-24T21:50')
    production.log('21:45:05', 'running', role=None)
    code, payload, sent = production()
    assert (code, payload['waiting_for'], sent) == (0, 'running', [])


@pytest.mark.parametrize('pid, since, waiting', [
    ('self', '21:45:04', True), ('dead', '21:45:04', False), ('self', '22:00:00', False)])      # 最後一個＝之後另一班攞咗鎖
def test_running_production_must_still_hold_the_main_lock(production, tmp_path, pid, since, waiting):
    import os
    import subprocess
    dead = subprocess.Popen([sys.executable, '-c', ''])
    dead.wait()
    lock = tmp_path / 'nba_daily_schedule.lock'
    job.schedule.write_holder(lock, mode='pregame')
    path = next(tmp_path.glob('nba_daily_schedule*holder*'))
    path.write_text(json.dumps({'mode': 'pregame', 'pid': os.getpid() if pid == 'self' else dead.pid,
                                'since': _sydney(f'2026-12-24T{since}').astimezone(timezone.utc).isoformat()}))
    production.log('21:45:05', 'running')
    code, payload, _ = production()
    assert (code, payload['status']) == ((0, 'waiting') if waiting else (1, 'failed'))


@pytest.mark.parametrize('setup, reason', [
    (lambda p: None, '冇開過工'),
    (lambda p: (p.at('2026-12-25T00:50'), p.log('21:45:05', 'running')), '可能中斷'),
    (lambda p: p.log('21:45:05', 'temporary_failure', errors=['orchestrator_exit_2:all']), 'orchestrator_exit_2:all'),
    (lambda p: p.log('21:45:05', 'failed', role=None, errors=['OSError: x']), 'OSError: x'),
    (lambda p: p.log('21:45:05', 'complete'), '正式班狀態 complete'),
    (lambda p: (p.dir / 'run-20261224-214505-pregame.json').write_text('{'), '讀唔到'),
])
def test_genuine_faults_stay_red_with_their_reason(production, setup, reason):
    production.log('19:00:05', 'complete', role='warmup')
    setup(production)
    code, payload, sent = production()
    assert code == 1 and payload['status'] == 'failed' and len(sent) == 1
    assert payload['error'].startswith('RuntimeError: complete production snapshot unavailable') and reason in payload['error']


def test_unopened_game_that_already_started_is_a_fault(production, monkeypatch):
    monkeypatch.setattr(job.schedule, 'load_espn_events', lambda day: ({'A_B': _sydney('2026-12-24T22:00')}, True))
    production.log('21:45:05', 'partial', _orchestrator_waiting('A_B'), waiting_games=['A_B'])
    code, payload, _ = production()
    assert code == 1 and '已經開賽' in payload['error']


def test_waiting_never_hides_a_settlement_failure(production, monkeypatch):
    production.log('21:45:05', 'partial', waiting_games=['A_B'])
    monkeypatch.setattr(job, 'settle_recent', lambda today: (_ for _ in ()).throw(RuntimeError('settlement broke')))
    code, payload, _ = production()
    assert code == 1 and payload['status'] == 'failed' and 'settlement broke' in payload['error']


def test_written_off_date_has_nothing_to_wait_for(production, tmp_path):
    marker = job.schedule.no_prediction.marker_path(tmp_path)
    marker.write_text(json.dumps({'kind': 'no_prediction', 'entries': [{'scope': 'date'}]}))
    code, payload, sent = production()
    assert (code, payload['status'], sent) == (0, 'complete', [])
    marker.write_text('{')
    assert production()[0] == 1
