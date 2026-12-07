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


def test_pick_publishes_then_deploys(setup_job, monkeypatch):
    calls, _ = setup_job
    monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [{'leg_count': 3}], 'game_reasons': {}})
    job.run_day('2026-12-08')
    assert [c[0] for c in calls] == ['notify', 'deploy']
    assert calls[0][1][0] == 'card'


@pytest.mark.parametrize('failure', ['capture', 'quote', 'timeout'])
def test_failure_does_not_freeze_or_publish_and_can_retry(setup_job, monkeypatch, failure):
    calls, frozen = setup_job
    if failure == 'capture':
        monkeypatch.setattr(job.ladbrokes, 'capture', lambda *a, **kw: {'errors': {'A': 'bad parse'}})
    elif failure == 'quote':
        monkeypatch.setattr(job.bonus, 'select_day', lambda *a, **kw: {'picks': [], 'game_reasons': {'4': {'A': 'quote_unavailable'}}})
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
    monkeypatch.setattr(job.bonus, 'records', lambda: [{'rule': job.bonus.RULE, 'target_date': f'2026-12-0{d}'} for d in (4, 5, 6, 7, 8)])
    seen, sent = [], []
    def message(day):
        seen.append(day)
        return None if day.endswith('7') else 'settled'
    monkeypatch.setattr(job.bonus, 'postgame_text', message)
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: sent.append((a, kw)) or {'ok': True})
    job.settle_recent('2026-12-08')
    assert seen == ['2026-12-08', '2026-12-07', '2026-12-06']
    assert [s[0][0] for s in sent] == ['bet-return:2026-12-08:settled', 'bet-return:2026-12-06:settled']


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
    assert frozen and calls[0][0] == 'deploy'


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
    with pytest.raises(RuntimeError, match='deployment failed'):
        job.run_day('2026-12-08')
    job.run_day('2026-12-08')
    job.run_day('2026-12-08')
    assert len(attempts) == 2 and len(frozen) == 1
    assert [c[0] for c in calls] == ['notify']


def test_settlement_notification_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(job.schedule, 'STATE_DIR', tmp_path)
    monkeypatch.setattr(job.bonus, 'records', lambda: [{'rule': job.bonus.RULE, 'target_date': '2026-12-08'}])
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
