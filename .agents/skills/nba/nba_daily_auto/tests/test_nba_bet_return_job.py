import json
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import nba_bet_return_job as job

# 傳輸確認全部送達（notify_once 只認呢種先當 sent）
CONFIRMED = {'ok': True, 'status': 'sent', 'sent_parts': 1, 'total_parts': 1, 'sent_targets': 1}


@pytest.fixture(autouse=True)
def _isolated_notice_state(tmp_path, monkeypatch):
    """每個測試自己一個 notify_once 狀態資料夾，唔會互相影響。"""
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path / 'control'))


@pytest.fixture(autouse=True)
def isolated_logs(tmp_path, monkeypatch):
    """run_day 會讀正式班 run log；唔隔離就會讀到 checkout 入面嘅真紀錄。"""
    logs = tmp_path / 'logs'
    logs.mkdir()
    monkeypatch.setattr(job.schedule, 'LOG_DIR', logs)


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
    monkeypatch.setattr(job.schedule, 'send_message', lambda *a, **kw: calls.append(('notify', a, kw)) or dict(CONFIRMED))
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
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: sent.append((a, kw)) or 'sent')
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
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: 'unsent')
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
        return dict(CONFIRMED) if len(attempts) > 1 else {'ok': False, 'status': 'rejected'}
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
        return dict(CONFIRMED) if len(attempts) > 1 else {'ok': False, 'status': 'rejected'}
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


@pytest.mark.parametrize('raw', [b'{"2026-12-07": "deployed"', b'\xff\xfe\x00bad', b'[]'])
def test_corrupt_deploy_receipt_blocks_deploy_and_keeps_file(setup_job, monkeypatch, tmp_path, raw):
    """部署收據存在但讀壞：舊版當 {} → 照 deploy 兼覆寫蓋走歷史。而家唔 deploy、唔寫、大聲 raise。"""
    path = tmp_path / 'bet_return_deployments.json'
    path.write_bytes(raw)
    deploys = []
    monkeypatch.setattr(job.schedule, '_deploy', lambda *a: deploys.append(a) or 'ok')
    with pytest.raises(job.schedule.StateFileUnreadable):
        job.deploy_frozen('2026-12-08')
    assert deploys == []
    assert path.read_bytes() == raw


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
    monkeypatch.setattr(job, 'notify_once', lambda *a, **kw: 'sent')
    job.settle_recent('2026-12-08')
    assert seen == ['2026-12-05', '2026-12-04', '2026-12-03', '2026-12-02']


# ── K221 三態：卡同結算通知經共用 notify_once ──
@pytest.mark.parametrize('first, expected_sends, error', [
    ({'ok': True, 'status': 'disabled', 'sent_parts': 0}, 2, 'not sent'),          # 停用＝未送出 → 下次補
    ({'ok': False, 'status': 'request_failed', 'error': 'timed out'}, 1, 'unconfirmed'),  # 不明 → 唔重發
])
def test_card_notification_three_states(setup_job, monkeypatch, first, expected_sends, error):
    calls, frozen = setup_job
    replies = [first]
    attempts = []
    def send(*args, **kwargs):
        attempts.append(args)
        return replies.pop(0) if replies else dict(CONFIRMED)
    monkeypatch.setattr(job.schedule, 'send_message', send)
    with pytest.raises(RuntimeError, match=error):       # 停用／不明都唔可以回 complete
        job.run_day('2026-12-08')
    second = None
    try:
        second = job.run_day('2026-12-08')
    except RuntimeError as exc:
        assert 'unconfirmed' in str(exc)
    assert len(attempts) == expected_sends and len(frozen) == 1
    assert second == ('complete' if expected_sends == 2 else None)
    state = job.racing_telegram.notice_status('bet-return:2026-12-08:empty')
    assert state == ('sent' if expected_sends == 2 else 'pending')


def test_card_notification_sent_once(setup_job):
    calls, _ = setup_job
    assert job.run_day('2026-12-08') == 'complete'
    assert job.run_day('2026-12-08') == 'complete'
    assert [c[0] for c in calls] == ['notify']


def test_legacy_notification_file_counts_as_sent(setup_job, tmp_path):
    calls, _ = setup_job
    (tmp_path / 'bet_return_notifications.json').write_text(json.dumps(
        {'bet-return:2026-12-08:empty': {'audience': 'content', 'status': 'sent'}}))
    assert job.run_day('2026-12-08') == 'complete'
    assert calls == []


def _pre_send_failures():
    """覆核甲 1 三個情境：設定檔讀唔到、TLS 憑證驗唔到、網絡介面停用 —— 都未送出任何內容。"""
    import errno
    import ssl
    import urllib.error
    return [
        ('config_permission', None),
        ('tls_cert', urllib.error.URLError(ssl.SSLCertVerificationError(1, 'certificate verify failed'))),
        ('enetdown', urllib.error.URLError(OSError(errno.ENETDOWN, 'Network is down'))),
    ]


@pytest.mark.parametrize('name, failure', _pre_send_failures())
def test_pre_send_failure_is_unsent_and_rerun_completes(setup_job, monkeypatch, name, failure):
    """真傳輸（racing_telegram.send_message＋假 urlopen）：首次發送前失敗＝unsent，重跑照補，回 complete。"""
    from datetime import date
    rt = job.racing_telegram
    day = date.today().isoformat()
    monkeypatch.setattr(job.schedule, 'send_message', rt.send_message)
    monkeypatch.setattr(rt, 'telegram_credentials', lambda: ('tok', 'chat'))
    monkeypatch.setattr(rt, 'telegram_targets', lambda audience='primary': ['chat'])
    monkeypatch.setattr(rt, '_record_notice', lambda *a: None)
    monkeypatch.setattr(rt.time, 'sleep', lambda s: None)
    monkeypatch.delenv('WC_TELEGRAM_DISABLE', raising=False)
    broken = [True]
    posts = []

    def load_env(path=None):
        if name == 'config_permission' and broken[0]:
            raise PermissionError(13, 'Permission denied', str(rt.USER_NOTIFY_ENV))
    monkeypatch.setattr(rt, 'load_env', load_env)

    class Resp:
        def read(self):
            return json.dumps({'ok': True, 'result': {}}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(request, timeout=0):
        posts.append(request)
        if broken[0] and failure is not None:
            failure.reason._telegram_connect_failure = True
            raise failure
        return Resp()
    monkeypatch.setattr(rt, '_open_post', urlopen)
    with pytest.raises(RuntimeError, match='not sent'):
        job.publish_frozen(day, {'picks': []}, None)
    assert rt.notice_status(f'bet-return:{day}:empty') == 'unsent'
    if name == 'config_permission':
        assert posts == []                       # 設定都未讀到，一個 POST 都冇
    broken[0] = False
    assert job.publish_frozen(day, {'picks': []}, None) == 'complete'
    assert rt.notice_status(f'bet-return:{day}:empty') == 'sent'


def test_main_returns_failure_when_telegram_disabled(setup_job, monkeypatch):
    """停用通知唔可以令外層回 complete（覆核甲 3）。"""
    calls, _ = setup_job
    monkeypatch.setattr(job.schedule, 'send_message',
                        lambda *a, **kw: calls.append(('notify', a, kw)) or {'ok': True, 'status': 'disabled', 'sent_parts': 0})
    finished = []
    monkeypatch.setattr(job.schedule, 'now_sydney', lambda: datetime(2026, 12, 8, 21))
    monkeypatch.setattr(job.schedule, 'RunLog', lambda *a: type('Log', (), {
        'finish': lambda self, status, **kw: finished.append(status), 'step': lambda self, *a, **kw: None})())
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    monkeypatch.setattr(sys, 'argv', ['job', '--date', '2026-12-08'])
    assert job.main() == 1
    assert finished == ['failed']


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


# ---- 正式班寫低冇賽事（dormant）：Bet Return 跟佢講，其他照舊報失敗 ----

DAY = '2026-12-25'


@pytest.fixture
def production(setup_job, monkeypatch, tmp_path):
    """真 job 流程；只換走時間、賽程、快照同正式班 run log。預設冇快照、賽程冇賽事。"""
    calls, frozen = setup_job
    logs = job.schedule.LOG_DIR
    monkeypatch.setattr(job.schedule, 'latest_snapshot', lambda *a, **kw: None)
    monkeypatch.setattr(job, 'settle_recent', lambda today: None)
    monkeypatch.setattr(sys, 'argv', ['job', '--date', DAY])

    def espn(starts, reachable=True, confirmed=True):
        monkeypatch.setattr(job.schedule, 'load_espn_events', lambda day, confirm_empty=False:
                            (starts, reachable and (confirmed or not confirm_empty)))

    def log(stamp, status='dormant', role='production', reason='no_nba_games', day=DAY, confirmed=True):
        steps = [{'step': 'schedule', 'freshness_role': role}] if role else []
        steps.append({'step': 'pregame', 'status': status, 'reason': reason, 'empty_confirmed': confirmed})
        (logs / f'run-{stamp}-pregame.json').write_text(json.dumps({'target_date': day, 'status': status, 'steps': steps}))

    def run():
        code = job.main()
        assert not frozen and not [c for c in calls if c[0] == 'deploy']
        path, = logs.glob('run-*-bet-return.json')
        return code, json.loads(path.read_text()), [c for c in calls if c[0] == 'notify']
    espn({})
    run.log, run.espn, run.dir = log, espn, logs
    return run


@pytest.mark.parametrize('reachable', [True, False])
def test_no_games_tonight_is_dormant_not_a_failure(production, reachable):
    production.log('20261224-201005', role='warmup')
    production.log('20261224-210005')
    production.espn({}, reachable)
    code, payload, sent = production()
    assert (code, payload['status'], sent) == (0, 'dormant', [])


@pytest.mark.parametrize('setup', [
    lambda p: None,                                                                  # 今晚冇正式班紀錄
    lambda p: p.log('20261223-210005'),                                              # 舊一晚嘅
    lambda p: p.log('20261224-210005', day='2026-12-24'),                            # 第二個比賽日嘅
    lambda p: p.log('20261224-201005', role='warmup'),                               # 唔係正式班
    lambda p: p.log('20261224-210005', reason='all_games_started'),                  # 休眠但唔係冇賽事
    lambda p: (p.log('20261224-210005'), p.log('20261224-214505', 'partial')),       # 之後有更新嘅正式班
    lambda p: (p.log('20261224-210005'), p.log('20261224-214505', 'running', role=None)),
    *[lambda p, steps=steps: (p.dir / 'run-20261224-210005-pregame.json').write_text(json.dumps(
        {'target_date': DAY, 'status': 'dormant', 'steps': steps})) for steps in ([None], 5, {'a': 1}, ['x'])],
    lambda p: (p.log('20261224-210005'), (p.dir / 'run-20261224-214505-pregame.json').write_text('{')),
])
def test_only_tonights_latest_production_run_counts(production, setup):
    setup(production)
    production.espn({}, reachable=False)
    code, payload, sent = production()
    assert code == 1 and payload['status'] == 'failed' and 'official schedule unavailable' in payload['error']
    assert len(sent) == 1


def test_dormant_never_hides_a_listed_game_or_a_broken_snapshot(production, tmp_path):
    production.log('20261224-210005')
    production.espn({'A_B': datetime(2099, 1, 1, tzinfo=timezone.utc)})
    with pytest.raises(RuntimeError, match='complete production snapshot unavailable'):
        job.run_day(DAY)
    production.espn({}, confirmed=False)                                             # 有場賽事讀唔到日期或者隊名
    with pytest.raises(RuntimeError, match='official schedule unavailable'):
        job.run_day(DAY)
    production.espn({}, reachable=False)
    (job.schedule.prediction_snapshot_dir(tmp_path) / 'broken').mkdir(parents=True)
    with pytest.raises(RuntimeError, match='complete production snapshot unavailable'):
        job.run_day(DAY)


def test_symlinked_snapshot_folder_is_not_an_empty_one(production, tmp_path):
    (tmp_path / 'elsewhere').mkdir()
    job.schedule.prediction_snapshot_dir(tmp_path).symlink_to(tmp_path / 'elsewhere')
    with pytest.raises(RuntimeError, match='complete production snapshot unavailable'):
        job.run_day(DAY)


def test_malformed_run_log_does_not_break_a_confirmed_empty_day(production):
    (production.dir / 'run-20261224-210005-pregame.json').write_text(json.dumps({'target_date': DAY, 'steps': [None]}))
    assert job.run_day(DAY) == 'no_games'


def test_old_style_tests_never_read_the_real_run_logs(setup_job, tmp_path):
    assert job.schedule.LOG_DIR.is_relative_to(tmp_path)


def test_dormant_does_not_hide_a_settlement_failure(production, monkeypatch):
    production.log('20261224-210005')
    monkeypatch.setattr(job, 'settle_recent', lambda today: (_ for _ in ()).throw(RuntimeError('settlement broke')))
    assert production()[0] == 1


def test_unconfirmed_production_empty_is_not_trusted_offline(production):
    production.log('20261224-210005', confirmed=False)
    production.espn({}, reachable=False)
    with pytest.raises(RuntimeError, match='official schedule unavailable'):
        job.run_day(DAY)


def test_invalid_utf8_production_log_does_not_block_confirmed_empty(production):
    (production.dir / 'run-20261224-210005-pregame.json').write_bytes(b'\xff')
    assert job.run_day(DAY) == 'no_games'


def test_legacy_notification_unreadable_does_not_allow_send(tmp_path, monkeypatch):
    monkeypatch.setattr(job.schedule, 'STATE_DIR', tmp_path)
    path = tmp_path / 'bet_return_notifications.json'
    assert not job._legacy_sent('key')
    path.write_text('{"key": true}')
    assert job._legacy_sent('key')
    path.write_text('{broken')
    with pytest.raises(ValueError):
        job._legacy_sent('key')
    path.write_text('{"key": true}')
    assert job._legacy_sent('key')


def test_partial_espn_page_with_game_never_falls_back_to_dormant(setup_job, monkeypatch):
    import io
    import nba_schedule
    valid = {'date': '2026-12-25T01:00Z', 'competitions': [{'competitors': [
        {'homeAway': 'home', 'team': {'abbreviation': 'BOS'}},
        {'homeAway': 'away', 'team': {'abbreviation': 'LAL'}}]}]}
    payload = {'events': [valid, {'date': valid['date'], 'competitions': []}]}
    monkeypatch.setattr(nba_schedule.request, 'urlopen', lambda *a, **kw: io.BytesIO(json.dumps(payload).encode()))
    events, complete = nba_schedule.load_espn_events('2026-12-25')
    assert events and not complete
    monkeypatch.setattr(job.schedule, 'load_espn_events', nba_schedule.load_espn_events)
    monkeypatch.setattr(job.schedule, 'latest_snapshot', lambda *a, **kw: None)
    monkeypatch.setattr(job, 'production_dormant', lambda day: True)
    with pytest.raises(RuntimeError, match='official schedule unavailable'):
        job.run_day('2026-12-25')


def test_broken_legacy_blocks_new_content_but_not_error_or_already_sent(setup_job, tmp_path):
    calls, _ = setup_job
    sent_key = 'bet-return:2026-12-08:settled'
    assert job.notify_once(sent_key, 'settled', audience='content') == 'sent'
    (tmp_path / 'bet_return_notifications.json').write_text('{broken')
    assert job.notify_once(sent_key, 'settled', audience='content') == 'sent'
    with pytest.raises(ValueError):
        job.notify_once('bet-return:2026-12-09:settled', 'settled', audience='content')
    error_key = 'bet-return:2026-12-08:error:legacy unavailable'
    assert job.notify_once(error_key, 'error', audience='primary') == 'sent'
    assert job.notify_once(error_key, 'error', audience='primary') == 'sent'
    assert len(calls) == 2
